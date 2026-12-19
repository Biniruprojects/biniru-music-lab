"""YuE2 + SheetSage2 vanuit de pagina (19 dec): lock, gewichten in HuggingFace's eigen indeling, de motor-map, en
het proces achter de knop (starten, voortgang, stoppen, fout). Zonder internet en zonder kaart; de echte installatie
staat in de commit.

  venv_rocm python -m unittest tests.test_install_yue2   (vanuit de studiomap)
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import textwrap
import time
import unittest
import urllib.parse
from unittest import mock

from app import settings, yue_install

STUDIO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("installer_yue2", os.path.join(STUDIO, "install", "install_yue2.py"))
yue = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(yue)


class Locks(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(yue.base, "DOWNLOADS", r"C:\Users\Jan Peeters\AppData\Local\BiniruMusicLab\downloads")
        p.start()
        self.addCleanup(p.stop)

    def test_yue2_environment(self):
        lines = yue.base.lock_lines(yue.LOCK_YUE, yue.AMD_FILES)
        self.assertEqual(len(lines), 36)
        self.assertEqual(len(yue.AMD_FILES), 5)  # the engine's AMD files without torchvision/torchaudio
        self.assertFalse([line for line in lines if "repo.radeon.com" in line])
        self.assertIn("torch @ file:///C:/Users/Jan%20Peeters/AppData/Local/BiniruMusicLab/downloads/"
                      "torch-2.9.1+rocmsdk20260116-cp312-cp312-win_amd64.whl --hash=sha256:"
                      "acd7a029ad3e9f86c36b6a1c9baf191231487be85b35675a17c08d68dd8c9475", lines)
        self.assertIn("-e ./YuE", lines)  # install_yue puts the unpacked YuE folder there
        self.assertEqual(yue.base.wanted(lines)["transformers"], "4.57.6")

    def test_sheetsage2_environment(self):
        lines = yue.base.lock_lines(yue.LOCK_SS2, yue.TORCH_CPU)
        self.assertEqual(len(lines), 32)
        torch = next(line for line in lines if line.startswith("torch @"))
        self.assertTrue(torch.endswith("/downloads/torch-2.8.0+cpu-cp311-cp311-win_amd64.whl --hash=sha256:"
                                       "7631ef49fbd38d382909525b83696dc12a55d68492ade4ace3883c62b9fc140f"), torch)
        freeze = [line.split(" --hash=")[0].replace("+cpu-cp311", "%2Bcpu-cp311")  # how uv pip freeze may write it
                  for line in lines]
        self.assertEqual(yue.base.wanted(lines), yue.base.wanted(freeze))
        self.assertEqual(yue.base.wanted(lines)["numpy"], "1.24.3")

    def test_unknown_url_stops(self):
        tmp = tempfile.mkdtemp(prefix="ace_tests_lock_")
        self.addCleanup(shutil.rmtree, tmp, True)
        lock = os.path.join(tmp, "lock.txt")
        with open(lock, "w", encoding="utf-8") as f:
            f.write(f"numpy==1.0 --hash=sha256:{'a' * 64}\nevil @ https://example.com/evil-1.0-py3-none-any.whl\n")
        with self.assertRaises(yue.base.InstallError) as e:
            yue.base.lock_lines(lock, yue.TORCH_CPU)
        self.assertIn("does not download", str(e.exception))

    def test_yue_code_installed_apart(self):
        """F (19 Dec): uv's hash check takes no folder. The sync gets every line but -e; the YuE code follows offline,
        without dependencies and without fetching build tools."""
        tmp = tempfile.mkdtemp(prefix="ace_tests_yue_é & ö_")
        self.addCleanup(shutil.rmtree, tmp, True)
        calls = []
        lines = [f"numpy==2.2.6 --hash=sha256:{'a' * 64}", "-e " + yue.base.file_uri(os.path.join(tmp, "YuE"))]
        freeze = mock.Mock(stdout="numpy==2.2.6\n-e file:///C:/x/YuE\n")
        p = mock.patch.object(yue.base, "ENGINE", tmp)  # sync_args() puts build-constraints.txt there
        p.start()
        self.addCleanup(p.stop)
        with mock.patch.object(yue, "YUE", tmp), mock.patch.object(yue.base, "run_uv", calls.append), \
                mock.patch.object(yue.subprocess, "run", return_value=freeze), mock.patch.object(yue, "say"):
            yue.sync("python.exe", lines, "YuE2")
        self.assertEqual(calls[0][:-3], yue.base.sync_args())
        self.assertTrue(os.path.isfile(os.path.join(tmp, "build-constraints.txt")))
        with open(calls[0][-1], encoding="utf-8") as f:
            self.assertEqual(f.read(), lines[0] + "\n")
        for flag in ("--no-deps", "--no-build-isolation", "--offline"):
            self.assertIn(flag, calls[1])
        with open(calls[1][-1], encoding="utf-8") as f:
            self.assertEqual(f.read(), lines[1] + "\n")
        freeze.stdout = "numpy==2.2.6\n"  # the YuE code did not arrive
        with mock.patch.object(yue, "YUE", tmp), mock.patch.object(yue.base, "run_uv", calls.append), \
                mock.patch.object(yue.subprocess, "run", return_value=freeze), mock.patch.object(yue, "say"), \
                mock.patch.object(yue.base, "log"), self.assertRaises(yue.base.InstallError):
            yue.sync("python.exe", lines, "YuE2")

    def test_no_personal_paths(self):
        for path in (yue.LOCK_YUE, yue.LOCK_SS2, yue.MANIFEST):
            with open(path, encoding="utf-8") as f:
                text = f.read()
            self.assertNotIn("F:/", text)
            self.assertNotIn("/users/", text.lower().replace("\\", "/"))  # nobody's own user folder


class Weights(unittest.TestCase):
    def test_every_file_pinned_and_in_its_place(self):
        with mock.patch.object(yue, "YUE", r"C:\E\yue2"):
            items = yue.weight_items()
        self.assertEqual(len(items), 165)
        self.assertAlmostEqual(sum(i["size"] for i in items) / 1e9, 10.56, places=2)
        for i in items:
            self.assertRegex(i["sha256"], r"^[0-9a-f]{64}$")
            self.assertTrue(i["url"].startswith("https://huggingface.co/m-a-p/"))
            self.assertTrue(i["dest"].startswith("C:\\E\\yue2\\"))
        big = {i["repo"]: i for i in items if i["name"] == "model.safetensors"}
        self.assertEqual(big["m-a-p/YuE2-3B"]["dest"], r"C:\E\yue2\hf\models--m-a-p--YuE2-3B\snapshots"
                                                      r"\8f24312f187763b9854adeec87e437e2b03bbff1\model.safetensors")
        self.assertEqual(big["m-a-p/MERT-v2-FullSong"]["dest"],
                         r"C:\E\yue2\hf\hub\models--m-a-p--MERT-v2-FullSong\snapshots"
                         r"\d8ba1c745e733b3908ce6ad16ebeb17ac7600a42\model.safetensors")  # the revision SheetSage2 asks for
        self.assertEqual(big["m-a-p/SheetSage2"]["dest"], r"C:\E\yue2\models\SheetSage2\model.safetensors")
        self.assertIn("/resolve/8f24312f187763b9854adeec87e437e2b03bbff1/model.safetensors", big["m-a-p/YuE2-3B"]["url"])
        nested = [i for i in items if "/" in urllib.parse.unquote(i["url"].split("/resolve/")[1].split("/", 1)[1])]
        self.assertTrue(nested)  # files in subfolders keep them (SheetSage2's assets, tests, ...)

    def test_refs_main(self):
        """The studio loads the models offline by name: HuggingFace looks up "main" in refs\\main."""
        tmp = tempfile.mkdtemp(prefix="ace_tests_yue_")
        self.addCleanup(shutil.rmtree, tmp, True)
        with mock.patch.object(yue, "YUE", tmp):
            yue.write_refs()
        with open(os.path.join(tmp, "hf", "models--m-a-p--YuE2-3B", "refs", "main")) as f:
            self.assertEqual(f.read(), "8f24312f187763b9854adeec87e437e2b03bbff1")
        self.assertTrue(os.path.isfile(os.path.join(tmp, "hf", "hub", "models--m-a-p--MERT-v2-FullSong", "refs", "main")))
        self.assertFalse(os.path.exists(os.path.join(tmp, "models", "SheetSage2", "refs")))  # a plain folder

    def test_every_download_pinned(self):
        """Demand 3: no download without its sha256 (the weights are checked in the test above)."""
        for item in [yue.UV_ZIP, yue.YUE_ZIP] + yue.TORCH_CPU + yue.AMD_FILES:
            self.assertRegex(item["sha256"] or "", r"^[0-9a-f]{64}$", item["name"])
        self.assertRegex(yue.YUE_ZIP["tree"], r"^[0-9a-f]{64}$")

    def test_python_path_without_reading_uv(self):
        """19 Dec review (A): uv's output was decoded wrongly for a user folder with an accented letter."""
        tmp = tempfile.mkdtemp(prefix="ace_tests_yue_é_")
        self.addCleanup(shutil.rmtree, tmp, True)
        with mock.patch.object(yue, "ENGINE", tmp), mock.patch.object(yue.base, "run_uv", lambda args: None):
            with self.assertRaises(yue.base.InstallError):
                yue.python("3.11.15")
            want = os.path.join(tmp, "python", "cpython-3.11.15-windows-x86_64-none", "python.exe")
            os.makedirs(os.path.dirname(want))
            open(want, "w").close()
            self.assertEqual(yue.python("3.11.15"), want)

    def test_steps_and_actions_match(self):
        self.assertEqual(len(yue.STEPS), len(yue.ACTIONS))
        self.assertEqual(yue.ACTIONS[0], yue.check)  # the PC first


