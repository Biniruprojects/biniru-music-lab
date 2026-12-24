"""One GPU, one job at a time. A second Create waits in line; the page polls the state.

The progress bar runs on measured TIME, not on ACE-Step's own numbers: ACE-Step jumps to 50 % when the songwriter
starts writing audio codes and then reports nothing for minutes, while that step is ~80 % of the wait (5 Dec,
screenshot: 50 % for 3 min). We know how long each step took last time per second of audio, so we can say where we
are and how long it still takes. The rates correct themselves after every job (library/_timing.json).
"""
import dataclasses
import json
import os
import queue
import shutil
import tempfile
import threading
import time
import traceback
import uuid
from dataclasses import dataclass, field
from typing import Optional

import soundfile as sf

from . import bench, fileutil, lyric_timing
from .backends import all_backends
from .backends.ace import friendly_stage  # noqa: F401  (moved to the ACE backend; tests still import it here)
from .library import Library, title_from_style
from .stop import Stopped

SEGMENT_OF = {"Detecting the language": "lang", "Planning the song": "plan", "Writing audio codes": "codes",
              "Preparing": "render",
              "Generating": "render", "Decoding audio": "render", "Saving": "render", "Working": "render",
              "Loading model": "load",
              # YuE2 (app/cover.py): SheetSage2 reads on the CPU, YuE2 renders on the GPU (covers and new songs)
              "Reading the melody": "read", "Freeing the graphics card": "cover", "Loading YuE2": "cover",
              "Writing the cover": "cover", "Writing the song": "cover", "Synthesizing": "cover",
              "Decoding the cover": "cover", "Decoding the song": "cover",
              # LRC module L1: the lyric timing, while a song is made and as a job of its own (engine.time_song)
              "Timing the lyrics": "timing", "Listening to the song": "timing", "Reading the lyrics": "timing",
              # ACE Music v1 Flash (app/flash.py): its own process per job, then plan + song (streamed)
              "Loading ACE Music Flash": "load", "Flash writes a plan": "flash", "Flash makes the song": "flash"}

# Seconds per audio second per version, per model profile ("<profile>:<step>"), plus fixed seconds for planning and
# for switching models. Starting values from proef 5 (5 Dec, after the offload fix); they correct themselves.
DEFAULT_RATES = {
    "standard:plan_s": 7.0, "standard:codes": 0.19, "standard:render_create": 0.15, "standard:render_remix": 0.25,
    # xl: 300 s create -> codes 121-129 s per version; remix of 286 s -> 92 s per version (proef 6-7)
    # xl_best: remix of 286 s -> 463 s per version (proef 7)
    "xl:plan_s": 8.0, "xl:codes": 0.42, "xl:render_create": 0.25, "xl:render_remix": 0.32,
    "xl_best:plan_s": 8.0, "xl_best:codes": 0.42, "xl_best:render_create": 0.45, "xl_best:render_remix": 1.6,
    "load_s": 45.0,
    # Language step (6 Dec): the songwriter's first step without the caption, so at most as long as plan_s.
    # Starts at plan_s as the upper bound and corrects itself after the first jobs.
    "standard:lang_s": 7.0, "xl:lang_s": 8.0, "xl_best:lang_s": 8.0,
    # Covers (6 Dec, Green Day 4:46): reading 645 s INCLUDING the one-time 2.5 GB MERT download = upper bound;
    # YuE2 238 s for 288 s of cover (+ ~5 s loading).
    "cover:read": 2.26, "cover:render": 0.85,
    # YuE2 new song (16 Dec): a cover plus writing the melody and chords first. Starting guess, corrects itself.
    "yue2:create": 1.0,
    # YuE2 decides the length itself from the lyrics. 16 Dec: 8 sung lines -> 104 s (intro and outro included).
    "yue2:line_s": 13.0,
    # Lyric timing (LRC module L1), measured 21 Dec on Standard (tests/e2e_timing.py). While making: 3.5 s for 2
    # versions of 50 s. Afterwards ("Time the lyrics": the audio encoder reads the song, a song of one step gives the
    # conditioning, then the timing): 12-21 s for songs of 45-75 s. XL not measured yet; they correct themselves.
    "standard:timing": 0.04, "xl:timing": 0.04, "xl_best:timing": 0.04,
    "standard:timing_after": 0.3, "xl:timing_after": 0.3, "xl_best:timing_after": 0.3,
    # ACE Music v1 Flash (22 Dec, RX 9070, v0.3.4): a new process loads in 8-25 s; 60 s of song in 30.8 s once warm
    # (0.51). The very first song after installing takes minutes more (Triton builds its kernels; the installer's test
    # song does that). Its own length guess per sung line starts as YuE2's.
    "flash:load_s": 25.0, "flash:create": 0.55, "flash:line_s": 13.0,
}


