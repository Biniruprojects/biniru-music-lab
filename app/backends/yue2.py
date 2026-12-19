"""YuE2 as a backend: Create (a new song from lyrics) and Cover (keeps the melody of a song). It runs in its own
environment as a subprocess (app/cover.py), so it never keeps anything on the card between jobs."""
from .. import cover
from .base import Backend, Mode, ModelCard

REMIX_WHY = ("YuE2 never hears the song itself, it only reads its melody. Remix changes the sound of a recording: "
             "use ACE-Step for that.")
CREATE_FIELDS = ("bpm", "seed", "versions", "preset", "lyrics_needed", "batch")
HINT = ("Sings English and Mandarin. Create: writes its own melody to your lyrics. Cover: keeps the melody of a song. "
        "Loads for every job (about 10 s).")


class YuE2Backend(Backend):
    key = "yue2"

    def __init__(self, scores_root: str):
        self.scores_root = scores_root  # read songs, one folder each (cover.read_song)
        self._fresh = set()  # read jobs that really read (not from the cache): only those teach the read rate

    def cards(self) -> list:
        ok = cover.available()
        return [ModelCard(
            key="yue2", backend=self.key, label="YuE2", group="YuE2", hint=HINT, available=ok,
            missing="" if ok else f"Needs YuE2 and SheetSage2 in {cover.YUE_HOME}.",
            # final review A7 (19 Dec): said "(no commercial use)", while YuE2's licence lets individual creators sell
            # what they make (README, THIRD-PARTY-NOTICES.md)
            license="Code Apache-2.0 · weights CC BY-NC 4.0 plus a permission for individual creators: you may sell "
                    "what you make; companies need a licence (THIRD-PARTY-NOTICES.md)",
            modes={"create": Mode(True, fields=CREATE_FIELDS),
                   "cover": Mode(True),
                   "remix": Mode(False, REMIX_WHY, use="standard")},
            default_versions=1)]

    request_types = (cover.ReadRequest, cover.CoverRequest, cover.SongRequest)
    loads_every_job = True  # its own process per job: YuE2 loads anew every time

    def owns(self, req) -> bool:
        return isinstance(req, self.request_types)

    def kind(self, req) -> str:
        if isinstance(req, cover.ReadRequest):
            return "read"
        return "cover" if isinstance(req, cover.CoverRequest) else "create"

    def uses_gpu(self, req) -> bool:
        return not isinstance(req, cover.ReadRequest)  # SheetSage2 reads on the CPU

    # ---------------------------------------------------------------- time
    def plan(self, req, rates: dict) -> dict:
        if isinstance(req, cover.ReadRequest):
            return {"read": rates["cover:read"] * req.duration}
        rate = rates["cover:render"] if isinstance(req, cover.CoverRequest) else rates["yue2:create"]
        return {"cover": rate * req.duration * max(1, len(req.seeds))}

    def learn(self, job, req, produced_seconds: float, timing) -> None:
        done = job.seg_done
        if isinstance(req, cover.ReadRequest):
            if job.id in self._fresh and "read" in done:
                timing.learn("cover:read", done["read"] / max(1.0, req.duration))
            self._fresh.discard(job.id)
        elif "cover" in done:
            key = "cover:render" if isinstance(req, cover.CoverRequest) else "yue2:create"
            timing.learn(key, done["cover"] / max(1.0, produced_seconds))
        if isinstance(req, cover.SongRequest) and job.entries:  # how long YuE2 makes a song per sung line
            lines = len(cover.lyric_lines(req.lyrics))
            if lines:
                timing.learn("yue2:line_s", produced_seconds / len(job.entries) / lines)

    @staticmethod
    def generation_seconds(gen_seconds: list) -> float:
        """YuE2 times every version on its own (app/yue_runner.py), after loading: the job's time is the sum."""
        return sum(gen_seconds)

    # ---------------------------------------------------------------- make it
    def run(self, job, req, tmp: str) -> list:
        if isinstance(req, cover.ReadRequest):
            if not cover.is_read(req.audio_path, self.scores_root):
                self._fresh.add(job.id)
            job.enter("Reading the melody")
            job.result = cover.read_song(req.audio_path, self.scores_root, req.source_name, req.duration,
                                         progress=job.enter, stop=job.stop)
            return []
        if isinstance(req, cover.CoverRequest):
            abc = cover.score_path(self.scores_root, req.score_id, req.keep_chords)
            done = cover.make_cover(abc, req.style, req.lyrics, req.keep_chords, req.seeds, tmp, progress=job.enter,
                                    stop=job.stop)
        else:
            done = cover.make_song(req.style, req.lyrics, req.seeds, tmp, progress=job.enter, stop=job.stop)
        if len(done) < len(req.seeds):
            job.note = f"Only {len(done)} of {len(req.seeds)} versions came out. The log says why (Settings › Copy log)."
        return [(d["path"], {"seed": d["seed"], "gen_seconds": d["seconds"]}) for d in done]
