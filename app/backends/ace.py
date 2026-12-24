"""ACE-Step 1.5 as a backend: Create and Remix, in three model sizes. app/engine.py does the work; this file only
answers the questions of backends/base.py. Moved here from jobs.py (16 Dec): planning, learning and running."""
import gc

import soundfile as sf
import torch

from .. import engine as engine_mod
from .. import loras, lyric_timing, models
from ..engine import PROFILES, Request, TimingRequest, needs_language
from ..stop import Stopped
from .base import Backend, Mode, ModelCard

AUTO_LENGTH_GUESS = 150.0  # seconds of audio when the model picks the length itself

STAGES = (  # ACE-Step progress text -> what the page says
    ("detecting the language", "Detecting the language"),  # our own step (engine.detect_language)
    ("phase 1", "Planning the song"),
    ("phase 2", "Writing audio codes"),
    ("preparing inputs", "Preparing"),
    ("generating music", "Generating"),
    ("decoding", "Decoding audio"),
    ("preparing audio data", "Saving"),
    ("timing the lyrics", "Timing the lyrics"),  # LRC module L1 (engine._time_versions)
)

# Measured 16 Dec (proeven/cover_meet_*.py, rule fixed before measuring): sung melody of the result against the
# original, read by SheetSage2, on two songs. YuE2 kept 71 % and 82 %. None of six ACE settings (cover strength
# .2/.5/.8, morph .25/.5, cover_noise .3) reached the bar on both songs; most scored below an unrelated song.
# UX-review 18 Dec: the page text read like a test log; the measurement stays in this comment and in docs/BOUWPLAN.md
COVER_WHY = "A cover keeps the melody of a song and sings it in a new style. That needs YuE2: ACE-Step changes the tune."
CREATE_FIELDS = ("length", "bpm", "key", "seed", "songwriter", "lokr", "budget", "instrumental", "versions", "batch")
MAX_SECONDS = 480  # the Length slider of Create goes to 8:00 for ACE-Step (Flash: 10:00, app/flash.py)
REMIX_FIELDS = ("method", "seed", "lokr", "budget", "instrumental")


def lost_note(docs: list) -> str:
    """L1/L2, 21 Dec (Careless Whisper as a YuE2 cover: from the second verse on it sings other words than its lyrics):
    say it when the model did not find lines of the lyrics in the song, instead of showing words in the wrong place."""
    worst = max(docs, key=lyric_timing.lost, default=None)
    n = lyric_timing.lost(worst) if worst else 0
    if not n:
        return ""
    total = len(worst.get("lines") or [])
    return (f"{n} of {total} lines of the lyrics were not found in the song: the singer may sing other words there. "
            "⋯ › Edit the lyric timing marks them.")


def friendly_stage(desc: str) -> str:
    d = (desc or "").lower()
    for key, label in STAGES:
        if key in d:
            return label
    return "Working"