class Timing:
    """Seconds per audio second per version for each step, corrected after every finished job."""

    def __init__(self, path: str):
        self.path = path
        self.rates = dict(DEFAULT_RATES)
        try:
            with open(path, encoding="utf-8") as f:
                # Also rates this list does not know: a model added later (M3) learns its own after its first job.
                self.rates.update({k: float(v) for k, v in json.load(f).items() if isinstance(v, (int, float))})
        except (OSError, ValueError):
            pass

    def learn(self, key: str, value: float) -> None:
        if value <= 0:
            return
        old = self.rates.get(key)
        if old:  # 1.2.1 (review C5): a job the PC slept through counts at most 10x, so it does not ruin the next guess
            value = min(value, 10 * old)  # (measured jumps of 5x happen); a slower card still gets there quickly
        self.rates[key] = round(value if old is None else 0.5 * old + 0.5 * value, 4)
        fileutil.write_json(self.path, self.rates)


def stay_awake(on: bool) -> None:
    """While a job runs, Windows does not go to sleep by itself (1.2.1, review C5): work on the graphics card is no
    input, so "make 5 for the night" used to sleep halfway. The screen may still turn off. Same thread on and off: the
    worker runs one job at a time."""
    try:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if on else 0))
    except (AttributeError, OSError):
        pass


QUEUE_FILE = "_queue.json"
# A job that was running when the studio closed starts again by itself after a restart, but only once more: if it was
# running at two closes in a row it may be what brings the studio down (a GPU crash, 5 Dec), so then it waits for Retry.
MAX_ATTEMPTS = 2
SHOW_DONE_SECONDS = 10.0  # a finished job without a note stays in /api/queue this long, so the page sees it finish


class AskFirst(Exception):
    """The person has to be asked first (the server answers 409 with this message)."""


def song_of(req, kind: str) -> Optional[str]:
    """The library song a job works on: a timing job's song ("Time the lyrics"), None for the others."""
    return getattr(req, "entry_id", None) if kind == "timing" else None


@dataclass
class Job:
    id: str
    kind: str
    state: str = "queued"          # queued, running, done, error, stopped
    title: str = ""                # what the job makes, for the queue on the page
    song: Optional[str] = None     # the song it works on (a timing job): its lyric video tab shows the progress
    stop: threading.Event = field(default_factory=threading.Event, repr=False)
    attempts: int = 0              # times it was started (kept in the queue file across restarts)
    dismissed: bool = False        # closed on the page
    progress: float = 0.0
    stage: str = "Waiting in line"
    created: float = field(default_factory=time.time)
    started: Optional[float] = None
    finished: Optional[float] = None
    entries: list = field(default_factory=list)
    error: str = ""
    note: str = ""                 # shown under the bar when something worth knowing happened
    result: dict = field(default_factory=dict)  # what a job hands back besides library entries (read: the score)
    versions_made: int = 0                      # versions that came out (a benchmark job keeps no library entries)
    # for the time-based bar
    plan: dict = field(default_factory=dict)       # segment -> expected seconds, in order
    seg: str = ""
    seg_started: float = 0.0
    seg_done: dict = field(default_factory=dict)   # segment -> actual seconds

    def enter(self, label: str) -> None:
        seg = SEGMENT_OF.get(label, "render")
        now = time.time()
        if seg != self.seg:
            if self.seg:
                self.seg_done[self.seg] = self.seg_done.get(self.seg, 0.0) + now - self.seg_started
            self.seg, self.seg_started = seg, now
        self.stage = label

    def close(self) -> None:
        if self.seg:
            self.seg_done[self.seg] = self.seg_done.get(self.seg, 0.0) + time.time() - self.seg_started
            self.seg = ""

    def estimate(self) -> tuple[float, float]:
        """(progress 0..1, seconds left) from measured rates and the time spent so far."""
        if self.state != "running" or not self.plan:
            return self.progress, 0.0
        now = time.time()
        done = sum(self.seg_done.values())
        cur_elapsed = now - self.seg_started if self.seg else 0.0
        order = list(self.plan)
        idx = order.index(self.seg) if self.seg in order else 0
        cur_expected = self.plan.get(self.seg, 0.0)
        remaining_cur = max(cur_expected - cur_elapsed, 0.08 * cur_expected, 2.0)
        future = sum(self.plan[s] for s in order[idx + 1:])
        left = remaining_cur + future
        p = (done + cur_elapsed) / max(1e-6, done + cur_elapsed + left)
        self.progress = max(self.progress, min(0.99, p))
        return self.progress, left

    def late(self) -> bool:
        """The current step already took longer than expected. The estimate then only shows its floor, which used to
        sit on the page as a frozen "about 1:09 left" (review 5 Dec, point 8)."""
        if self.state != "running" or not self.seg:
            return False
        expected = self.plan.get(self.seg, 0.0)
        return expected > 0 and time.time() - self.seg_started > expected

    def public(self) -> dict:
        progress, left = self.estimate()
        now = time.time()
        stopping = self.state == "running" and self.stop.is_set()
        return {"id": self.id, "kind": self.kind, "state": self.state, "title": self.title, "song": self.song,
                "progress": round(progress, 3), "stage": "Stopping…" if stopping else self.stage,
                "stopping": stopping, "entries": list(self.entries), "error": self.error, "note": self.note,
                "elapsed": round((self.finished or now) - (self.started or now), 1) if self.started else 0.0,
                "eta": round(left) if self.state == "running" else None, "late": self.late(),
                "result": self.result}


