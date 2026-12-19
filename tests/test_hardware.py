"""M8a (17 dec): de grafische kaart. Metingen samenvatten, wie het videogeheugen gebruikt, het logboek per taak en de
waarschuwing vóór een taak. Met nep-bronnen: deze toetsen lezen de echte kaart nooit (die meting staat in de commit).

  venv_rocm python -m unittest tests.test_hardware   (vanuit de studiomap)
"""
import json
import os
import shutil
import tempfile
import threading
import time
import unittest
from dataclasses import dataclass
from unittest import mock

import numpy as np
import soundfile as sf

from app import bench, hardware
from app.backends.base import Backend
from app.jobs import JobRunner
from app.library import Library

GB = hardware.GB
LUID, IGPU = "0x00000000_0x00018274", "0x00000000_0x0001aaaa"
STUDIO, KIND, COMFY, DWM, EDGE1, EDGE2 = 100, 101, 200, 300, 400, 401
PROCS = {STUDIO: (1, "python.exe"), KIND: (STUDIO, "python.exe"), COMFY: (1, "python.exe"), DWM: (1, "dwm.exe"),
         EDGE1: (1, "msedge.exe"), EDGE2: (EDGE1, "msedge.exe")}


class NepAdl:
    def __init__(self, waarden=None):
        self.waarden = dict(waarden or {"load": 97, "temp_edge": 48, "temp_hotspot": 66, "temp_mem": 72, "power": 240,
                                        "fan_rpm": 900, "clock": 2560})
        self.supported = set(self.waarden)

    def read(self):
        return dict(self.waarden)

    def driver(self):
        return "Adrenalin 26.7.1 (25.10.45.01)"


class NepPdh:
    def __init__(self, proc=None, card=None, engine=None):
        self.proc = proc if proc is not None else {
            (STUDIO, LUID): 9 * GB, (KIND, LUID): 2 * GB, (COMFY, LUID): 4 * GB, (DWM, LUID): 1.6 * GB,
            (EDGE1, LUID): 0.3 * GB, (EDGE2, LUID): 0.2 * GB, (DWM, IGPU): 0.5 * GB}
        # gedeeld geheugen telt per programma mee: de kaart zelf heeft minder in gebruik dan de som
        self.card = card if card is not None else {LUID: 16.0 * GB, IGPU: 0.5 * GB}
        self.engine = engine if engine is not None else {LUID: 88.0}

    def collect(self):
        return {"proc": dict(self.proc), "card": dict(self.card), "engine": dict(self.engine)}


class NepTorch:
    class version:
        hip = "7.2.26024-f6f897bd3d"
        cuda = None

    __version__ = "2.9.1+rocm"

    class cuda:
        @staticmethod
        def get_device_properties(_i):
            return type("P", (), {"name": "AMD Radeon RX 9070", "gcnArchName": "gfx1201", "total_memory": 16 * GB,
                                  "pci_bus_id": 3})()


def monitor(adl=True, pdh=True, klok=None):
    src = {"torch": NepTorch, "adl": NepAdl() if adl else None, "pdh": NepPdh() if pdh else None, "problems": []}
    return hardware.Monitor(sources=src, pid=STUDIO, clock=klok or time.time, background=False)


class SamenvattingTest(unittest.TestCase):
    def test_energie_en_pieken(self):
        rijen = [{"t": 0.0, "power": 100, "load": 50, "vram_studio": 8.0, "temp_hotspot": 60},
                 {"t": 1.0, "power": 200, "load": 100, "vram_studio": 11.5, "temp_hotspot": 70},
                 {"t": 2.0, "power": 100, "load": 90, "vram_studio": 9.0, "temp_hotspot": 65}]
        s = hardware.summarize(rijen)
        self.assertEqual(s["seconds"], 2.0)
        self.assertEqual(s["vram_studio_gb"], 11.5)
        self.assertEqual(s["temp_hotspot"], 70)
        self.assertEqual(s["load_avg"], 80)
        self.assertEqual(s["power_avg"], 150)       # trapezium: 150 J + 150 J over 2 s
        self.assertEqual(s["energy_wh"], 0.08)      # 300 J / 3600
        self.assertEqual(s["power_max"], 200)

    def test_andere_programmas_op_hetzelfde_moment(self):
        rijen = [{"t": 0.0, "vram_used": 3.0, "vram_studio": 1.5},
                 {"t": 1.0, "vram_used": 15.4, "vram_studio": 14.0},   # piek kaart: anderen 1,4
                 {"t": 2.0, "vram_used": 9.0, "vram_studio": 6.9}]     # anderen 2,1 (bv. browser opende iets)
        s = hardware.summarize(rijen)
        self.assertEqual((s["vram_card_gb"], s["vram_studio_gb"], s["vram_others_gb"]), (15.4, 14.0, 2.1))

    def test_zonder_bronnen_niets_verzonnen(self):
        self.assertEqual(hardware.summarize([]), {})
        s = hardware.summarize([{"t": 0.0, "cpu": 5}, {"t": 1.0, "cpu": 7}])
        for k in ("energy_wh", "power_avg", "vram_studio_gb", "temp_hotspot", "load_avg"):
            self.assertNotIn(k, s)


