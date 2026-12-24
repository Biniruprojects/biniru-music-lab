"""Community looks (v1.2): de lijst, Add en Share, tegen een lokale nep-GitHub (http.server). Niets gaat naar buiten.

  venv_rocm python -m unittest tests.test_community   (vanuit de studiomap)
"""
import hashlib
import http.server
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.parse
import zipfile
from unittest import mock

TMP = tempfile.mkdtemp(prefix="ace_community_")
os.environ.setdefault("MUSICLAB_LIBRARY", os.path.join(TMP, "library"))  # vóór de import van de server

from tests import TestClient  # noqa: E402

from app import community, looks, server  # noqa: E402

BG = "vec3 background(vec2 uv) { return u_pal[0] + uv.y * u_bass; }\n"
LOOK = {"format": 1, "name": "Paper Test", "author": "Someone", "license": "MIT", "version": "1.0", "note": "A test.",
        "palettes": {"verse": ["#000000", "#222222", "#ffffff", "#ff8800"]},
        "layers": [{"type": "background", "shader": "bg.glsl"}, {"type": "typography", "style": "lines"}]}
WEBP = b"RIFF\x10\x00\x00\x00WEBPVP8 " + b"\x00" * 20


def zip_bytes(key, look=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{key}/look.json", json.dumps(look or dict(LOOK)))
        z.writestr(f"{key}/bg.glsl", BG)
        z.writestr(f"{key}/LICENSE.txt", "MIT License\n")
    return buf.getvalue()


class FakeGitHub:
    """A folder served over http://127.0.0.1:<port>/, laid out like the looks repository."""

    def __init__(self):
        self.dir = tempfile.mkdtemp(prefix="ace_fakegh_")
        handler = lambda *a, **k: http.server.SimpleHTTPRequestHandler(*a, directory=self.dir, **k)  # noqa: E731
        http.server.SimpleHTTPRequestHandler.log_message = lambda *a: None
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}/"

    def put(self, path, data):
        full = os.path.join(self.dir, *path.split("/"))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "wb") as f:
            f.write(data)

    def publish(self, entries):
        self.put("index.json", json.dumps({"format": 1, "looks": entries}).encode())

    def look(self, key, version="1.0", data=None, preview=WEBP, **over):
        data = data or zip_bytes(key, dict(LOOK, version=version, name=over.pop("name", "Paper Test")))
        self.put(f"dist/{key}.zip", data)
        if preview:
            self.put(f"looks/{key}/preview.webp", preview)
        return dict({"key": key, "name": "Paper Test", "author": "Someone", "license": "MIT", "version": version,
                     "note": "A test.", "zip": f"dist/{key}.zip", "sha256": hashlib.sha256(data).hexdigest(),
                     "size": len(data), "preview": f"looks/{key}/preview.webp" if preview else "",
                     "submitter": "someone", "added": "2026-12-23"}, **over)

    def close(self):
        self.httpd.shutdown()
        shutil.rmtree(self.dir, ignore_errors=True)


class Base(unittest.TestCase):
    def setUp(self):
        self.gh = FakeGitHub()
        self.addCleanup(self.gh.close)
        self.lib = tempfile.mkdtemp(prefix="ace_comlib_")
        self.addCleanup(shutil.rmtree, self.lib, True)
        p = mock.patch.object(community, "BASE", self.gh.base)
        p.start()
        self.addCleanup(p.stop)
        community._cache.update(at=0.0, looks=None)


