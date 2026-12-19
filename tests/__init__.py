"""Runs before every test module: the tests get their OWN library, queue and scores, never your own.

16 Dec 2026: since app/settings.py reads the paths at the very first import, the old per-module
os.environ["MUSICLAB_LIBRARY"] came too late when another test module had imported the studio first. test_cover_server
then put a real cover job in the real queue file; the next real start ran it (3 x "Song · cover" in the library, and
5 minutes of YuE2 before a real job). Setting it here, before anything of the studio is imported, closes that.
"""
import os
import tempfile

os.environ["MUSICLAB_LIBRARY"] = tempfile.mkdtemp(prefix="ace_tests_library_")
os.environ["MUSICLAB_HARDWARE"] = "off"  # M8a: the tests never read the real card (test_hardware uses fakes)
# M12: sounds are downloaded into the Own sounds folder; the tests get their own (your own sounds are never touched)
os.environ["MUSICLAB_LORAS"] = tempfile.mkdtemp(prefix="ace_tests_loras_")


def TestClient(app, **kw):  # noqa: N802  (stands in for fastapi's TestClient)
    """Like the studio's own page: its own address and the header X-Music-Lab (19 Dec: the server refuses every
    change without that header, and every request to another host name)."""
    from fastapi.testclient import TestClient as Client
    kw.setdefault("base_url", "http://127.0.0.1")
    kw.setdefault("headers", {"X-Music-Lab": "1"})
    return Client(app, **kw)