class StudioFindsYue2(unittest.TestCase):
    def test_order(self):
        tmp = tempfile.mkdtemp(prefix="ace_tests_yue_")
        self.addCleanup(shutil.rmtree, tmp, True)
        studio, engine = os.path.join(tmp, "studio"), os.path.join(tmp, "engine", "yue2")
        os.makedirs(studio)
        with mock.patch.object(settings, "STUDIO", studio), mock.patch.object(settings, "ENGINE_YUE", engine), \
                mock.patch.object(settings, "ENGINE_YUE_READY", os.path.join(engine, "installed.txt")):
            beside = os.path.join(studio, "yue2")
            self.assertEqual(settings.default_yue_home(), beside)
            os.makedirs(engine)
            open(settings.ENGINE_YUE_READY, "w").close()
            self.assertEqual(settings.default_yue_home(), engine)
            os.makedirs(os.path.join(beside, "venv", "Scripts"))
            open(os.path.join(beside, "venv", "Scripts", "python.exe"), "w").close()
            self.assertEqual(settings.default_yue_home(), engine)  # half (no SheetSage2 environment): not that one
            os.makedirs(os.path.join(beside, "venv-ss2", "Scripts"))
            open(os.path.join(beside, "venv-ss2", "Scripts", "python.exe"), "w").close()
            self.assertEqual(settings.default_yue_home(), beside)  # a whole one next to the studio still comes first


