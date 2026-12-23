"""Model plug-ins. Add a new model here (see base.py)."""
from .ace import AceBackend
from .base import MODES, Backend, Mode, ModelCard, card_of
from .flash import FlashBackend
from .yue2 import YuE2Backend


def all_backends(engine, scores_root: str) -> list:
    return [AceBackend(engine), YuE2Backend(scores_root), FlashBackend()]


__all__ = ["MODES", "AceBackend", "Backend", "FlashBackend", "Mode", "ModelCard", "YuE2Backend", "all_backends",
           "card_of"]
