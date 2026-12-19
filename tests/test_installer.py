"""De eigen installer (19 dec): motormap, lock, pc-controle en downloads die verdergaan waar ze stopten.

De eisen: voortgang, hervatten, exact dezelfde versies, niets erbuiten wijzigen, de kaart echt laten rekenen,
verdergaan na een fout, een deelbaar logboek, en de pc nakijken vóór de gigabytes. Hier alles wat zonder internet
en zonder grafische kaart te toetsen valt; de echte installatie staat in de commit.

  venv_rocm python -m unittest tests.test_installer   (vanuit de studiomap)
"""
import hashlib
import http.server
import importlib.util
import io
import os
import shutil
import tempfile
import threading
import unittest
import zipfile
from unittest import mock

from app import settings

STUDIO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("installer", os.path.join(STUDIO, "install", "install.py"))
inst = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(inst)

DATA = os.urandom(3 * 1024 * 1024 + 123)
SHA = hashlib.sha256(DATA).hexdigest()


class Server(http.server.BaseHTTPRequestHandler):
    """Serves DATA. ignore_range: always everything (200); cut: the first answer stops after that many bytes;
    seen: the Range headers that came in."""
    ignore_range = False
    cut = None
    seen = []
    wrong = False  # K: a proxy page: always 200, always the same short body, whatever was asked

    def log_message(self, *a):
        pass

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/gone"):
            self.send_error(404)
            return
        Server.seen.append(self.headers.get("Range"))
        if Server.wrong:
            body = b"<html>blocked by the network</html>"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        start = 0
        rng = self.headers.get("Range")
        if rng and not Server.ignore_range:
            start = int(rng.split("=")[1].rstrip("-"))
            if start >= len(DATA):
                self.send_response(416)
                self.end_headers()
                return
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(DATA) - 1}/{len(DATA)}")
        else:
            self.send_response(200)
        body = DATA[start:]
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if Server.cut is not None:
            body, Server.cut = body[:Server.cut], None
            self.wfile.write(body)
            self.wfile.flush()
            self.close_connection = True
            return
        self.wfile.write(body)