class AceBackend(Backend):
    key = "ace"

    def __init__(self, engine):
        self.engine = engine

    # ---------------------------------------------------------------- what it is and can do
    def cards(self) -> list:
        sounds = loras.find()
        out = []
        for d in models.DITS:
            ok = engine_mod.profile_available(d.key)  # through the module: the tests replace it
            out.append(ModelCard(
                key=d.key, backend=self.key, label=d.label, group="ACE-Step", hint=d.hint, available=ok,
                missing="" if ok else "Not downloaded (Models & settings).", license="MIT",
                modes={"create": Mode(True, fields=CREATE_FIELDS, max_seconds=MAX_SECONDS),
                       "cover": Mode(False, COVER_WHY, use="yue2"),
                       "remix": Mode(True, fields=REMIX_FIELDS)},
                lokr=any(d.family in s["fits"] for s in sounds), default_versions=2, family=d.family))
        return out

    request_types = (Request, TimingRequest)

    def owns(self, req) -> bool:
        return isinstance(req, self.request_types)

    def kind(self, req) -> str:
        return "timing" if isinstance(req, TimingRequest) else req.mode

    def needs_startup(self, req) -> bool:
        return True

    def holds_gpu(self) -> bool:
        e = self.engine
        return (bool(getattr(e, "ready", False)) or getattr(e, "dit", None) is not None
                or getattr(e, "llm", None) is not None)

    def release_gpu(self) -> None:
        if hasattr(self.engine, "release_gpu"):
            self.engine.release_gpu()

    # ---------------------------------------------------------------- time
    def needs_switch(self, req) -> bool:
        # Not ready = a switch failed half-way: load again, also when the same model is asked.
        if isinstance(req, TimingRequest):  # any ACE-Step model can listen: the loaded one is used as it is
            return not self.engine.ready
        return not self.engine.ready or (self.engine.profile, self.engine.decoder) != (req.profile, req.decoder)

    def _timing_profile(self, req: TimingRequest) -> str:
        return self.engine.profile if self.engine.ready and self.engine.profile else req.profile

    def _audio_seconds(self, req: Request) -> float:
        if req.mode == "remix" and req.source_path:
            try:
                return sf.info(req.source_path).duration
            except Exception:
                return AUTO_LENGTH_GUESS
        return float(req.duration) if req.duration else AUTO_LENGTH_GUESS

    @staticmethod
    def rate(rates: dict, profile: str, step: str) -> float:
        """The measured rate of this model, or, for a model never measured on this card (sft, base, xl_base), that of
        the closest measured one: same family, turbo (8 steps) or not (50 steps with CFG). Corrects itself after the
        first job, like every rate."""
        key = f"{profile}:{step}"
        if key in rates:
            return rates[key]
        p = PROFILES.get(profile, {})
        slow = "turbo" not in p.get("dit", "turbo")
        like = "xl_best" if slow else ("xl" if p.get("family") == "xl" else "standard")
        return rates[f"{like}:{step}"]

    def plan(self, req, rates: dict) -> dict:
        if isinstance(req, TimingRequest):
            r = lambda step: self.rate(rates, self._timing_profile(req), step)  # noqa: E731
            plan = {"load": rates["load_s"]} if self.needs_switch(req) else {}
            plan["timing"] = r("timing_after") * max(1.0, float(req.duration or AUTO_LENGTH_GUESS))
            return plan
        a, v, p = self._audio_seconds(req), max(1, req.versions), req.profile
        r = lambda step: self.rate(rates, p, step)  # noqa: E731
        plan = {"load": rates["load_s"]} if self.needs_switch(req) else {}
        if needs_language(req):
            plan["lang"] = r("lang_s")
        if req.mode == "create" and req.use_lm:
            plan.update({"plan": r("plan_s"), "codes": r("codes") * a * v, "render": r("render_create") * a * v})
        else:
            plan["render"] = r(f"render_{'remix' if req.mode == 'remix' else 'create'}") * a * v
        if req.time_lyrics and needs_language(req):
            plan["timing"] = r("timing") * a * v
        return plan

    def learn(self, job, req, produced_seconds: float, timing) -> None:
        """produced_seconds = audio seconds of all versions that actually came out, added up. This used to be the
        LAST version's length times the number ASKED for: with 1 of 2 versions the rate came out half, and with
        Auto length the versions differ (5 Dec: 4:14 and 4:35) (review 5 Dec)."""
        done = job.seg_done
        if isinstance(req, TimingRequest):
            p = self._timing_profile(req)
            if "load" in done:
                timing.learn("load_s", done["load"])
            if "timing" in done:
                timing.learn(f"{p}:timing_after", done["timing"] / max(1.0, float(req.duration or 0)))
            return
        p = req.profile
        per = max(1.0, produced_seconds)
        if "timing" in done:
            timing.learn(f"{p}:timing", done["timing"] / per)
        if "load" in done:
            timing.learn("load_s", done["load"])
        if "lang" in done:
            timing.learn(f"{p}:lang_s", done["lang"])
        if "plan" in done:
            timing.learn(f"{p}:plan_s", done["plan"])
        if "codes" in done:
            timing.learn(f"{p}:codes", done["codes"] / per)
        if "render" in done:
            timing.learn(f"{p}:render_{'remix' if req.mode == 'remix' else 'create'}", done["render"] / per)

    # ---------------------------------------------------------------- make it
    def run(self, job, req, tmp: str) -> list:
        # Stop (M2): checked before every songwriter token and every music-model step. Loading a model (~45 s) cannot
        # be interrupted; the job stops right after it.
        self.engine.should_stop = job.stop.is_set
        try:
            if self.needs_switch(req):
                job.enter("Loading model")
                self.engine.use_profile(req.profile, getattr(req, "decoder", "official"))
            if job.stop.is_set():
                raise Stopped()
            if isinstance(req, TimingRequest):  # LRC module L1: the words of a song that is already there
                doc = self.engine.time_song(req, tmp, progress=job.enter)
                job.result = {"timed": req.entry_id, "words": doc}  # the job runner keeps it next to the song
                job.note = lost_note([doc])
                return []
            job.enter("Preparing")

            def progress(_value: float, desc: str):
                job.enter(friendly_stage(desc))

            versions = self.engine.generate(req, tmp, progress=progress)
        except Exception:
            if job.stop.is_set():
                gc.collect()  # ACE-Step's own load contexts already moved both models off the card (try/finally)
                if torch.cuda.is_available():
                    torch.cuda.empty_cache()
                raise Stopped()
            raise
        finally:
            self.engine.should_stop = None
        if len(versions) < req.versions:
            job.note = f"Only {len(versions)} of {req.versions} versions came out. The log says why (Settings › Copy log)."
            print(f"[music-lab] {job.note}", flush=True)
        lost = lost_note([v.words for v in versions if v.words])
        if lost:
            job.note = f"{job.note} {lost}".strip()
        return [(v.path, {"seed": v.seed, "gen_seconds": round(v.seconds, 1), "lm": v.lm, "language": v.language,
                          **({"words": v.words} if v.words else {})})
                for v in versions]
