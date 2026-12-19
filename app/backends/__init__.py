"""Model plug-ins. Add a new model here (see base.py)."""
from .ace import AceBackend
from .base import MODES, Backend, Mode, ModelCard, card_of
from .yue2 import YuE2Backend


def all_backends(engine, scores_root: str) -> list:
    return [AceBackend(engine), YuE2Backend(scores_root)]


__all__ = ["MODES", "AceBackend", "Backend", "Mode", "ModelCard", "YuE2Backend", "all_backends", "card_of"]