class JobRunner:
    """Runs every job through the backend that owns it (app/backends). It knows nothing about ACE-Step or YuE2."""

    def __init__(self, engine, library: Library, backends: Optional[list] = None, monitor=None, restore: bool = True):
        self.engine = engine
        self.library = library
        self.monitor = monitor  # M8a, app/hardware.Monitor: measures the card during each job (None = not measured)
        # M8b: a model in this process made something since the start. The first job after a start is slower (ROCm
        # still sets things up), so a benchmark on a cold studio first warms up.
        self.warmed = False
        # M10: gives what every new job's meta gets on top (the active project, {"project": id}); a job that has one
        # already (Retry, a restart) keeps its own. None = nothing.
        self.stamp = None
        self.timing = Timing(os.path.join(library.root, "_timing.json"))
        self.jobs: dict[str, Job] = {}            # every job of this run, in the order they were added
        self._work: dict[str, tuple] = {}         # job id -> (request, meta): for Retry and for the queue file
        self._q: "queue.Queue[Job]" = queue.Queue()
        self._lock = threading.RLock()
        self.loading_error = ""
        self.startup_done = False  # set by the server when the first load at start-up has finished (or failed)
        self.card_hold = None  # L3: app/lyric_video.CardHold, set by the server (None = nothing else uses the card)
        # 1.2.1 (review C1): () -> the name of a model whose install runs now, or None. Its last step makes a test song
        # on the card outside this line (Flash assumes the whole card is its own): jobs wait until it is done.
        self.install_hold = None
        self.scores_root = os.path.join(library.root, "_scores")  # read songs (cover.read_song), one folder each
        self.backends = backends if backends is not None else all_backends(engine, self.scores_root)
        self._types = {t.__name__: t for b in self.backends for t in b.request_types}
        self.queue_file = os.path.join(library.root, QUEUE_FILE)
        if restore:  # restore=False: the server does it in main(), after it knows it is the only studio (CODE 9)
            self._restore()
        threading.Thread(target=self._worker, name="ace-worker", daemon=True).start()

    def restore(self) -> None:
        """Put the jobs of the queue file back in line (once, at the start)."""
        self._restore()

    def backend_for(self, req):
        for b in self.backends:
            if b.owns(req):
                return b
        raise ValueError(f"no model can run a {type(req).__name__}")

    # ---------------------------------------------------------------- the line
    def submit(self, req, meta: dict, job_id: Optional[str] = None, attempts: int = 0) -> Job:
        kind = self.backend_for(req).kind(req)  # also refuses a request no model owns, before it is queued
        if self.stamp is not None and "project" not in meta:
            meta = dict(meta, **self.stamp())
        title = meta.get("title") or title_from_style(meta.get("style", ""), meta.get("mode", kind))
        job = Job(id=job_id or uuid.uuid4().hex[:12], kind=kind, title=title, attempts=attempts,
                  song=song_of(req, kind))
        with self._lock:
            self.jobs[job.id] = job
            self._work[job.id] = (req, meta)
            self._save_queue()
        self._q.put(job)
        return job

    def get(self, job_id: str) -> Optional[Job]:
        return self.jobs.get(job_id)

    def active(self) -> list:
        with self._lock:  # B6: a batch added during a poll changed the dict while it was read
            jobs = list(self.jobs.values())
        return [j.public() for j in jobs if j.state in ("queued", "running")]

    def queue_view(self) -> list:
        """What the page shows: the running job, the waiting ones in order (with their place), then the finished ones
        that still have something to say (failed, stopped, a note) until they are closed."""
        now = time.time()
        with self._lock:
            jobs = list(self.jobs.values())
        running = [j for j in jobs if j.state == "running"]
        waiting = [j for j in jobs if j.state == "queued"]
        finished = [j for j in jobs if j.state in ("done", "error", "stopped") and not j.dismissed and
                    (j.state != "done" or j.note or now - (j.finished or now) < SHOW_DONE_SECONDS)]
        live = self.monitor.latest() if self.monitor is not None and running else {}
        out = [dict(j.public(), live=live) if live else j.public() for j in running]  # M8a: the card, under the bar
        out += [dict(j.public(), place=i) for i, j in enumerate(waiting, 1)]
        out += [j.public() for j in sorted(finished, key=lambda j: j.finished or 0, reverse=True)]
        return out

    def stop(self, job_id: str) -> Job:
        """Waiting: taken out of the line. Running: stopped at the next moment the model can be interrupted."""
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        with self._lock:
            if job.state == "queued":
                job.state, job.stage, job.finished = "stopped", "Taken out of the line", time.time()
                self._save_queue()
            elif job.state == "running":
                job.stop.set()
        return job

    def retry(self, job_id: str, replace_edited: bool = False) -> Job:
        """The same request again, as a new job at the back of the line. CODE 3.5: "Time the lyrics" again would replace
        timing that was changed by hand since, without the question "Time the lyrics" asks: AskFirst (409, the same
        words), unless the person agreed then or agrees now (replace_edited)."""
        job = self.jobs.get(job_id)
        if job is None or job_id not in self._work:
            raise KeyError(job_id)
        if job.state not in ("error", "stopped"):
            raise ValueError("Only a failed or stopped job can be tried again.")
        req, meta = self._work[job_id]
        if hasattr(req, "replace_edited"):
            if replace_edited:
                req = dataclasses.replace(req, replace_edited=True)
            elif not req.replace_edited and self._edited(req.entry_id):
                raise AskFirst(lyric_timing.EDITED_BY_HAND)
        job.dismissed = True
        return self.submit(req, meta)

    def _edited(self, entry_id: str) -> bool:
        """The song's timing was changed by hand (False when the song is gone: the job then says so itself)."""
        try:
            return bool((self.library.get(entry_id).get("lyric_timing") or {}).get("edited"))
        except (KeyError, OSError, ValueError):
            return False

    def dismiss(self, job_id: str) -> None:
        job = self.jobs.get(job_id)
        if job is None:
            raise KeyError(job_id)
        if job.state in ("done", "error", "stopped"):
            job.dismissed = True

    def closing(self) -> None:
        """Quit or Restart on purpose (M11): the running job starts again next time, and this stop does not count as a
        crash (after two crashes in a row a job no longer starts by itself)."""
        with self._lock:
            for j in self.jobs.values():
                if j.state == "running" and j.attempts > 0:
                    j.attempts -= 1
            self._save_queue()

    # ---------------------------------------------------------------- the queue file (survives a restart)
    def _save_queue(self) -> None:
        """Waiting and running jobs, in order, with their request. Written whole and atomically on every change."""
        rows = []
        for j in self.jobs.values():
            if j.state not in ("queued", "running") or j.id not in self._work:
                continue
            req, meta = self._work[j.id]
            rows.append({"id": j.id, "type": type(req).__name__, "request": dataclasses.asdict(req), "meta": meta,
                         "attempts": j.attempts})
        try:
            fileutil.write_json(self.queue_file, rows)
        except OSError:
            traceback.print_exc()  # the line still works, it just will not survive a restart

    def _restore(self) -> None:
        try:
            with open(self.queue_file, encoding="utf-8") as f:
                rows = json.load(f)
        except (OSError, ValueError):
            return
        for row in rows:
            try:
                req = self._types[row["type"]](**row["request"])
                meta, attempts = row.get("meta") or {}, int(row.get("attempts", 0))
            except Exception as e:  # a model that is gone, or a file from another version: skip that one job
                print(f"[music-lab] could not put a job back in line: {e}", flush=True)
                continue
            if attempts >= MAX_ATTEMPTS:
                kind = self.backend_for(req).kind(req)
                title = meta.get("title") or title_from_style(meta.get("style", ""), meta.get("mode", kind))
                job = Job(id=row["id"], kind=kind, title=title, attempts=attempts, state="error",
                          finished=time.time(), song=song_of(req, kind),
                          error="This job was running when the studio closed, twice in a row. It may be what "
                                "made the studio stop, so it did not start again by itself. Press Retry to try once more.")
                self.jobs[job.id] = job
                self._work[job.id] = (req, meta)
            else:
                self.submit(req, meta, job_id=row["id"], attempts=attempts)
        self._save_queue()

    def _plan(self, req) -> dict:
        return self.backend_for(req).plan(req, self.timing.rates)

    def _learn(self, job: Job, req, produced_seconds: float) -> None:
        self.backend_for(req).learn(job, req, produced_seconds, self.timing)

    def _free_gpu_for(self, backend, job: Job) -> None:
        """Only one model on the 16 GB card at a time: every other backend lets go first. YuE2 needs 8.4 GB for a
        4:48 cover and XL keeps 9 GB on the card (6 Dec)."""
        for other in self.backends:
            if other is backend:
                continue
            if other.holds_gpu():
                job.enter("Freeing the graphics card")
            other.release_gpu()  # the other backend loads again by itself on its next job

    def _worker(self):
        """Final review B5 (19 Dec): an error outside the job's own try (choosing the backend, the plan, the temp folder)
        ended this thread, and every later job stayed "Waiting in line" until a restart. Now such a job fails on its
        own and the worker goes on."""
        while True:
            job = self._q.get()
            try:
                self._run_one(job)
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                with self._lock:
                    if job.state in ("queued", "running"):
                        job.state, job.error, job.finished = "error", str(e) or e.__class__.__name__, time.time()
                    self._save_queue()

    def _run_one(self, job: "Job") -> None:
        if job.state != "queued":  # taken out of the line while it waited
            return
        req, meta = self._work[job.id]
        backend = self.backend_for(req)
        # Wait for the start-up load only. This used to wait for engine.ready, which stays False after a model
        # switch that failed: every next job then waited here forever until the server was restarted (review 5 Dec).
        # Every job waits: freeing the card while the start-up load is still filling it would race.
        while not self.startup_done and job.state == "queued":
            job.stage = "Loading models (first time takes a minute)"
            time.sleep(0.5)
        # LRC module L3: a lyric video renders on the card from the page, outside this line. The job waits until it is
        # done; the check and the start share the lock with CardHold.ask, so the two never start together. CODE 3.4: it
        # also waits while a render that was told to wait keeps asking, so the render gets the card next (not only when
        # the whole line is empty). A job that runs already is never stopped for it.
        while True:
            with self._lock:
                if job.state != "queued":  # taken out of the line during that wait
                    return
                video = (self.card_hold.busy() or self.card_hold.reserved()) if self.card_hold is not None else None
                installing = self.install_hold() if self.install_hold is not None else None
                if not video and not installing:
                    if self.loading_error and backend.needs_startup(req):  # YuE2 does not need the ACE models
                        job.state, job.error, job.finished = ("error", f"Models did not load: {self.loading_error}",
                                                              time.time())
                        self._save_queue()
                        return
                    job.plan = self._plan(req)
                    job.state, job.started = "running", time.time()
                    job.attempts += 1
                    self._save_queue()  # running jobs stay in the file: after a restart they run again
                    break
            job.stage = (f"Waiting for the lyric video of “{video['title']}”" if video else
                         f"Waiting for the {installing} install (its last step uses the graphics card)")
            time.sleep(0.5)
        tmp = tempfile.mkdtemp(prefix="ace_job_", dir=self.library.root)
        if self.monitor is not None:
            self.monitor.job_start(job.id)
        stay_awake(True)
        try:
            if backend.uses_gpu(req):
                self._free_gpu_for(backend, job)
            items = backend.run(job, req, tmp)
            hw = self.monitor.job_end() if self.monitor is not None else {}
            if job.stop.is_set():  # stopped while the last step finished: nothing is kept
                raise Stopped()
            if job.result.get("timed"):  # LRC module L1: "Time the lyrics" keeps its words next to the song
                self._save_timing(job)
            if items and meta.get("benchmark"):  # M8b: measured, not kept (the files go with tmp)
                produced = self._measure_only(job, items)
            elif items:
                produced = self._save(job, items, dict(meta, hw=hw) if hw else meta)
            else:
                job.close()
                produced = 0.0
            # B5: the songs are saved now. A failure in what is only learned or measured (a virus scanner that holds
            # a file) used to mark the job as failed, and Retry then made the songs a second time.
            try:
                self._learn(job, req, produced)
                warmup = (meta.get("benchmark") or {}).get("warmup")
                if produced > 0 and not warmup:  # a warm-up is not counted
                    gen = backend.generation_seconds([float(x.get("gen_seconds") or 0) for _p, x in items])
                    self._bench(job, meta, produced, hw, gen, cold="load" in job.seg_done or backend.loads_every_job)
            except Exception:  # noqa: BLE001
                traceback.print_exc()
            if produced > 0 and backend.uses_gpu(req) and not backend.loads_every_job:
                self.warmed = True  # YuE2 starts its own process every job: it never warms this one up
            job.progress, job.stage, job.state = 1.0, "Done", "done"
        except Exception as e:  # shown on the page; the full trace goes to the log
            if job.stop.is_set():
                job.state, job.stage = "stopped", "Stopped"
                print(f"[music-lab] job {job.id} stopped", flush=True)
            else:
                traceback.print_exc()
                job.state, job.error = "error", str(e) or e.__class__.__name__
        finally:
            stay_awake(False)
            if self.monitor is not None and self.monitor.job is not None:
                self.monitor.job_end()  # failed or stopped: the measurement is not kept
            job.finished = time.time()
            shutil.rmtree(tmp, ignore_errors=True)
            with self._lock:
                self._save_queue()

    def _bench(self, job: Job, meta: dict, produced: float, hw: dict, gen_s: float = 0.0,
               cold: Optional[bool] = None) -> None:
        """M8: one line per finished job in library/_bench.jsonl (app/bench.py). "load" in steps = a cold start;
        gen_s = the model's own generation time, without loading (M8b compares on that)."""
        info = self.monitor.info() if self.monitor is not None else {}
        row = {
            "job": job.id, "kind": job.kind, "model": meta.get("profile"), "mode": meta.get("mode", job.kind),
            "decoder": meta.get("decoder"), "sound": meta.get("lokr"), "versions": job.versions_made,
            "audio_s": round(produced, 1), "seconds": round(time.time() - (job.started or time.time()), 1),
            "gen_s": round(gen_s, 1) if gen_s > 0 else None,
            "steps": {k: round(v, 1) for k, v in job.seg_done.items()},
            "cold": ("load" in job.seg_done) if cold is None else cold,
            "hw": hw, "system": {k: info[k] for k in ("gpu", "arch", "vram_gb", "driver", "runtime", "torch")
                                 if k in info}}
        if meta.get("benchmark"):
            row["benchmark"] = meta["benchmark"]
        bench.record(self.library.root, row)

    def _measure_only(self, job: Job, items: list) -> float:
        """A benchmark job: how much audio came out, without adding it to the library."""
        job.enter("Saving")
        produced = sum(sf.info(path).duration for path, _extra in items)
        job.versions_made = len(items)
        job.close()
        return produced

    def _save(self, job: Job, items: list, meta: dict) -> float:
        """items = [(audio path, extra meta)] -> library entries. Returns the audio seconds that came out."""
        job.enter("Saving")
        produced = 0.0
        for i, (path, extra) in enumerate(items, 1):
            extra = dict(extra)
            words = extra.pop("words", None)  # LRC module L1: its own file next to the song, not in meta.json
            entry = self.library.add(path, dict(meta, batch=job.id, version=i, **extra))
            job.entries.append(entry["id"])
            produced += entry["duration"]
            if words:
                try:
                    self.library.save_words(entry["id"], words)
                except Exception:  # noqa: BLE001  the song is kept; "Time the lyrics" can make it again
                    traceback.print_exc()
        job.versions_made = len(items)
        job.close()
        return produced

    def _save_timing(self, job: Job) -> None:
        """A finished "Time the lyrics": the words go next to their song, the job keeps only the counts (the page
        polls the job, the whole timing does not need to travel with every poll)."""
        entry_id, doc = job.result["timed"], job.result.pop("words", None)
        if not doc:
            raise RuntimeError("The timing came out empty.")
        try:
            meta = self.library.save_words(entry_id, doc)
        except KeyError:
            raise RuntimeError("That song is not in the library any more (deleted while its lyrics were being timed).")
        job.result = dict(meta.get("lyric_timing") or {}, timed=entry_id)
