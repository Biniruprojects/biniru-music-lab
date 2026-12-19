"""The recipe of a song (M5): the request that made it, rebuilt from its meta.json.

Used for "Recipe" (every setting back in the form, in one click) and for "More like this" (the same request again with
new seeds, or on another model). One place, so the form and the variants can never disagree about what a song was.
"""
from typing import Optional


def job_versions(meta: dict, library_metas: list) -> int:
    """How many songs the job of this song made (1 or 2). Songs of one job share meta["batch"] (the job id) and are
    numbered 1, 2. Deleted siblings are gone from the library, so the song's own number is the lower bound."""
    batch = meta.get("batch")
    found = [m.get("version") or 1 for m in library_metas if batch and m.get("batch") == batch]
    return max(1, min(2, max(found + [meta.get("version") or 1])))


def first_seed(meta: dict) -> Optional[int]:
    """The seed the job started with. A job of 2 gives its songs seed and seed + 1 (ACE-Step and YuE2 alike), so the
    recipe of version 2 must start one lower to make the same pair again."""
    seed = meta.get("seed")
    if seed is None:
        return None
    return max(0, int(seed) - ((meta.get("version") or 1) - 1))


def _scale(meta: dict) -> float:
    return 1.0 if meta.get("lokr_scale") is None else float(meta["lokr_scale"])


def recipe_of(meta: dict, versions: int = 1) -> Optional[dict]:
    """{"mode": create | remix | cover, "body": the request body of that route}. None for an imported song: it was
    not made here, so there is nothing to make again."""
    mode = meta.get("mode")
    seed = first_seed(meta)
    if mode == "create":
        return {"mode": "create", "body": {
            "style": meta.get("style", ""), "lyrics": meta.get("lyrics", ""),
            "instrumental": bool(meta.get("instrumental")), "bpm": meta.get("bpm"),
            "keyscale": meta.get("keyscale") or "", "duration": meta.get("duration_req"),
            "use_lm": meta.get("use_lm", True) is not False, "rewrite_style": bool(meta.get("rewrite_style")),
            "lokr": meta.get("lokr"), "lokr_scale": _scale(meta),
            "profile": meta.get("profile") or "standard", "decoder": meta.get("decoder") or "official",
            "seed": seed, "versions": versions}}
    if mode == "remix":
        r = meta.get("remix") or {}
        return {"mode": "remix", "body": {
            "source_id": r.get("source_id"), "entry_id": r.get("entry_id"), "start": r.get("start"),
            "end": r.get("end"), "keep": r.get("keep", 0.5), "method": r.get("method"),
            "source_caption": r.get("source_caption", ""),
            "style": meta.get("style", ""), "lyrics": meta.get("lyrics", ""),
            "instrumental": bool(meta.get("instrumental")), "bpm": meta.get("bpm"),
            "keyscale": meta.get("keyscale") or "", "lokr": meta.get("lokr"), "lokr_scale": _scale(meta),
            "profile": meta.get("profile") or "standard", "decoder": meta.get("decoder") or "official",
            "seed": seed, "versions": versions}}
    if mode == "cover":
        c = meta.get("cover") or {}
        return {"mode": "cover", "body": {
            "score_id": c.get("score_id"), "style": meta.get("style", ""), "lyrics": meta.get("lyrics", ""),
            "keep_chords": bool(c.get("keep_chords")), "source_id": c.get("source_id"),
            "entry_id": c.get("entry_id"), "start": c.get("start"), "end": c.get("end"),
            "seed": seed, "versions": versions}}
    return None


def plan_jobs(count: int, per_job: int) -> list:
    """Versions per job for "count more songs": as many full jobs as fit, then the rest (3 on ACE-Step = 2 + 1).
    Two versions in one job are cheaper on ACE-Step than two jobs of one (the songwriter plans both at once)."""
    per_job = max(1, per_job)
    out = []
    while count > 0:
        out.append(min(per_job, count))
        count -= out[-1]
    return out