class ProgrammaTest(unittest.TestCase):
    def test_familie_met_kleinkinderen(self):
        procs = {**PROCS, 500: (KIND, "python.exe")}
        self.assertEqual(hardware.family(STUDIO, procs), {STUDIO, KIND, 500})

    def test_namen(self):
        cmd = {COMFY: r'"C:\ComfyUI\python_embeded\python.exe" -s ComfyUI\main.py --port 8188',
               1: "python -m app.server", 2: r"python C:\x\maak_stem.py --snel", 3: ""}
        self.assertEqual(hardware.label(COMFY, "python.exe", cmd.get), "ComfyUI")
        self.assertEqual(hardware.label(1, "pythonw.exe", cmd.get), "Python: app.server")
        self.assertEqual(hardware.label(2, "python3.12.exe", cmd.get), "Python: maak_stem.py")
        self.assertEqual(hardware.label(3, "python.exe", cmd.get), "Python")
        self.assertEqual(hardware.label(DWM, "dwm.exe"), "Windows desktop")
        self.assertEqual(hardware.label(9, "Game.EXE"), "Game")
        self.assertEqual(hardware.label(9, ""), "Program 9")  # geen naam: dan het nummer


class MonitorTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(hardware, "processes", return_value=dict(PROCS))
        p.start()
        self.addCleanup(p.stop)
        q = mock.patch.object(hardware, "command_line", return_value="python main.py ComfyUI")
        q.start()
        self.addCleanup(q.stop)

    def test_lezing_met_adl(self):
        s = monitor().read()
        self.assertEqual(s["load"], 97)          # ADL wint van de Windows-tellers
        self.assertEqual(s["temp_hotspot"], 66)
        self.assertEqual(s["power"], 240)
        self.assertEqual(s["vram_used"], 16.0)   # de kaart zelf, niet de iGPU
        self.assertEqual(s["vram_studio"], 11.0)  # studio 9 + kindproces (YuE2) 2

    def test_lezing_zonder_adl(self):
        s = monitor(adl=False).read()
        self.assertEqual(s["load"], 88)          # terugval: Taakbeheers motor-belasting
        for k in ("temp_hotspot", "temp_edge", "power", "fan_rpm"):
            self.assertNotIn(k, s)               # geen bron = weg, niet 0

    def test_lezing_zonder_bronnen(self):
        m = hardware.Monitor(sources={}, pid=STUDIO, background=False)
        s = m.read()
        for k in ("load", "vram_used", "vram_studio", "power"):
            self.assertNotIn(k, s)
        self.assertEqual(m.vram()["used_gb"], None)

    def test_wie_gebruikt_het_videogeheugen(self):
        v = monitor().vram()
        self.assertEqual(v["studio_gb"], 11.0)
        self.assertEqual(v["used_gb"], 16.0)
        self.assertEqual(v["others_gb"], 5.0)    # kaart 16 − studio 11, NIET de som per programma (6,1)
        namen = {o["name"]: o for o in v["others"]}
        self.assertEqual(namen["ComfyUI"]["gb"], 4.0)
        self.assertEqual(namen["Edge"]["count"], 2)
        self.assertEqual(namen["Edge"]["gb"], 0.5)
        self.assertEqual(v["others"][0]["name"], "ComfyUI")  # grootste eerst
        self.assertEqual(namen["Windows desktop"]["gb"], 1.6)  # zijn 0,5 GB op de iGPU telt niet mee

    def test_kaart_herkend_aan_eigen_proces(self):
        m = monitor()
        m.src["pdh"].proc[(STUDIO, IGPU)] = 0.01 * GB  # ook een beetje op de iGPU
        m.read()
        self.assertEqual(m.luid, LUID)

    def test_taak_meten(self):
        t = [1000.0]
        m = monitor(klok=lambda: t[0])
        m.tick()                       # van vóór de taak: telt niet mee
        m.job_start("j1")
        for watt in (100, 250, 250):
            t[0] += 1
            m.src["adl"].waarden["power"] = watt
            m.tick()
        t[0] += 1
        m.src["adl"].waarden["power"] = 100
        h = m.job_end()
        self.assertIsNone(m.job)
        self.assertEqual(h["seconds"], 4.0)
        self.assertEqual(h["power_max"], 250)
        self.assertGreater(h["energy_wh"], 0)
        self.assertEqual(h["vram_studio_gb"], 11.0)
        self.assertEqual(m.job_end(), {})  # tweede keer: niets meer

    def test_systeemtekst_zonder_paden(self):
        m = monitor()
        txt = hardware.system_text(m.info(), m.sources(), {"ACE-Step 1.5": "6d467e4 2026-06-26", "YuE2": "installed"})
        self.assertIn("AMD Radeon RX 9070", txt)
        self.assertIn("gfx1201", txt)
        self.assertIn("ROCm (HIP 7.2.26024)", txt)
        self.assertIn("Adrenalin 26.7.1", txt)
        self.assertNotIn("\\", txt)
        self.assertNotIn(os.environ.get("USERNAME") or "\0", txt)  # the Windows user name never goes in the text
        self.assertNotIn("—", txt)


class LogboekTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="ace_bench_")
        self.addCleanup(shutil.rmtree, self.root, True)

    def rij(self, gb, model="xl", mode="create"):
        bench.record(self.root, {"model": model, "mode": mode, "hw": {"vram_studio_gb": gb}})

    def test_hoogste_bij_weinig_taken(self):
        for gb in (9.0, 12.4, 10.0):
            self.rij(gb)
        self.rij(14.9, mode="remix")       # andere modus telt niet mee
        self.rij(3.0, model="standard")    # ander model ook niet
        n = bench.vram_need(self.root, "xl", "create")
        self.assertEqual((n["gb"], n["jobs"], n["how"]), (12.4, 3, "max"))
        self.assertEqual(bench.vram_need(self.root, "xl", "remix")["gb"], 14.9)
        self.assertEqual(bench.vram_need(self.root, "yue2", "cover"), {})

    def test_p90_vanaf_tien_taken(self):
        for gb in (8, 8, 8, 9, 9, 9, 10, 10, 11, 15):  # één uitschieter
            self.rij(float(gb))
        n = bench.vram_need(self.root, "xl", "create")
        self.assertEqual(n["how"], "p90")
        self.assertEqual(n["gb"], 11.0)
        self.assertEqual(n["max"], 15.0)

    def test_halve_regel_en_staart(self):
        self.rij(9.0)
        with open(bench.path(self.root), "a", encoding="utf-8") as f:
            f.write('{"model": "xl", "hw": {"vram')  # crash midden in een regel
        self.assertEqual(len(bench.rows(self.root)), 1)
        self.assertEqual(bench.last(self.root)["hw"]["vram_studio_gb"], 9.0)
        for i in range(400):  # meer dan de 64 KB die last() leest
            bench.record(self.root, {"model": "xl", "mode": "create", "pad": "x" * 200})
        self.assertEqual(bench.last(self.root), {})  # in de staart staat geen meting meer: niets verzonnen
        self.rij(10.5)
        self.assertEqual(bench.last(self.root)["hw"]["vram_studio_gb"], 10.5)


# ------------------------------------------------------------------------------------------------ de runner
@dataclass
class NepVerzoek:
    faal: bool = False


class NepModel(Backend):
    key = "nep"
    request_types = (NepVerzoek,)

    def cards(self):
        return []

    def owns(self, req):
        return isinstance(req, NepVerzoek)

    def kind(self, req):
        return "create"

    def uses_gpu(self, req):
        return False

    def plan(self, req, rates):
        return {"load": 1.0, "render": 1.0}

    def run(self, job, req, tmp):
        if req.faal:
            raise RuntimeError("kapot")
        job.enter("Loading model")
        job.enter("Generating")
        path = os.path.join(tmp, "v.flac")
        x = np.zeros((48000, 2), dtype="float32")
        sf.write(path, x, 48000, format="FLAC")
        return [(path, {"seed": 1, "gen_seconds": 0.1})]

    def learn(self, job, req, produced_seconds, timing):
        pass