class LijstTest(Base):
    def test_de_lijst_met_alleen_wat_klopt(self):
        good = self.gh.look("paper-test")
        bad = [dict(good, key="Bad Key"), dict(good, key="no-sha", sha256="xyz"), dict(good, key="big", size=10**7),
               dict(good, key="nc", license="CC-BY-NC-4.0"), dict(good, key="far", preview="../../secret.png"), "nope"]
        self.gh.publish([good] + bad)
        r = community.listing(self.lib)
        keys = [x["key"] for x in r["looks"]]
        self.assertEqual(keys, ["paper-test", "far"])  # "far" stays, but without its picture
        self.assertFalse(r["looks"][1]["preview"])
        self.assertNotIn("sha256", r["looks"][0])  # the page does not need it
        self.assertEqual(r["repo"], community.REPO_URL)

    def test_github_onbereikbaar_zegt_het_gewoon(self):
        with mock.patch.object(community, "BASE", "http://127.0.0.1:9/"):
            with self.assertRaises(community.CommunityError) as e:
                community.index(force=True)
        self.assertIn("could not be reached", str(e.exception))

    def test_geen_pad_naar_buiten(self):
        for path in ("../x", "/etc/passwd", "https://evil.example/x.zip", "a//b", "dist/../index.json"):
            with self.assertRaises(community.CommunityError):
                community._url(path)


