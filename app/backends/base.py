"""What every model plug-in ("backend") answers. The page and the job runner only ask these questions; they never
talk to ACE-Step or YuE2 themselves (bouwplan M1, 16 Dec 2026).

A new model = one new file in app/backends/ with a Backend subclass, added to all_backends(). Nothing else needs to
know how that model works inside.
"""
from dataclasses import asdict, dataclass, field
from typing import Optional

# The modes of the page, in tab order.
MODES = ("create", "cover", "remix")


@dataclass
class Mode:
    """One mode of one model. When ok is False the page greys the tab and shows `why` (one sentence, plain words)
    with a button to a model that can (`use`)."""
    ok: bool
    why: str = ""
    use: str = ""                                     # model key to suggest when not ok
    fields: tuple = ()                                # form fields this model uses in this mode (data-field names)
    max_seconds: int = 0                              # the longest song it makes here (0 = it has no Length field)


@dataclass
class ModelCard:
    """One entry of the model chooser."""
    key: str                                          # also stored as "profile" in the library meta
    backend: str
    label: str
    group: str                                        # optgroup in the chooser
    hint: str
    available: bool
    missing: str                                      # why not available
    license: str
    modes: dict = field(default_factory=dict)         # mode -> Mode
    lokr: bool = False                                # at least one own LoRA/LoKr sound fits this model
    default_versions: int = 2
    family: str = ""                                  # "2b" / "xl" for ACE-Step: which sounds fit (app/loras.py)

    def public(self) -> dict:
        d = asdict(self)
        d["modes"] = {m: asdict(v) for m, v in self.modes.items()}
        return d


class Backend:
    key = ""
    request_types: tuple = ()  # the dataclasses this backend runs; the queue file stores them by class name (M2)
    loads_every_job = False    # M8b: True = every job starts the model anew (a cold start each time)

    def cards(self) -> list:
        """The models of this backend, also the ones that are not installed (available=False)."""
        raise NotImplementedError

    def owns(self, req) -> bool:
        """True when this backend runs that request."""
        raise NotImplementedError

    def kind(self, req) -> str:
        """What the progress card calls the job: create, remix, cover, read."""
        return "job"

    def uses_gpu(self, req) -> bool:
        """True when the request needs the graphics card (then every other backend frees it first)."""
        return True

    def holds_gpu(self) -> bool:
        """True when this backend keeps something on the card between jobs."""
        return False

    def release_gpu(self) -> None:
        """Give the card back. The next job of this backend loads again by itself."""

    def needs_startup(self, req) -> bool:
        """True when the request must wait for (and needs) the models loaded at start-up."""
        return False

    def plan(self, req, rates: dict) -> dict:
        """Expected seconds per step, in order, for the progress bar."""
        return {}

    def run(self, job, req, tmp: str) -> list:
        """Make it. Returns [(audio path, extra meta)] per version; may set job.result / job.note."""
        raise NotImplementedError

    def learn(self, job, req, produced_seconds: float, timing) -> None:
        """Correct the time rates after a job (timing.learn(key, value))."""

    @staticmethod
    def generation_seconds(gen_seconds: list) -> float:
        """The job's own generation time from the versions' "gen_seconds" (M8b benchmark: loading the model is not in
        it). ACE-Step gives every version the time of the whole job, so: the highest. A backend that times each
        version on its own adds them up."""
        return max(gen_seconds, default=0.0)


def card_of(backends: list, key: str) -> Optional[ModelCard]:
    for b in backends:
        for c in b.cards():
            if c.key == key:
                return c
    return None
