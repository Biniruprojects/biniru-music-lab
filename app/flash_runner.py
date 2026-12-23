"""Runs INSIDE ACE Music v1 Flash's own environment (<engine>\\flash\\venv), started by app/flash.py. Never imported
by the studio.

  python flash_runner.py --request req.json --models <dir> --out <dir> --seeds 1,2 --stop <file>

Follows ACE Music's own command line (acemusic/generate.py, v0.3.4): one Pipeline (the language model and the audio
models load once, in their own processes), one Session per version. Prints for the studio, one line each:
  [runner] loading                    the model processes start
  [runner] loaded {"seconds"}         they are ready
  [runner] version {"index", "of"}
  [runner] event {"event", "stage"}   stage_end of plan / abc / music (measured 22 Dec: the plan takes about 1 s once
                                      Triton's kernels are built, 114 s the very first time), first_pcm (first sound)
  [runner] progress {"stage", "current", "total"}    stage: music (tokens of the song), dit, first_window
  [runner] done {"path", "seed", "seconds", "duration", "plan"}
Stop: the studio creates the stop file. The runner cancels the version it is making and closes the model processes,
which hold the card; the studio ends the whole process tree as well if that takes too long.
"""
import argparse
import json
import os
import sys
import threading
import time
from pathlib import Path

from acemusic.audio_output import committed_pcm, write_audio
from acemusic.backend import add_model_arguments, worker_commands
from acemusic.host.encoding import utf8_streams
from acemusic.host.logging_setup import configure
from acemusic.options import validate_options
from acemusic.pipeline import Pipeline
from acemusic.session import Session
from acemusic.timeline import SAMPLE_RATE

STOPPED = 3  # exit code when the stop file ended the run


def say(kind: str, data=None) -> None:
    print("[runner] " + kind + ("" if data is None else " " + json.dumps(data, ensure_ascii=False)), flush=True)


class Reporting(Session):
    """A Session that also tells the studio how far it is, at most a few times per second."""

    last = 0.0

    def emit(self, event: str, **fields):
        super().emit(event, **fields)
        if event in ("stage_end", "first_pcm"):  # a stage is done (plan, abc, music), the first sound is there
            say("event", {"event": event, "stage": fields.get("stage") or ""})
        elif event == "generation_progress":
            now = time.time()
            if now - self.last >= 0.5 or fields.get("current") == fields.get("total"):
                self.last = now
                say("progress", {k: fields.get(k) for k in ("stage", "current", "total")})


def options_of(request: dict, seed: int) -> dict:
    """The song's settings, as ACE Music's command line passes them (generate.py): cfg 1, fixed windows, streaming."""
    return validate_options(dict(
        caption=request["caption"], lyrics=request.get("lyrics") or "", seed=seed,
        duration=request.get("duration"), bpm=request.get("bpm"), keyscale=request.get("keyscale") or None,
        language=request.get("language") or None, abc=bool(request.get("abc")), music=True,
        cfg_scale=1, fixed_window=True, streaming=True))


def main():
    utf8_streams()
    ap = argparse.ArgumentParser()
    ap.add_argument("--request", required=True)
    ap.add_argument("--models", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--seeds", required=True)
    ap.add_argument("--stop", required=True)
    a = ap.parse_args()
    request = json.loads(Path(a.request).read_text(encoding="utf-8"))
    seeds = [int(s) for s in a.seeds.split(",") if s.strip()]
    out = Path(a.out)
    sessions = out / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    for seed in seeds:  # a wrong setting is reported before the models load
        options_of(request, seed)
    model_args = argparse.ArgumentParser()
    add_model_arguments(model_args)
    model_args = model_args.parse_args(["--models", a.models])
    configure("cli")
    stop = Path(a.stop)
    current = {"session": None}
    stopped = threading.Event()

    def watch():
        while not stopped.is_set():
            if stop.exists():
                stopped.set()
                session = current["session"]
                if session is not None:
                    session.request_cancel()
                return
            time.sleep(0.3)

    threading.Thread(target=watch, name="flash-stop", daemon=True).start()
    say("loading")
    t_load = time.time()
    pipeline = Pipeline(worker_commands(model_args), out / "logs", quiet=True)
    try:
        for worker in dict.fromkeys(pipeline.workers.values()):  # the DiT and the decoder share one worker
            worker.wait_ready()
        say("loaded", {"seconds": round(time.time() - t_load, 1)})
        for i, seed in enumerate(seeds, 1):
            if stopped.is_set():
                break
            say("version", {"index": i, "of": len(seeds)})
            t0 = time.time()
            session = Reporting(sessions, options_of(request, seed))
            current["session"] = session
            if stopped.is_set():
                session.request_cancel()
            pipeline.run(session)
            if stopped.is_set():
                break
            if session.status != "complete":
                error = next((e["message"] for e in reversed(session.events) if e["event"] == "error"), "")
                raise RuntimeError(f"ACE Music v1 Flash stopped: {session.status} {error}".strip())
            audio = committed_pcm(session.pcm)
            if not len(audio):
                raise RuntimeError("ACE Music v1 Flash made no audio.")
            path = out / f"v{i}.flac"  # the library keeps audio.flac; 24 bit, with Flash's own gain and soft clip
            write_audio(audio, path, "flac")
            state = session.state if isinstance(session.state, dict) else {}
            say("done", {"path": str(path), "seed": seed, "seconds": round(time.time() - t0, 1),
                         "duration": round(len(audio) / SAMPLE_RATE, 2), "plan": state.get("plan") or ""})
    finally:
        pipeline.close()
    if stopped.is_set():
        sys.exit(STOPPED)


if __name__ == "__main__":
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")
    main()
