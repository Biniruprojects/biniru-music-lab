"""ACE Music v1 Flash as a backend: Create (a song from a style, with or without lyrics, in 30 languages). It runs in
its own environment as a subprocess (app/flash.py), so it never keeps anything on the card between jobs."""
from .. import flash
from .base import Backend, Mode, ModelCard

REMIX_WHY = "Flash makes new songs. Remix changes the sound of a recording: use ACE-Step for that."
COVER_WHY = "A cover keeps the melody of a song and sings it in a new style: use YuE2 for that."
CREATE_FIELDS = ("length", "bpm", "key", "seed", "instrumental", "versions", "batch", "flash_note")
HINT = ("ACE Music's top model, in the edition for your own PC. Sings in 30 languages, or instrumental, up to 10 "
        "minutes. Loads for every job (about half a minute).")
LICENSE = ("weights: ACE Music v1 Flash Community License and Acceptable Use Policy. Use what you make, also "
           "commercially; not to train other AI models (THIRD-PARTY-NOTICES.md)")


class FlashBackend(Backend):
    key = "flash"
    request_types = (flash.FlashRequest,)
    loads_every_job = True  # its own process per job: the models load anew every time

    def cards(self) -> list:
        ok = flash.available()
        return [ModelCard(
            key="flash", backend=self.key, label="ACE Music v1 Flash", group="ACE Music", hint=HINT, available=ok,
            missing="" if ok else "Not installed (Models & settings › ACE Music v1 Flash).", license=LICENSE,
            modes={"create": Mode(True, fields=CREATE_FIELDS, max_seconds=flash.MAX_SECONDS),
                   "cover": Mode(False, COVER_WHY, use="yue2"),
                   "remix": Mode(False, REMIX_WHY, use="standard")},
            default_versions=1)]

    def owns(self, req) -> bool:
        return isinstance(req, flash.FlashRequest)

    def kind(self, req) -> str:
        return "create"

    # ---------------------------------------------------------------- time
    def plan(self, req, rates: dict) -> dict:
        return {"load": rates["flash:load_s"],
                "flash": rates["flash:create"] * req.expected * max(1, len(req.seeds))}

    def learn(self, job, req, produced_seconds: float, timing) -> None:
        done = job.seg_done
        if "load" in done:
            timing.learn("flash:load_s", done["load"])
        if "flash" in done and produced_seconds > 0:
            timing.learn("flash:create", done["flash"] / produced_seconds)
        if job.entries and not req.duration:  # how long Flash makes a song per sung line, when it chose the length
            lines = len([x for x in (req.lyrics or "").splitlines() if x.strip() and not x.strip().startswith("[")])
            if lines:
                timing.learn("flash:line_s", produced_seconds / len(job.entries) / lines)

    @staticmethod
    def generation_seconds(gen_seconds: list) -> float:
        """Flash times every version on its own (app/flash_runner.py), after loading: the job's time is the sum."""
        return sum(gen_seconds)

    # ---------------------------------------------------------------- make it
    def run(self, job, req, tmp: str) -> list:
        done = flash.make_song(req, tmp, progress=job.enter, stop=job.stop)
        if len(done) < len(req.seeds):
            job.note = f"Only {len(done)} of {len(req.seeds)} versions came out. The log says why (Settings › Copy log)."
        return [(d["path"], {"seed": d["seed"], "gen_seconds": d["seconds"],
                             **({"flash_plan": d["plan"]} if d.get("plan") else {})}) for d in done]