class AddTest(Base):
    def test_toevoegen_en_bijwerken(self):
        self.gh.publish([self.gh.look("paper-test")])
        look = community.install("paper-test", self.lib)
        self.assertEqual(look["key"], "paper-test")
        self.assertTrue(os.path.isfile(os.path.join(looks.own_folder(self.lib), "paper-test", "look.json")))
        self.assertEqual(community.installed(self.lib)["paper-test"]["version"], "1.0")
        c = community.listing(self.lib)["looks"][0]
        self.assertEqual((c["added_here"], c["update"]), (True, False))
        community._cache.update(at=0.0, looks=None)
        self.gh.publish([self.gh.look("paper-test", version="1.1")])
        self.assertTrue(community.listing(self.lib)["looks"][0]["update"])
        with self.assertRaises(looks.LookExists):  # updating asks first, like Add a look…
            community.install("paper-test", self.lib)
        community.install("paper-test", self.lib, replace=True)
        self.assertEqual(community.installed(self.lib)["paper-test"]["version"], "1.1")

    def test_een_andere_zip_dan_de_lijst_zegt(self):
        e = self.gh.look("paper-test")
        self.gh.put("dist/paper-test.zip", zip_bytes("paper-test", dict(LOOK, note="Changed after the list")))
        self.gh.publish([e])
        with self.assertRaises(community.CommunityError) as x:
            community.install("paper-test", self.lib)
        self.assertIn("not the one the community list names", str(x.exception))
        self.assertFalse(os.path.isdir(os.path.join(looks.own_folder(self.lib), "paper-test")))

    def test_een_zip_met_een_andere_naam(self):
        data = zip_bytes("other-name")
        self.gh.publish([self.gh.look("paper-test", data=data)])
        with self.assertRaises(community.CommunityError):
            community.install("paper-test", self.lib)
        own = looks.own_folder(self.lib)
        self.assertFalse(os.path.isdir(own) and os.listdir(own))  # 1.2.1: nothing at all is touched now

    def test_een_andere_mapnaam_raakt_je_eigen_look_niet(self):
        """1.2.1 (review M1/C2): een lijst die bij een andere map hoort, met Replace (of Update). Vroeger werd je eigen
        look met die mapnaam eerst vervangen en daarna gewist, met de melding 'nothing was added'."""
        zp = os.path.join(self.lib, "eigen.zip")
        with open(zp, "wb") as f:
            f.write(zip_bytes("mine-test", dict(LOOK, name="Mine Test", note="Mijn eigen versie")))
        looks.import_zip(zp, self.lib)
        os.remove(zp)
        self.gh.publish([self.gh.look("paper-test", data=zip_bytes("mine-test"))])
        for replace in (False, True):
            with self.assertRaises(community.CommunityError) as e:
                community.install("paper-test", self.lib, replace=replace)
            self.assertIn("another name", str(e.exception))
        with open(os.path.join(looks.own_folder(self.lib), "mine-test", "look.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["note"], "Mijn eigen versie")  # onaangeroerd
        self.assertEqual(sorted(os.listdir(looks.own_folder(self.lib))), ["mine-test"])

    def test_onzichtbare_tekens_in_de_lijst(self):
        """1.2.1 (review L4): de lijst toont geen naam die anders leest dan hij is (RLO, tekens van nul breed)."""
        entry = self.gh.look("paper-test")
        entry.update(name="Paper‮Test​", author="So​meone")
        self.gh.publish([entry])
        e = community.listing(self.lib)["looks"][0]
        self.assertEqual((e["name"], e["author"]), ("PaperTest", "Someone"))

    def test_wat_de_studio_weigert(self):
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr("paper-test/look.json", json.dumps(LOOK))
            z.writestr("paper-test/bg.glsl", BG)
            z.writestr("paper-test/hack.js", "alert(1)")
        self.gh.publish([self.gh.look("paper-test", data=bad.getvalue())])
        with self.assertRaises(looks.LookError):
            community.install("paper-test", self.lib)

    def test_plaatje_en_cache(self):
        self.gh.publish([self.gh.look("paper-test")])
        data, kind = community.preview("paper-test", self.lib)
        self.assertEqual((data, kind), (WEBP, "image/webp"))
        os.remove(os.path.join(self.gh.dir, "looks", "paper-test", "preview.webp"))
        self.assertEqual(community.preview("paper-test", self.lib)[0], WEBP)  # from library/_community/previews
        community._cache.update(at=0.0, looks=None)
        self.gh.publish([self.gh.look("html-test", preview=b"<html>not a picture</html>")])
        with self.assertRaises(community.CommunityError):
            community.preview("html-test", self.lib)


class DelenTest(unittest.TestCase):
    def test_de_formulierlink(self):
        url = community.share_link({"name": "Paper & Dahlia", "author": "Zoë", "license": "CC-BY-4.0"})
        self.assertTrue(url.startswith(community.FORM + "?"))
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.assertEqual((q["template"], q["name"], q["author"], q["license"], q["title"]),
                         (["look.yml"], ["Paper & Dahlia"], ["Zoë"], ["CC-BY-4.0"], ["Look: Paper & Dahlia"]))
        self.assertNotIn("license", urllib.parse.parse_qs(urllib.parse.urlsplit(
            community.share_link({"name": "X", "author": "Y", "license": "weird"})).query))
        with self.assertRaises(community.CommunityError):
            community.share_link({"name": "x" * 9000, "author": "y"})


class RoutesTest(Base):
    def setUp(self):
        super().setUp()
        self.c = TestClient(server.app)
        self.root = server.library.root
        self.own = looks.own_folder(self.root)
        self.addCleanup(lambda: [shutil.rmtree(os.path.join(self.own, k), True) for k in ("paper-test", "mine-test")])
        self.addCleanup(shutil.rmtree, community.folder(self.root), True)

    def test_bladeren_toevoegen_delen(self):
        self.gh.publish([self.gh.look("paper-test")])
        r = self.c.get("/api/lyricvideo/community")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["looks"][0]["key"], "paper-test")
        img = self.c.get("/api/lyricvideo/community/paper-test/preview")
        self.assertEqual((img.status_code, img.headers["content-type"]), (200, "image/webp"))
        r = self.c.post("/api/lyricvideo/community/paper-test", json={})
        self.assertEqual(r.status_code, 200, r.text)
        mine = next(lk for lk in r.json()["looks"] if lk["key"] == "paper-test")
        self.assertTrue(mine["own"] and mine["community"])
        self.assertEqual(self.c.post("/api/lyricvideo/community/paper-test", json={}).status_code, 409)
        self.assertEqual(self.c.get("/api/lyricvideo/share/paper-test").status_code, 400)  # from there already
        self.assertEqual(self.c.get("/api/lyricvideo/share/neon-grid").status_code, 404)  # the studio's own
        zp = os.path.join(TMP, "mine-test.zip")
        with open(zp, "wb") as f:
            f.write(zip_bytes("mine-test", dict(LOOK, name="Mine Test")))
        looks.import_zip(zp, self.root)
        r = self.c.get("/api/lyricvideo/share/mine-test").json()
        self.assertIn("name=Mine%20Test", r["url"])
        self.assertEqual(r["zip"], "/api/lyricvideo/looks/mine-test/zip")

    def test_een_eigen_versie_is_niet_meer_van_de_community(self):
        """1.2.1 (review L1/C3): installed.json werd nooit opgeruimd. Een eigen zip met dezelfde mapnaam, of eerst
        verwijderen, bleef 'from the community': Share geweigerd en Update overschreef hem zonder vragen."""
        self.addCleanup(lambda: shutil.rmtree(os.path.join(self.own, "preview"), True))
        self.gh.publish([self.gh.look("paper-test")])
        self.assertEqual(self.c.post("/api/lyricvideo/community/paper-test", json={}).status_code, 200)
        self.assertIn("paper-test", community.installed(self.root))
        own = ("paper-test.zip", zip_bytes("paper-test", dict(LOOK, name="Paper Test", note="Mijn bewerking")), "application/zip")
        r = self.c.post("/api/lyricvideo/looks/import?replace=true", files={"file": own})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("paper-test", community.installed(self.root))
        mine = next(lk for lk in r.json()["looks"] if lk["key"] == "paper-test")
        self.assertFalse(mine.get("community"))
        self.assertEqual(self.c.get("/api/lyricvideo/share/paper-test").status_code, 200)  # nu wel te delen
        community._cache.update(at=0.0, looks=None)
        self.assertEqual(self.c.post("/api/lyricvideo/community/paper-test?replace=true", json={}).status_code, 200)
        self.assertEqual(self.c.delete("/api/lyricvideo/looks/paper-test").status_code, 200)
        self.assertNotIn("paper-test", community.installed(self.root))  # verwijderd = vergeten
        prev = ("preview.zip", zip_bytes("preview", dict(LOOK, name="Preview Look")), "application/zip")
        self.assertEqual(self.c.post("/api/lyricvideo/looks/import", files={"file": prev}).status_code, 200)
        self.assertEqual(self.c.get("/api/lyricvideo/share/preview").status_code, 200)  # C13: geen botsing meer

    def test_delen_zegt_vooraf_dat_een_naam_bezet_is(self):
        """23 dec: een naam die al bestaat. Het Share-venster zegt het vóór GitHub opengaat: dezelfde map, of
        dezelfde naam zoals de studio namen vergelijkt. GitHub onbereikbaar = geen melding (de repo keurt daarna)."""
        self.gh.publish([self.gh.look("paper-test")])
        zp = os.path.join(TMP, "share.zip")

        def share(key, name):
            with open(zp, "wb") as f:
                f.write(zip_bytes(key, dict(LOOK, name=name)))
            looks.import_zip(zp, self.root, replace=True)
            r = self.c.get(f"/api/lyricvideo/share/{key}")
            self.assertEqual(r.status_code, 200, r.text)
            return r.json()

        self.assertEqual(share("mine-test", "Mine Test")["taken"], "")
        taken = share("mine-test", "PAPER test")["taken"]  # another folder, the same name
        self.assertIn("“Paper Test” by Someone already (folder paper-test)", taken)
        self.assertIn("Update of your own look", taken)
        self.assertIn("folder paper-test", share("paper-test", "Another Name")["taken"])  # the same folder
        community._cache.update(at=0.0, looks=None)
        with mock.patch.object(community, "BASE", "http://127.0.0.1:9/"):
            r = share("mine-test", "PAPER test")
        self.assertEqual(r["taken"], "")
        self.assertIn("name=PAPER%20test", r["url"])  # sharing still works

    def test_onbereikbaar_is_502_met_uitleg(self):
        with mock.patch.object(community, "BASE", "http://127.0.0.1:9/"):
            r = self.c.get("/api/lyricvideo/community?refresh=true")
        self.assertEqual(r.status_code, 502)
        self.assertIn("could not be reached", r.json()["detail"])


def tearDownModule():
    shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