FAKE = textwrap.dedent('''
    import json, os, sys, time
    status = sys.argv[0].replace("fake.py", "status.json")
    mode = open(sys.argv[0].replace("fake.py", "mode.txt")).read()
    def put(**d):
        json.dump(d, open(status, "w"))
    put(state="running", step=3, steps=8, label="Download AMD", done=5, total=10, mb_s=1.0, eta=5, error="")
    if mode == "slow":
        time.sleep(60)
    elif mode == "error":
        put(state="error", step=3, steps=8, label="x", error="No space.")
        sys.exit(1)
    elif mode == "crash":
        sys.exit(3)
    else:
        put(state="done", step=8, steps=8, label="Done")
''')


class Button(unittest.TestCase):
    """app/yue_install.py: what the page's Install / Stop / Restart now ask."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ace_tests_yueinst_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.script = os.path.join(self.dir, "fake.py")
        with open(self.script, "w") as f:
            f.write(FAKE)
        for name, value in (("ENGINE_YUE_READY", os.path.join(self.dir, "installed.txt")),):
            p = mock.patch.object(settings, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(yue_install.cover, "available", lambda: False)
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(yue_install, "LOG", os.path.join(self.dir, "install-yue2.log"))
        p.start()
        self.addCleanup(p.stop)
        self.inst = yue_install.YueInstall(self.script, os.path.join(self.dir, "status.json"))

    def run_mode(self, mode):
        with open(os.path.join(self.dir, "mode.txt"), "w") as f:
            f.write(mode)
        v = self.inst.start()
        self.assertEqual(v["state"], "running")
        if mode != "slow":
            self.inst.proc.wait(timeout=30)
        return self.inst.view()

    def test_idle(self):
        v = self.inst.view()
        self.assertEqual((v["state"], v["installed"], v["available"]), ("idle", False, False))

    def test_done(self):
        v = self.run_mode("done")
        self.assertEqual(v["state"], "done")

    def test_error_says_why(self):
        v = self.run_mode("error")
        self.assertEqual((v["state"], v["error"]), ("error", "No space."))

    def test_crash_without_a_word(self):
        v = self.run_mode("crash")
        self.assertEqual(v["state"], "error")
        self.assertIn("exit code 3", v["error"])

    def test_stop(self):
        self.run_mode("slow")
        deadline = time.time() + 20
        while self.inst._read().get("step") != 3 and time.time() < deadline:
            time.sleep(0.1)
        self.assertEqual(self.inst.view()["state"], "running")
        with self.assertRaises(ValueError):
            self.inst.start()  # one at a time
        v = self.inst.stop()
        self.assertEqual(v["state"], "stopped")
        self.assertFalse(self.inst.running())

    def test_after_a_restart(self):
        """The studio restarted while it ran (Quit ends the installer too): the old 'running' reads as stopped."""
        with open(self.inst.status, "w") as f:
            json.dump({"state": "running", "step": 4}, f)
        self.assertEqual(self.inst.view()["state"], "stopped")

    def test_installed_needs_a_restart(self):
        open(settings.ENGINE_YUE_READY, "w").close()
        self.assertTrue(self.inst.view()["installed"])

    def test_double_click_starts_one(self):
        """19 Dec review (I): two requests at once both got past 'is it running?'."""
        import threading
        with open(os.path.join(self.dir, "mode.txt"), "w") as f:
            f.write("slow")
        results = []

        def go():
            try:
                self.inst.start()
                results.append("started")
            except ValueError:
                results.append("refused")
        threads = [threading.Thread(target=go) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), ["refused", "started"])
        self.inst.stop()

    def test_refuses_when_there(self):
        with mock.patch.object(yue_install.cover, "available", lambda: True):
            with self.assertRaises(ValueError):
                self.inst.start()


if __name__ == "__main__":
    unittest.main()
