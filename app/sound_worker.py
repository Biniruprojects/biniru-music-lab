"""One sound download (M12) in its own process, so Stop can end it at once. Started by app/sounds.py:

  <python> -m app.sound_worker <plan.json> <own sounds folder>      (from the studio folder)

HuggingFace only, public repos, no account. Half-finished files stay in <own sounds folder>/.downloads, so a next
download of the same sound continues where this one stopped.
"""
import json
import sys

from .sounds import install


def main():
    with open(sys.argv[1], encoding="utf-8") as f:
        plan = json.load(f)
    install(plan, sys.argv[2])
    print("[download] done", flush=True)


if __name__ == "__main__":
    main()