class NepMonitor:
    def __init__(self):
        self.job, self.starts, self.ends = None, 0, 0

    def job_start(self, job_id):
        self.job, self.starts = job_id, self.starts + 1

    def job_end(self):
        self.job, self.ends = None, self.ends + 1
        return {"vram_studio_gb": 9.4, "temp_hotspot": 71, "energy_wh": 1.2, "seconds": 1.0}

    def latest(self):
        return {"load": 99, "temp_hotspot": 70}

    def info(self):
        return {"gpu": "AMD Radeon RX 9070", "arch": "gfx1201", "driver": "x", "cpu": "privé, niet in het log"}


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="ace_m8_lib_")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.mon = NepMonitor()
        self.r = JobRunner(engine=None, library=Library(self.root), backends=[NepModel()], monitor=self.mon)
        self.r.startup_done = True

    def wacht(self, job):
        for _ in range(500):
            if job.state in ("done", "error", "stopped"):
                return
            time.sleep(0.02)
        self.fail("taak liep niet af")

    def test_meting_bij_nummer_en_in_logboek(self):
        job = self.r.submit(NepVerzoek(), {"mode": "create", "profile": "xl", "decoder": "official", "style": "goa"})
        self.wacht(job)
        self.assertEqual(job.state, "done")
        meta = self.r.library.get(job.entries[0])
        self.assertEqual(meta["hw"]["vram_studio_gb"], 9.4)
        rows = bench.rows(self.root)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["model"], r["mode"], r["versions"], r["audio_s"]), ("xl", "create", 1, 1.0))
        self.assertTrue(r["cold"])                     # er werd een model geladen
        self.assertIn("load", r["steps"])
        self.assertEqual(r["system"]["arch"], "gfx1201")
        self.assertNotIn("cpu", r["system"])           # alleen de kaart, de rest is niet nodig
        self.assertEqual(bench.vram_need(self.root, "xl", "create")["gb"], 9.4)

    def test_mislukte_taak_niet_in_logboek(self):
        job = self.r.submit(NepVerzoek(faal=True), {"mode": "create", "profile": "xl"})
        self.wacht(job)
        self.assertEqual(job.state, "error")
        self.assertEqual(bench.rows(self.root), [])
        self.assertIsNone(self.mon.job)                # de meting is afgesloten
        self.assertEqual(self.mon.starts, self.mon.ends)

    def test_live_onder_de_balk(self):
        gate = threading.Event()
        model = self.r.backends[0]
        orig = model.run
        model.run = lambda job, req, tmp: (gate.wait(5), orig(job, req, tmp))[1]
        job = self.r.submit(NepVerzoek(), {"mode": "create", "profile": "xl"})
        for _ in range(200):
            if job.state == "running":
                break
            time.sleep(0.01)
        view = self.r.queue_view()
        gate.set()
        self.wacht(job)
        self.assertEqual(view[0]["live"]["temp_hotspot"], 70)


# ------------------------------------------------------------------------------------------------ de server
class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import TestClient
        from app import server
        cls.server = server
        cls.c = TestClient(server.app)

    def setUp(self):
        try:
            os.remove(bench.path(self.server.LIBRARY_DIR))
        except OSError:
            pass

    def vram(self, others_gb, total=15.9):
        return {"total_gb": total, "studio_gb": 1.0, "used_gb": others_gb + 1.0, "others_gb": others_gb,
                "others": [{"name": "Windows desktop", "gb": 1.6, "count": 1},
                           {"name": "ComfyUI", "gb": others_gb - 1.6, "count": 1}]}

    def test_hardware_zonder_bronnen(self):
        d = self.c.get("/api/hardware?full=1").json()
        self.assertEqual(d["sources"]["adl"], False)
        self.assertIn("history", d)
        self.assertIn("Biniru Music Lab 1.", d["text"])
        self.assertEqual(d["last_job"], {})

    def test_past_niet_met_comfyui(self):
        for gb in (11.8, 12.4):
            bench.record(self.server.LIBRARY_DIR, {"model": "xl", "mode": "create", "hw": {"vram_studio_gb": gb}})
        with mock.patch.object(self.server.monitor, "vram", return_value=self.vram(7.1)):
            f = self.c.get("/api/hardware/fit?model=xl&mode=create").json()
        self.assertEqual(f["free_gb"], 8.8)
        self.assertFalse(f["fits"])
        self.assertEqual(f["need"]["gb"], 12.4)
        self.assertEqual(f["others"][1]["name"], "ComfyUI")

    def test_past_binnen_de_marge(self):
        bench.record(self.server.LIBRARY_DIR, {"model": "xl", "mode": "create", "hw": {"vram_studio_gb": 14.6}})
        with mock.patch.object(self.server.monitor, "vram", return_value=self.vram(1.7)):  # 14,2 vrij
            f = self.c.get("/api/hardware/fit?model=xl&mode=create").json()
        self.assertTrue(f["fits"])  # het bureaublad nam 0,4 GB meer dan vorige keer: geen vals alarm

    def test_nooit_gemeten(self):
        with mock.patch.object(self.server.monitor, "vram", return_value=self.vram(1.7)):
            f = self.c.get("/api/hardware/fit?model=xl&mode=create").json()
        self.assertIsNone(f["fits"])   # niet gemeten = geen waarschuwing op een gok
        with mock.patch.object(self.server.monitor, "vram", return_value=self.vram(1.0, total=8.0)):
            f = self.c.get("/api/hardware/fit?model=xl&mode=create").json()
        self.assertFalse(f["fits"])    # maar een kaart van 8 GB is te klein voor XL (catalogus: about 15 GB)
        self.assertEqual(f["need"]["how"], "estimate")


if __name__ == "__main__":
    unittest.main()