class Downloads(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()
        cls.url = f"http://127.0.0.1:{cls.httpd.server_address[1]}/file.bin"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ace_tests_install_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        for name, value in (("DOWNLOADS", self.dir), ("_log", None)):
            p = mock.patch.object(inst, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(inst.time, "sleep", lambda s: None)  # no waiting between tries
        p.start()
        self.addCleanup(p.stop)
        Server.ignore_range, Server.cut, Server.seen, Server.wrong = False, None, [], False
        self.item = {"url": self.url, "name": "file.bin", "size": len(DATA), "sha256": SHA}

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def test_fresh(self):
        progress = inst.Progress(len(DATA))
        with mock.patch("builtins.print"):
            path = inst.download(self.item, progress)
        self.assertEqual(self.read(path), DATA)
        self.assertEqual(progress.done, len(DATA))
        self.assertFalse(os.path.exists(path + ".part"))

    def test_resumes_where_it_stopped(self):
        """Eis 2: wat er al is, wordt niet opnieuw gehaald."""
        with open(os.path.join(self.dir, "file.bin.part"), "wb") as f:
            f.write(DATA[:1_000_000])
        path = inst.download(self.item)
        self.assertEqual(self.read(path), DATA)
        self.assertEqual(Server.seen, ["bytes=1000000-"])

    def test_connection_breaks_off(self):
        Server.cut = 500_000
        with mock.patch("builtins.print"):
            path = inst.download(self.item)
        self.assertEqual(self.read(path), DATA)
        self.assertEqual(Server.seen, [None, "bytes=500000-"])

    def test_server_that_starts_again(self):
        """A server without Range support sends everything again: the .part starts over instead of growing."""
        Server.ignore_range = True
        with open(os.path.join(self.dir, "file.bin.part"), "wb") as f:
            f.write(DATA[:1_000_000])
        progress = inst.Progress(len(DATA))
        with mock.patch("builtins.print"):
            path = inst.download(self.item, progress)
        self.assertEqual(self.read(path), DATA)
        self.assertEqual(progress.done, len(DATA))

    def test_already_whole(self):
        with open(os.path.join(self.dir, "file.bin.part"), "wb") as f:
            f.write(DATA)
        path = inst.download(self.item)
        self.assertEqual(self.read(path), DATA)
        self.assertEqual(Server.seen, [])  # size known and reached: not even asked
        self.assertEqual(inst.download(self.item), path)  # a second time: the finished file is used
        self.assertEqual(Server.seen, [])

    def test_unknown_size(self):
        item = dict(self.item, size=None, sha256=None)
        self.assertEqual(self.read(inst.download(item)), DATA)

    def test_damaged_twice(self):
        item = dict(self.item, sha256="0" * 64)
        with self.assertRaises(inst.InstallError) as e:
            inst.download(item)
        self.assertIn("damaged twice", str(e.exception))
        self.assertFalse(os.listdir(self.dir))  # nothing half left behind
        self.assertEqual(len(Server.seen), 2)

    def test_proxy_page_does_not_loop_for_ever(self):
        """19 Dec review (K): a server that always answers 200 with something of the wrong size made it start again
        and again, without end."""
        Server.wrong = True
        with mock.patch("builtins.print"), self.assertRaises(inst.InstallError) as e:
            inst.download(self.item)
        self.assertIn("keeps sending something else", str(e.exception))
        self.assertLess(len(Server.seen), 12)

    def test_speed_does_not_count_what_was_there(self):
        """19 Dec review (N): right after a resume it showed GB/s."""
        p = inst.Progress(10_000_000_000)
        p.skip(9_000_000_000)
        self.assertEqual(p.done, 9_000_000_000)
        self.assertEqual(p.speed(), 0.0)

    def test_gone(self):
        item = dict(self.item, url=self.url.replace("file.bin", "gone"))
        with self.assertRaises(inst.InstallError) as e:
            inst.download(item)
        self.assertIn("no longer", str(e.exception))

    def test_no_connection_stops_after_retries(self):
        item = dict(self.item, url="http://127.0.0.1:9/file.bin")  # nothing listens there
        with mock.patch("builtins.print"), mock.patch.object(inst, "RETRIES", 2), \
                self.assertRaises(inst.InstallError) as e:
            inst.download(item)
        self.assertIn("continues where it stopped", str(e.exception))


class Lock(unittest.TestCase):
    def test_amd_files_point_to_the_downloads(self):
        original = inst.read_lock(inst.LOCK)
        with mock.patch.object(inst, "DOWNLOADS", r"C:\Users\Jan Peeters\AppData\Local\BiniruMusicLab\downloads"):
            lines = inst.lock_lines()
        self.assertEqual(len(lines), len(original))
        self.assertEqual(len(lines), 124)
        local = [line for line in lines if " @ file:///" in line]
        self.assertEqual(len(local), len(inst.AMD_FILES))
        self.assertFalse([line for line in lines if "repo.radeon.com" in line])
        torch = next(line for line in lines if line.startswith("torch @"))
        self.assertEqual(torch, "torch @ file:///C:/Users/Jan%20Peeters/AppData/Local/BiniruMusicLab/downloads/"
                                "torch-2.9.1+rocmsdk20260116-cp312-cp312-win_amd64.whl --hash=sha256:"
                                "acd7a029ad3e9f86c36b6a1c9baf191231487be85b35675a17c08d68dd8c9475")
        self.assertEqual(inst.wanted(lines), inst.wanted(original))  # same packages, same versions, same files

    def test_every_package_has_its_sha256(self):
        """F (19 Dec): uv pip sync --require-hashes. Every line of the three locks carries a sha256: PyPI's for a
        package, the pinned one for a downloaded file. Only the YuE code (a folder) has none."""
        here = os.path.dirname(inst.LOCK)
        for name, files in (("lock-amd-rocm72.txt", inst.AMD_FILES), ("lock-yue2.txt", inst.AMD_FILES),
                            ("lock-sheetsage2.txt", None)):
            if files is None:
                from_yue = importlib.util.spec_from_file_location("bml_yue2_for_hashes",
                                                                  os.path.join(here, "install_yue2.py"))
                yue2 = importlib.util.module_from_spec(from_yue)
                from_yue.loader.exec_module(yue2)
                files = yue2.TORCH_CPU
            for line in inst.lock_lines(os.path.join(here, name), files):
                if line != "-e ./YuE":
                    self.assertRegex(line, r" --hash=sha256:[0-9a-f]{64}$", f"{name}: {line}")

    def test_build_tools_pinned(self):
        """F (19 Dec): without --build-constraints uv built rocm and pretty-midi with whatever setuptools PyPI had
        (measured: uv 0.11.4 does not refuse an unlisted build tool, so the file lists every one they ask for)."""
        lines = inst.lock_lines(inst.BUILD, [])
        self.assertEqual(sorted(inst.wanted(lines)), ["packaging", "setuptools", "wheel"])
        for line in lines:
            self.assertRegex(line, r"^[a-z]+==[0-9.]+ --hash=sha256:[0-9a-f]{64}$")
        engine = tempfile.mkdtemp(prefix="ace_tests_Jan Peeters & é_")
        self.addCleanup(shutil.rmtree, engine, True)
        with mock.patch.object(inst, "ENGINE", engine):
            args = inst.sync_args()
        self.assertIn("--require-hashes", args)
        # uv cuts this value at spaces (19 Dec, a folder with spaces): a bare name, the file next to uv's cwd (ENGINE)
        name = args[args.index("--build-constraints") + 1]
        self.assertNotIn(" ", name)
        with open(os.path.join(engine, name), encoding="utf-8") as a, open(inst.BUILD, encoding="utf-8") as b:
            self.assertEqual(a.read(), b.read())

    def test_continuation_lines(self):
        tmp = tempfile.mkdtemp(prefix="ace_tests_lock_")
        self.addCleanup(shutil.rmtree, tmp, True)
        lock = os.path.join(tmp, "lock.txt")
        with open(lock, "w", encoding="utf-8") as f:
            f.write(f"# comment\nnumpy==2.4.6 \\\n    --hash=sha256:{'a' * 64} \\\n    --hash=sha256:{'b' * 64}\n\n"
                    f"six==1.17.0 --hash=sha256:{'c' * 64}\n")
        self.assertEqual(inst.lock_lines(lock, []),
                         [f"numpy==2.4.6 --hash=sha256:{'a' * 64} --hash=sha256:{'b' * 64}",
                          f"six==1.17.0 --hash=sha256:{'c' * 64}"])

    def test_only_known_line_shapes(self):
        """19 Dec review (J): an index, find-links, git+, http (not https) or marker line would fetch unchecked. F: a
        package without its sha256 too."""
        tmp = tempfile.mkdtemp(prefix="ace_tests_lock_")
        self.addCleanup(shutil.rmtree, tmp, True)
        good = f"numpy==2.4.6 --hash=sha256:{'a' * 64}\n"
        for bad in ("--index-url https://evil.example/simple", "--find-links https://evil.example/",
                    "evil @ git+https://evil.example/evil.git", "evil @ http://evil.example/evil-1.0-py3-none-any.whl",
                    "numpy==2.4.6; sys_platform == 'win32'", "-r other.txt", "six==1.17.0",
                    "six==1.17.0 --hash=sha256:abc", f"six==1.17.0 --hash=md5:{'a' * 32}",
                    f"six==1.17.0 --hash=sha256:{'a' * 64} --index-url https://evil.example/simple"):
            lock = os.path.join(tmp, "lock.txt")
            with open(lock, "w", encoding="utf-8") as f:
                f.write(good + bad + "\n")
            with self.assertRaises(inst.InstallError, msg=bad):
                inst.lock_lines(lock)
        with open(lock, "w", encoding="utf-8") as f:
            f.write(good)
        self.assertEqual(len(inst.lock_lines(lock)), 1)  # the good line alone passes: the bad one was refused

    def test_freeze_compares_alike(self):
        lock = [f"numpy==2.4.6 --hash=sha256:{'a' * 64}",
                "torch @ https://repo.radeon.com/x/torch-2.9.1+rocmsdk20260116-cp312-cp312-win_amd64.whl "
                f"--hash=sha256:{'b' * 64}", f"Pydantic_Core==2.46.4 --hash=sha256:{'c' * 64}"]
        freeze = ["numpy==2.4.6", "pydantic-core==2.46.4",
                  "torch @ file:///C:/E/downloads/torch-2.9.1%2Brocmsdk20260116-cp312-cp312-win_amd64.whl"]
        self.assertEqual(inst.wanted(lock), inst.wanted(freeze))
        self.assertNotEqual(inst.wanted(lock), inst.wanted(["numpy==2.4.5"] + freeze[1:]))


class Check(unittest.TestCase):
    def test_tiers(self):
        for name, level in (("AMD Radeon RX 9070", "yes"), ("AMD Radeon RX 9070 XT", "yes"),
                            ("AMD Radeon RX 9060 XT", "yes"), ("AMD Radeon AI PRO R9700", "yes"),
                            ("AMD Radeon RX 7900 XTX", "yes"), ("AMD Radeon RX 7800 XT", "yes"),
                            ("AMD Radeon PRO W7900", "yes"), ("AMD Radeon RX 7600", "maybe"),
                            ("AMD Radeon(TM) 8060S Graphics", "maybe"), ("AMD Radeon 890M Graphics", "maybe"),
                            ("AMD Radeon RX 6800 XT", "no"), ("AMD Radeon(TM) Graphics", "no"),
                            ("AMD Radeon 780M Graphics", "no"), ("NVIDIA GeForce RTX 4090", "nvidia")):
            self.assertEqual(inst.tier(name), level, name)

    def test_driver_versions(self):
        self.assertGreaterEqual(inst.version_tuple("26.8.1"), inst.DRIVER_MIN)
        self.assertGreaterEqual(inst.version_tuple("26.10.0"), inst.DRIVER_MIN)
        self.assertLess(inst.version_tuple("25.12.1"), inst.DRIVER_MIN)
        self.assertLess(inst.version_tuple("26.1"), inst.DRIVER_MIN)
        self.assertEqual(inst.version_tuple(""), ())

    def test_this_pc_reads(self):
        """The registry route works on this PC (whatever card it has)."""
        gpus = inst.read_gpus()
        self.assertIsInstance(gpus, list)
        self.assertTrue(all(g["name"] for g in gpus))

    def test_log_leaves_the_user_out(self):
        with mock.patch.dict(os.environ, {"USERPROFILE": r"C:\Users\Jan"}):
            self.assertEqual(inst.private(r"pad c:\users\jan\AppData\x en C:\Users\Jan\y"),
                             r"pad %USERPROFILE%\AppData\x en %USERPROFILE%\y")
        # 19 Dec review (C): as Python's repr writes it, as uv writes it, in a file:// URL, with an accented letter
        with mock.patch.dict(os.environ, {"USERPROFILE": "C:\\Users\\Zoë"}):
            for text in ("OSError: 'C:\\\\Users\\\\Zoë\\\\AppData'", "Built yue @ file:///C:/Users/Zo%C3%AB/AppData/x",
                         "at C:/Users/Zoë/AppData/Local", "C:\\Users\\Zoë\\AppData"):
                self.assertNotIn("Zo", inst.private(text), text)

    def test_path_length_of_the_engine(self):
        """With the longest user name Windows allows (20) the deepest file stays under 260 characters."""
        engine = os.path.join(r"C:\Users", "x" * 20, "AppData", "Local", "BiniruMusicLab")
        venv = os.path.join(engine, "ace", ".venv")
        self.assertLess(len(venv) + 1 + inst.DEEPEST, 260)


class EngineFolder(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ace_tests_engine_")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def patch(self, **values):
        for name, value in values.items():
            p = mock.patch.object(inst, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_never_someone_elses_folder(self):
        engine = os.path.join(self.dir, "BiniruMusicLab")
        os.makedirs(engine)
        with open(os.path.join(engine, "foto.jpg"), "w") as f:
            f.write("x")
        self.patch(ENGINE=engine, MARKER=os.path.join(engine, "biniru-engine.txt"),
                   DOWNLOADS=os.path.join(engine, "downloads"))
        with self.assertRaises(inst.InstallError):
            inst.prepare_engine()
        os.remove(os.path.join(engine, "foto.jpg"))
        inst.prepare_engine()  # empty: ours now
        self.assertTrue(os.path.isfile(os.path.join(engine, "biniru-engine.txt")))
        inst.prepare_engine()  # and again: still ours

    def test_unpack_one_inner_folder(self):
        archive = os.path.join(self.dir, "a.zip")
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("ACE-Step-1.5-6d467e4/acestep/__init__.py", "")
            z.writestr("ACE-Step-1.5-6d467e4/README.md", "hi")
        dest = os.path.join(self.dir, "ace")
        os.makedirs(os.path.join(dest, "old"))
        inst.unpack(archive, dest)
        self.assertEqual(sorted(os.listdir(dest)), ["README.md", "acestep"])
        self.assertFalse(os.path.exists(dest + ".unpacking"))

    def test_zip_packed_anew_is_still_the_same(self):
        """GitHub makes the ACE-Step zip on request: packed anew (other compression, other order) with the same
        files it is accepted; one changed byte is not."""
        def make(name, files, method):
            path = os.path.join(self.dir, name)
            with zipfile.ZipFile(path, "w", method) as z:
                for n, data in files:
                    z.writestr(n, data)
            return path
        files = [("ACE/acestep/a.py", b"print(1)\n" * 50), ("ACE/README.md", b"hi")]
        first = make("a.zip", files, zipfile.ZIP_DEFLATED)
        again = make("b.zip", list(reversed(files)), zipfile.ZIP_STORED)
        other = make("c.zip", [("ACE/acestep/a.py", b"print(2)\n" * 50), ("ACE/README.md", b"hi")],
                     zipfile.ZIP_DEFLATED)
        self.assertNotEqual(inst.sha256(first), inst.sha256(again))
        self.assertEqual(inst.zip_tree(first), inst.zip_tree(again))
        self.assertNotEqual(inst.zip_tree(first), inst.zip_tree(other))
        item = {"name": "ace.zip", "size": None, "sha256": inst.sha256(first), "tree": inst.zip_tree(first)}
        with mock.patch.object(inst, "_log", None):
            self.assertTrue(inst._matches(first, item))
            self.assertTrue(inst._matches(again, item))
            self.assertFalse(inst._matches(other, item))
        with open(os.path.join(self.dir, "kapot.zip"), "wb") as f:
            f.write(b"PK\x03\x04 niet echt")
        self.assertEqual(inst.zip_tree(os.path.join(self.dir, "kapot.zip")), "")

    def test_everything_is_pinned(self):
        """Demand 3: no download without its sha256."""
        for item in list(inst.FILES.values()) + inst.AMD_FILES:
            self.assertRegex(item["sha256"] or "", r"^[0-9a-f]{64}$", item["name"])
        self.assertEqual(sum(f["size"] for f in inst.AMD_FILES), 3_387_163_531)

    def test_rerun_keeps_the_environment(self):
        """19 Dec review (H): the environment was put aside INSIDE the folder that unpack() replaces whole."""
        engine = os.path.join(self.dir, "engine")
        ace = os.path.join(engine, "ace")
        os.makedirs(os.path.join(ace, ".venv", "Scripts"))
        open(os.path.join(ace, ".venv", "Scripts", "python.exe"), "w").close()
        archive = os.path.join(self.dir, "ace.zip")
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("ACE-Step-1.5-x/acestep/__init__.py", "")
        self.patch(ENGINE=engine, ACE=ace, VENV=os.path.join(ace, ".venv"), download=lambda item, progress=None: archive)
        with mock.patch("builtins.print"), mock.patch.object(inst, "_log", None):
            inst.get_ace({})
        self.assertTrue(os.path.isfile(os.path.join(ace, ".venv", "Scripts", "python.exe")))
        self.assertTrue(os.path.isdir(os.path.join(ace, "acestep")))

    def test_folder_size(self):
        with open(os.path.join(self.dir, "a.bin"), "wb") as f:
            f.write(b"x" * 1_000_000)
        self.assertAlmostEqual(inst.folder_gb(self.dir), 0.001, places=4)
        self.assertEqual(inst.folder_gb(os.path.join(self.dir, "not-there")), 0)

    def test_state_survives(self):
        self.patch(STATE=os.path.join(self.dir, "state.json"))
        self.assertEqual(inst.load_state(), {})
        inst.save_state({"ace": "abc", "amd": True})
        self.assertEqual(inst.load_state(), {"ace": "abc", "amd": True})


class StudioFindsTheEngine(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ace_tests_engine_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.studio = os.path.join(self.dir, "studio")
        self.engine = os.path.join(self.dir, "engine")
        os.makedirs(self.studio)
        os.makedirs(self.engine)
        for name, value in (("STUDIO", self.studio), ("ENGINE_DIR", self.engine),
                            ("ENGINE_READY", os.path.join(self.engine, "installed.txt")),
                            ("ENGINE_ACE", os.path.join(self.engine, "ace"))):
            p = mock.patch.object(settings, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_order(self):
        beside = os.path.join(self.studio, "ACE-Step-1.5")
        self.assertEqual(settings.default_ace_root(), beside)  # nothing anywhere: next to the studio (the menu)
        os.makedirs(os.path.join(self.engine, "ace", "acestep"))
        self.assertEqual(settings.default_ace_root(), beside)  # half installed: not yet
        open(settings.ENGINE_READY, "w").close()
        self.assertEqual(settings.default_ace_root(), os.path.join(self.engine, "ace"))
        os.makedirs(os.path.join(beside, "acestep"))
        self.assertEqual(settings.default_ace_root(), os.path.join(self.engine, "ace"))  # code without Python: no
        os.makedirs(os.path.join(beside, ".venv", "Scripts"))
        open(os.path.join(beside, ".venv", "Scripts", "pythonw.exe"), "w").close()
        self.assertEqual(settings.default_ace_root(), beside)  # a whole one next to the studio still comes first

    def test_ffmpeg_of_the_engine_comes_first(self):
        tools = os.path.join(self.engine, "ffmpeg", "bin")
        with mock.patch.dict(os.environ, {"PATH": r"C:\Windows"}):
            settings.add_engine_tools()
            self.assertEqual(os.environ["PATH"], r"C:\Windows")  # no ffmpeg in the engine: nothing changes
            os.makedirs(tools)
            open(os.path.join(tools, "ffmpeg.exe"), "w").close()
            settings.add_engine_tools()
            settings.add_engine_tools()
            self.assertEqual(os.environ["PATH"], tools + os.pathsep + r"C:\Windows")  # once


class Screen(unittest.TestCase):
    def test_progress_line(self):
        p = inst.Progress(3_400_000_000)
        p.samples = [(0.0, 0), (10.0, 100_000_000)]
        p.done = 1_700_000_000
        out = io.StringIO()
        with mock.patch("sys.stdout", out):
            p.draw()
        line = out.getvalue()
        self.assertIn(" 50%", line)
        self.assertIn("1.70 / 3.40 GB", line)
        self.assertIn("10.0 MB/s", line)
        self.assertIn("about 3 min left", line)

    def test_steps_and_actions_match(self):
        self.assertEqual(len(inst.STEPS), len(inst.ACTIONS))
        self.assertEqual(inst.ACTIONS[0], inst.check_pc)  # demand 8: the PC first


if __name__ == "__main__":
    unittest.main()
