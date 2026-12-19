"""The Stop button (bouwplan M2). Its own module so the engine, YuE2 and the job runner can share it without importing
each other."""


class Stopped(Exception):
    """The user pressed Stop. Raised from inside a model at the next moment it can be interrupted."""

    def __init__(self, msg: str = "Stopped"):
        super().__init__(msg)
