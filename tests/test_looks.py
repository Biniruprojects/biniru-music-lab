"""LRC-module L5: het formaat van een look en de controle die elke look doorloopt voor de pagina hem mag gebruiken.

  venv_rocm python -m unittest tests.test_looks   (vanuit de studiomap)

Het tekenen zelf (de shaders compileren, "context lost") toetst tests/e2e_looks.py in Edge.
"""
import json
import os
import shutil
import tempfile
import unittest

from app import looks

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures", "looks")
OWN = os.path.join(os.path.dirname(HERE), "web", "looks")
BG = "vec3 background(vec2 uv) { return u_pal[0] + uv.y * u_bass; }\n"
GOOD = {"format": 1, "name": "Good", "author": "Me", "license": "MIT", "version": "1.0", "note": "A good look.",
        "palettes": {"verse": ["#000000", "#111111", "#ffffff", "#ff0000"]},
        "layers": [{"type": "background", "shader": "bg.glsl"}, {"type": "typography"}]}


class LookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_looks_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make(self, data=None, files=None, key="good"):
        folder = os.path.join(self.tmp, key)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "look.json"), "w", encoding="utf-8") as f:
            json.dump(GOOD if data is None else data, f)
        for name, src in (files if files is not None else {"bg.glsl": BG}).items():
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write(src)
        return folder

    def fails(self, data=None, files=None, says="", key="good"):
        with self.assertRaises(looks.LookError) as cm:
            looks.check(self.make(data, files, key=key))
        self.assertIn(says, str(cm.exception))
        return str(cm.exception)

    def test_een_goede_look_compleet(self):
        lk = looks.check(self.make())
        self.assertEqual((lk["key"], lk["license"], lk["name"]), ("good", "MIT", "Good"))
        self.assertEqual(lk["palettes"]["chorus"], lk["palettes"]["verse"])  # zonder refrein: het palet van het couplet
        self.assertIn("vec3 background", lk["layers"][0]["glsl"])  # de shader zit erin, de pagina leest geen bestanden
        t = lk["layers"][1]
        self.assertEqual((t["style"], t["font"], t["position"], t["enter"]), ("lines", "montserrat", "center", "rise"))
        self.assertEqual((t["active"]["color"], t["active"]["scale"], t["upcoming"]["alpha"]), (3, 1.09, 0.4))

    def test_de_eigen_looks_en_de_testlooks(self):
        r = looks.load_all([OWN, FIXTURES])
        keys = [lk["key"] for lk in r["looks"]]
        self.assertEqual(keys[0], "plain")  # Plain altijd eerst
        self.assertIn("test-pulse", keys)
        self.assertIn("test-broken", keys)  # de server ziet geen fout: dat de GLSL niet compileert, ziet de pagina
        skipped = {s["folder"]: s["why"] for s in r["skipped"]}
        self.assertIn("license", skipped["test-nc"])
        pulse = next(lk for lk in r["looks"] if lk["key"] == "test-pulse")
        self.assertEqual([lay["type"] for lay in pulse["layers"]], ["background", "typography", "camera", "post", "post"])
        self.assertEqual(pulse["license"], "CC0-1.0")  # "CC0" wordt de volle naam
        self.assertEqual(pulse["palette_by_style"][0]["match"], ["indie"])

    def test_l6_particle_words_en_kinetic_type(self):
        r = looks.load_all([OWN])
        self.assertEqual([lk["key"] for lk in r["looks"]],
                         ["plain", "kinetic-type", "liquid-dream", "neon-grid", "particle-words", "tunnel-flight"])
        self.assertEqual(r["skipped"], [])
        kt = next(lk for lk in r["looks"] if lk["key"] == "kinetic-type")
        t = kt["layers"][1]
        self.assertEqual((kt["palette_change"], t["style"], t["font"], t["enter"]), ("cut", "justified-stack", "anton", "cut"))
        self.assertGreater(t["stretch"], 0)
        self.assertGreater(t["active"]["hold"], 1)
        self.assertGreater(kt["layers"][2]["tilt3d"], 0)
        pw = next(lk for lk in r["looks"] if lk["key"] == "particle-words")
        self.assertEqual([lay["type"] for lay in pw["layers"]], ["background", "particles", "typography", "camera"])
        self.assertEqual((pw["layers"][1]["count"], pw["layers"][1]["ring"], pw["layers"][2]["style"]),
                         (60000, True, "particle-form"))
        plain = r["looks"][0]  # wat L6 en L7 toevoegen, verandert Plain niet
        self.assertEqual((plain["palette_change"], plain["layers"][1]["active"]["hold"], plain["layers"][1]["stretch"],
                          plain["layers"][1]["fill"]), ("glide", 1.0, 0.0, "flat"))

    def test_l7_neon_grid_tunnel_flight_liquid_dream(self):
        r = {lk["key"]: lk for lk in looks.load_all([OWN])["looks"]}
        ng, tf, ld = r["neon-grid"]["layers"], r["tunnel-flight"]["layers"], r["liquid-dream"]["layers"]
        self.assertEqual((ng[1]["style"], ng[1]["fill"]), ("lines", "chrome"))
        self.assertEqual(tf[1]["style"], "flyby")
        self.assertEqual((ld[1]["style"], ld[1]["font"], ld[1]["warp"]), ("liquid-break", "nunito", 0.8))
        for lays in (ng, tf, ld):  # elk met een eigen achtergrond en een nabewerking
            self.assertEqual((lays[0]["type"], lays[-1]["type"]), ("background", "post"))
        self.assertIn("u_travel", r["tunnel-flight"]["layers"][0]["glsl"])  # de snelheid volgt de muziek
        bg = GOOD["layers"][0]
        self.fails(dict(GOOD, layers=[bg, {"type": "typography", "fill": "gold"}]), says='"fill"')
        self.fails(dict(GOOD, layers=[bg, {"type": "typography", "warp": 2}]), says="between")
        lk = looks.check(self.make(dict(GOOD, layers=[bg, {"type": "typography", "style": "flyby", "fill": "chrome"}])))
        self.assertEqual((lk["layers"][1]["style"], lk["layers"][1]["fill"], lk["layers"][1]["warp"]), ("flyby", "chrome", 0.7))

    def test_prompt_volgt_het_formaat(self):
        # 22 dec: de prompt voor een AI-assistent (web/look-prompt.md) moet alles noemen wat de keuring toelaat, anders
        # maakt het model looks die geweigerd worden of laat het mogelijkheden liggen
        import re as _re
        root = os.path.dirname(HERE)
        prompt = open(os.path.join(root, "web", "look-prompt.md"), encoding="utf-8").read()
        for group in (looks.STYLES, looks.FONTS, looks.POSITIONS, looks.ENTERS, looks.PALETTE_CHANGES, looks.FILLS,
                      looks.BITRATES, ("background", "particles", "typography", "camera", "post")):
            for v in group:
                self.assertIn(f'"{v}"', prompt, v)
        for key in ("count", "trail", "size", "dust", "flow", "burst", "ring", "punch", "breath", "sway", "tilt", "tilt3d",
                    "chorus_scale", "stretch", "warp", "hold", "shadow", "upper", "palette_by_style", "license"):
            self.assertIn(f'"{key}"', prompt, key)
        for own in os.listdir(OWN):  # de namen van de looks van de studio zijn bezet
            if os.path.isdir(os.path.join(OWN, own)):
                self.assertIn(own, prompt, own)
        js = open(os.path.join(root, "web", "lyric-video.js"), encoding="utf-8").read()
        head = js[js.index("const LOOK_HEAD"):js.index("#line 1")]
        names = set(_re.findall(r"\bu_[a-z]+\b", head)) | {"lv_hash", "scene"}
        names.discard("u_dither")  # alleen voor de studio zelf
        names.discard("u_scene")  # bereikbaar via scene(uv)
        for n in names:
            self.assertIn(n, prompt, n)

    def test_bitrate_per_look(self):
        # 22 dec, gemeten: 8 Mb/s volstaat, alleen Particle Words en Liquid Dream vragen 12
        r = {lk["key"]: lk["bitrate"] for lk in looks.load_all([OWN])["looks"]}
        self.assertEqual(r, {"plain": "normal", "kinetic-type": "normal", "liquid-dream": "high", "neon-grid": "normal",
                             "particle-words": "high", "tunnel-flight": "normal"})
        self.assertEqual(looks.check(self.make())["bitrate"], "normal")  # zonder: normaal
        self.fails(dict(GOOD, bitrate="ultra"), says='"bitrate"')
        self.fails(dict(GOOD, bitrate=60), says='"bitrate"')  # geen getal: een look kiest niet zelf hoeveel bits

    def test_l6_deeltjes_en_stijlen(self):
        bg = GOOD["layers"][0]
        parts = {"type": "particles", "count": 20000, "trail": 0.3}
        lk = looks.check(self.make(dict(GOOD, layers=[bg, parts, {"type": "typography", "style": "particle-form"}])))
        self.assertEqual(lk["layers"][1], {"type": "particles", "count": 20000, "trail": 0.3, "size": 1.0, "dust": 0.5,
                                           "flow": 1.0, "burst": 1.0, "ring": True})
        # deeltjes als stof achter gewone regels mag ook
        self.assertEqual(looks.check(self.make(dict(GOOD, layers=[bg, parts, {"type": "typography"}])))["layers"][2]["style"],
                         "lines")
        self.fails(dict(GOOD, layers=[bg, {"type": "typography", "style": "particle-form"}]), says="add a particles layer")
        self.fails(dict(GOOD, layers=[bg, {"type": "typography"}, parts]), says="between the background and the typography")
        self.fails(dict(GOOD, layers=[bg, parts, parts, {"type": "typography"}]), says="at most one particles layer")
        self.fails(dict(GOOD, layers=[bg, dict(parts, count=500000), {"type": "typography"}]), says="between")
        self.fails(dict(GOOD, palette_change="fade"), says="palette_change")
        self.fails(dict(GOOD, layers=[bg, {"type": "typography", "stretch": 3}]), says="between")
        self.fails(dict(GOOD, layers=[bg, {"type": "typography", "active": {"hold": 4}}]), says="between")
        ok = looks.check(self.make(dict(GOOD, layers=[bg, {"type": "typography", "style": "justified-stack", "enter": "cut"},
                                                      {"type": "camera", "tilt3d": 0.5}])))
        self.assertEqual((ok["layers"][1]["style"], ok["layers"][2]["tilt3d"]), ("justified-stack", 0.5))

    def test_licentie_verplicht_en_vrij(self):
        for lic in (None, "", "CC-BY-NC-4.0", "proprietary", "GPL-3.0"):
            self.fails(dict(GOOD, license=lic), says="license")
        for lic, want in (("cc-by", "CC-BY-4.0"), ("CC0-1.0", "CC0-1.0"), ("mit", "MIT")):
            self.assertEqual(looks.check(self.make(dict(GOOD, license=lic)))["license"], want)

    def test_alleen_eigen_laagtypes(self):
        self.fails(dict(GOOD, layers=[{"type": "background", "shader": "bg.glsl"}, {"type": "typography"},
                                      {"type": "script", "src": "alert(1)"}]), says='type "script"')
        self.fails(dict(GOOD, layers=[{"type": "typography"}, {"type": "background", "shader": "bg.glsl"}]),
                   says="first layer")
        self.fails(dict(GOOD, layers=[{"type": "background", "shader": "bg.glsl"}]), says="one typography")
        post = {"type": "post", "shader": "p.glsl"}
        files = {"bg.glsl": BG, "p.glsl": "vec3 post(vec2 uv, vec3 col) { return col; }"}
        self.fails(dict(GOOD, layers=GOOD["layers"] + [post, post, post]), files, says="at most")
        self.fails(dict(GOOD, layers=[GOOD["layers"][0], post, GOOD["layers"][1]]), files, says="Post layers come last")
        self.fails(dict(GOOD, layers=[GOOD["layers"][0], {"type": "typography", "style": "matrix"}]), says="style")
        self.fails(dict(GOOD, layers=[GOOD["layers"][0], {"type": "typography", "font": "Comic Sans"}]), says="Font")
        self.fails(dict(GOOD, layers=[GOOD["layers"][0], {"type": "typography", "size": 9}]), says="between")

    def test_glsl_alleen_de_functie(self):
        for src, says in (("#version 300 es\n" + BG, "#version"), ("#extension GL_X : enable\n" + BG, "#extension"),
                          ("uniform float x;\n" + BG, "uniform"), (BG + "void main() {}", "main"),
                          ("vec3 achtergrond(vec2 uv) { return vec3(0); }", "must define"),
                          ("x" * (looks.MAX_GLSL + 1), "larger")):
            self.fails(files={"bg.glsl": src}, says=says)
        self.fails(dict(GOOD, layers=[{"type": "background", "shader": "../bg.glsl"}, {"type": "typography"}]),
                   says="file name")
        self.fails(dict(GOOD, layers=[{"type": "background", "shader": "nergens.glsl"}, {"type": "typography"}]),
                   says="not in the look's folder")
        self.assertIn("#define", looks.check(self.make(files={"bg.glsl": "#define K 2.0\n" + BG}))["layers"][0]["glsl"])

    def test_paletten_en_stijlregels(self):
        self.fails(dict(GOOD, palettes={"verse": ["#000", "#111111", "#ffffff", "#ff0000"]}), says="4 colours")
        self.fails(dict(GOOD, palettes={"verse": ["#000000", "#111111", "#ffffff"]}), says="4 colours")
        self.fails(dict(GOOD, palette_by_style=[{"match": "synthwave", "verse": GOOD["palettes"]["verse"]}]),
                   says="match")
        lk = looks.check(self.make(dict(GOOD, palette_by_style=[{"match": ["SynthWave"], "verse": GOOD["palettes"]["verse"]}])))
        self.assertEqual(lk["palette_by_style"][0]["match"], ["synthwave"])  # klein, zoals de pagina vergelijkt

    def test_kapotte_bestanden(self):
        folder = os.path.join(self.tmp, "kapot")
        os.makedirs(folder)
        with open(os.path.join(folder, "look.json"), "w", encoding="utf-8") as f:
            f.write("{ niet json")
        with self.assertRaises(looks.LookError):
            looks.check(folder)
        self.fails(dict(GOOD, format=2), says="format")
        self.fails(key="Hoofdletters", says="folder name")
        empty = os.path.join(self.tmp, "leeg")
        os.makedirs(empty)
        self.assertIn("look.json is missing", str(self._why(empty)))

    def _why(self, folder):
        try:
            looks.check(folder)
        except looks.LookError as e:
            return e
        return None

    def test_kleur_is_een_plaats_geen_waar(self):
        # SEC L1: true == 1 in Python, maar pal[true] laat de pagina crashen
        bg = GOOD["layers"][0]
        for c in (True, False, "1", 4, None):
            self.fails(dict(GOOD, layers=[bg, {"type": "typography", "active": {"color": c}}]), says="palette place")
        lk = looks.check(self.make(dict(GOOD, layers=[bg, {"type": "typography", "sung": {"color": 0}}])))
        self.assertEqual(lk["layers"][1]["sung"]["color"], 0)

    def test_onzichtbare_tekens_weg(self):
        # SEC L6: zero-width en richtingtekens kunnen letters verbergen; gewone spaties blijven
        lk = looks.check(self.make(dict(GOOD, name="Pl​ain‮ Glow", author="Me⁦\u0007 too\n")))
        self.assertEqual((lk["name"], lk["author"]), ("Plain Glow", "Me too"))
        self.fails(dict(GOOD, name="​‍‮"), says='"name" is missing')

    def test_windows_apparaatnamen(self):
        # SEC L5: con, nul, com1… zijn voor Windows apparaten, met of zonder extensie
        folder = self.make()  # geen map met zo'n naam maken: die is op Windows soms niet meer weg te krijgen
        for key in ("con", "prn", "aux", "nul", "com0", "com9", "lpt1"):
            self.assertIsNone(looks.KEY_RE.match(key), key)
            with self.assertRaises(looks.LookError) as cm:
                looks.check(folder, key)
            self.assertIn("Windows", str(cm.exception), key)
        for ok in ("com10", "console", "conn", "nully", "lpt"):
            self.assertTrue(looks.KEY_RE.match(ok), ok)
        bg = {"type": "background", "shader": "nul.glsl"}
        self.fails(dict(GOOD, layers=[bg, {"type": "typography"}]), files={"bg.glsl": BG}, says="Windows")
        self.assertTrue(looks.FILE_RE.match("com12.glsl"))

    def test_geen_regeleinde_achter_een_naam(self):
        # SEC L3: "$" liet "naam\n" door; dan faalden de bestandsoproepen met een 500
        for rx, good in ((looks.KEY_RE, "plain"), (looks.FILE_RE, "bg.glsl"), (looks.COLOR_RE, "#aabbcc")):
            self.assertTrue(rx.match(good))
            self.assertIsNone(rx.match(good + "\n"))
        self.fails(dict(GOOD, layers=[{"type": "background", "shader": "bg.glsl\n"}, {"type": "typography"}]),
                   says="file name")
        self.fails(dict(GOOD, palettes={"verse": ["#000000\n", "#111111", "#ffffff", "#ff0000"]}), says="4 colours")

    def test_kapotte_map_breekt_de_lijst_niet(self):
        # SEC L2 + CODE 3.3: één kapotte map in _looks gaf een 500 voor de hele lijst
        self.make(key="good")
        folder = os.path.join(self.tmp, "map-als-json")
        os.makedirs(os.path.join(folder, "look.json"))  # een map met de naam look.json: open() faalt
        with open(os.path.join(self.make(key="te-diep"), "look.json"), "w", encoding="utf-8") as f:
            f.write("[" * 60000)
        self.make(key="vreemd")
        echte = looks.check

        def check(folder, key=None):
            if folder.endswith("vreemd"):
                raise RuntimeError("iets onverwachts")
            return echte(folder, key)
        from unittest import mock
        with mock.patch.object(looks, "check", check):
            r = looks.load_all([self.tmp])
        self.assertEqual([lk["key"] for lk in r["looks"]], ["good"])
        why = {s["folder"]: s["why"] for s in r["skipped"]}
        self.assertIn("cannot be read", why["map-als-json"])
        self.assertIn("nested too deeply", why["te-diep"])
        self.assertIn("iets onverwachts", why["vreemd"])
        shader_map = self.make(key="shader-map")
        os.remove(os.path.join(shader_map, "bg.glsl"))
        os.makedirs(os.path.join(shader_map, "bg.glsl"))
        self.assertIn("cannot be read", str(self._why(shader_map)))

    def test_eigen_look_niet_te_vervangen(self):
        other = tempfile.mkdtemp(prefix="ace_looks_b_")
        try:
            os.makedirs(os.path.join(other, "plain"))
            shutil.copy(os.path.join(OWN, "plain", "look.json"), os.path.join(other, "plain", "look.json"))
            shutil.copy(os.path.join(OWN, "plain", "background.glsl"), os.path.join(other, "plain", "background.glsl"))
            r = looks.load_all([OWN, other])
            self.assertEqual([lk["key"] for lk in r["looks"]].count("plain"), 1)
            self.assertIn("already", r["skipped"][0]["why"])
        finally:
            shutil.rmtree(other, ignore_errors=True)


class RouteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_looks_l8_")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_route(self):
        from tests import TestClient
        from app import server
        r = TestClient(server.app).get("/api/lyricvideo/looks")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["looks"][0]["key"], "plain")

    # ------------------------------------------------------------------ L8: een look delen als zip
    def zipped(self, files, name="look.zip", packing=None):
        import zipfile
        path = os.path.join(self.tmp, name)
        with zipfile.ZipFile(path, "w") as z:
            for n, data in files.items():
                z.writestr(n, data, compress_type=(packing or {}).get(n))
        return path

    def lib(self):
        lib = os.path.join(self.tmp, "library")
        os.makedirs(lib, exist_ok=True)
        return lib

    def refused(self, path, says):
        with self.assertRaises(looks.LookError) as cm:
            looks.import_zip(path, self.lib())
        self.assertIn(says, str(cm.exception))
        return str(cm.exception)

    def test_zipbom_en_vreemde_inpakking(self):
        # SEC M1: bzip2 en LZMA pakt Python uit zonder grens (925 bytes werden 1,1 GB geheugen). Alleen stored en
        # deflate; versleuteld nooit; een bestand dat veel groter wordt dan in de zip ook niet
        import zipfile
        good = json.dumps(dict(GOOD, name="Bom"))
        for packing in (zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA):
            self.refused(self.zipped({"look.json": good, "bg.glsl": BG, "readme.txt": "x"}, packing={"readme.txt": packing}),
                         "packed in a way")
        self.refused(self.zipped({"look.json": good, "bg.glsl": BG, "readme.txt": "\0" * 60000},
                                 packing={"readme.txt": zipfile.ZIP_DEFLATED}), "far more")
        # versleuteld: de vlag in de centrale map (zipfile kan zelf niet versleutelen)
        path = self.zipped({"look.json": good, "bg.glsl": BG})
        with open(path, "rb") as f:
            raw = bytearray(f.read())
        at = raw.find(b"PK\x01\x02")
        while at >= 0:
            raw[at + 8] |= 1
            at = raw.find(b"PK\x01\x02", at + 4)
        with open(path, "wb") as f:
            f.write(raw)
        self.refused(path, "password")
        # gewoon met deflate ingepakt (zo zipt Windows) gaat wel
        lk = looks.import_zip(self.zipped({"look.json": good, "bg.glsl": BG}, "ok.zip",
                                          packing={"look.json": zipfile.ZIP_DEFLATED, "bg.glsl": zipfile.ZIP_DEFLATED}),
                              self.lib())
        self.assertEqual(lk["key"], "bom")

    def test_kapotte_zip_geeft_gewone_woorden(self):
        # SEC L2: een kapotte zip gaf "Error 500"
        good = json.dumps(dict(GOOD, name="Kapot"))
        path = self.zipped({"look.json": good, "bg.glsl": BG})
        with open(path, "rb") as f:
            raw = f.read()
        at = raw.index(BG.encode())
        with open(path, "wb") as f:
            f.write(raw[:at] + b"X" + raw[at + 1:])  # CRC klopt niet meer
        self.refused(path, "could not read this zip")
        self.refused(self.zipped({"diep/look.json": "[" * 60000, "diep/bg.glsl": BG}, "diep.zip"), "nested too deeply")
        self.assertEqual(os.listdir(looks.own_folder(self.lib())), [])  # niets bleef achter

    def test_alleen_ascii_en_kleine_letters(self):
        # SEC L4: met re.I paste [a-z] ook op ſ, ı, İ en het Kelvin-teken
        good = json.dumps(dict(GOOD, name="Ascii"))
        for odd in ("ſtar.glsl", "lıcense.txt", "Kelvin.glsl", "İ.glsl"):
            self.refused(self.zipped({"look.json": good, "bg.glsl": BG, odd: BG}), "a look holds only")
        self.refused(self.zipped({"look.json": good, "LOOK.JSON": good, "bg.glsl": BG}), "twice")
        lk = looks.import_zip(self.zipped({"ascii/LOOK.JSON": good, "ascii/BG.glsl": BG, "ascii/LICENSE.txt": "MIT"}),
                              self.lib())
        folder = os.path.join(looks.own_folder(self.lib()), lk["key"])
        self.assertEqual(sorted(os.listdir(folder)), ["bg.glsl", "license.txt", "look.json"])

    def test_zip_zoals_de_prompt_hem_vraagt(self):
        # 23 dec: de prompt vraagt de AI nu zelf om een zip (ChatGPT en Claude maken die met Python: een map met een
        # eigen regel voor de map, deflate, LICENSE.txt in hoofdletters). Die zip moet zonder meer binnenkomen.
        import zipfile
        root = os.path.dirname(HERE)
        prompt = open(os.path.join(root, "web", "look-prompt.md"), encoding="utf-8").read()
        answer = prompt[prompt.index("ANSWER"):]
        for words in ("zip file", "LICENSE.txt", "No other files and no folders inside it", "1 MB",
                      "Add a look… (.zip)", "If you cannot make files"):
            self.assertIn(words, answer, words)
        self.assertGreaterEqual(looks.MAX_ZIP, 1024 * 1024)  # "far under 1 MB" moet waar blijven
        self.assertTrue(looks.TEXT_RE.match("license.txt"))
        good = json.dumps(dict(GOOD, name="Aurora Drift"))
        path = os.path.join(self.tmp, "aurora-drift.zip")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("aurora-drift/", "")
            z.writestr("aurora-drift/look.json", good)
            z.writestr("aurora-drift/bg.glsl", BG)
            z.writestr("aurora-drift/LICENSE.txt", "MIT License\n\nCopyright (c) 2026 me\n")
        lk = looks.import_zip(path, self.lib())
        self.assertEqual(lk["key"], "aurora-drift")
        folder = os.path.join(looks.own_folder(self.lib()), lk["key"])
        self.assertEqual(sorted(os.listdir(folder)), ["bg.glsl", "license.txt", "look.json"])

    def test_alleen_wat_de_look_gebruikt(self):
        # SEC L4: een shader die look.json niet noemt, komt er niet in en gaat niet mee bij delen
        good = json.dumps(dict(GOOD, name="Used Only"))
        lk = looks.import_zip(self.zipped({"look.json": good, "bg.glsl": BG, "extra.glsl": "// verborgen",
                                           "readme.md": "hi"}), self.lib())
        folder = os.path.join(looks.own_folder(self.lib()), lk["key"])
        self.assertEqual(sorted(os.listdir(folder)), ["bg.glsl", "look.json", "readme.md"])
        for name, data in (("extra.glsl", "// later bijgezet"), ("notes.txt", "geheim"), ("ſtar.glsl", "x")):
            with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
                f.write(data)
        import zipfile
        with zipfile.ZipFile(io_bytes(looks.export_zip(lk["key"], self.lib()))) as z:
            self.assertEqual(sorted(z.namelist()), ["used-only/bg.glsl", "used-only/look.json", "used-only/readme.md"])
        with zipfile.ZipFile(io_bytes(looks.export_zip("kinetic-type", self.lib()))) as z:  # beide shaders van de studio
            self.assertEqual(sorted(z.namelist()), ["kinetic-type/flat.glsl", "kinetic-type/grain.glsl",
                                                    "kinetic-type/look.json"])

    def test_windows_namen_in_een_zip(self):
        # SEC L5: "con" werd een echte map, "nul" een 500
        good = json.dumps(dict(GOOD, name="Win"))
        self.refused(self.zipped({"look.json": good, "bg.glsl": BG, "con.glsl": BG}), "Windows keeps")
        self.refused(self.zipped({"look.json": json.dumps(dict(GOOD, name="Nul")), "bg.glsl": BG}), "Windows keeps")
        lk = looks.import_zip(self.zipped({"aux/look.json": good, "aux/bg.glsl": BG}), self.lib())
        self.assertEqual(lk["key"], "win")  # de map heet als een apparaat: dan de naam van de look

    def test_geen_naam_van_een_studiolook(self):
        # SEC L6: "Plain" van iemand anders naast de echte
        for name in ("Plain", " neon grid ", "Pl​ain", "ＰＬＡＩＮ"):
            self.refused(self.zipped({"fake-look/look.json": json.dumps(dict(GOOD, name=name)), "fake-look/bg.glsl": BG}),
                         "belongs to a look of the studio")
        self.assertEqual(os.listdir(looks.own_folder(self.lib())), [])

    def test_bestaat_al_met_de_naam(self):
        # 17: de pagina zegt welke look er al is, met zijn naam
        good = json.dumps(dict(GOOD, name="My Glow"))
        looks.import_zip(self.zipped({"my-glow/look.json": good, "my-glow/bg.glsl": BG}), self.lib())
        with self.assertRaises(looks.LookExists) as cm:
            looks.import_zip(self.zipped({"my-glow/look.json": json.dumps(dict(GOOD, name="Other")),
                                          "my-glow/bg.glsl": BG}, "b.zip"), self.lib())
        self.assertEqual(str(cm.exception), "You already have the look “My Glow”.")

    def test_route_zegt_het_in_woorden(self):
        # SEC M1 + L2 via de route: 400 met uitleg, nooit een kale 500
        import zipfile
        from tests import TestClient
        from app import server
        c = TestClient(server.app)
        bom = self.zipped({"look.json": json.dumps(GOOD), "bg.glsl": BG, "readme.txt": "x"},
                          packing={"readme.txt": zipfile.ZIP_BZIP2})
        with open(bom, "rb") as f:
            r = c.post("/api/lyricvideo/looks/import", files={"file": ("bom.zip", f.read(), "application/zip")})
        self.assertEqual(r.status_code, 400)
        self.assertIn("packed in a way", r.json()["detail"])

    def test_importresten_weg_bij_de_start(self):
        # SEC L9: een import die halverwege stopte, bleef voor altijd staan
        own = looks.own_folder(self.lib())
        os.makedirs(os.path.join(own, ".import-abc123", "x"))
        os.makedirs(os.path.join(own, "mine"))
        self.assertEqual(looks.clean_imports(self.lib()), 1)
        self.assertEqual(os.listdir(own), ["mine"])
        self.assertEqual(looks.clean_imports(os.path.join(self.tmp, "nergens")), 0)

    def test_l8_importeren_eigen_map(self):
        lib = os.path.join(self.tmp, "library")
        os.makedirs(lib)
        good = json.dumps(dict(GOOD, name="My Glow"))
        # de bestanden in één map (zo zipt Windows een map) of bovenaan
        lk = looks.import_zip(self.zipped({"my-glow/look.json": good, "my-glow/bg.glsl": BG, "my-glow/LICENSE.txt": "MIT"}), lib)
        self.assertEqual((lk["key"], lk["own"]), ("my-glow", True))
        self.assertTrue(os.path.isfile(os.path.join(lib, "_looks", "my-glow", "bg.glsl")))
        lk2 = looks.import_zip(self.zipped({"look.json": json.dumps(dict(GOOD, name="Top Files")), "bg.glsl": BG}, "b.zip"), lib)
        self.assertEqual(lk2["key"], "top-files")  # zonder map: de naam van de look
        r = looks.load_all(looks.folders(lib), own=looks.own_folder(lib))
        own = {lk["key"]: lk["own"] for lk in r["looks"]}
        self.assertEqual((own["plain"], own["my-glow"], own["top-files"]), (False, True, True))
        self.assertEqual(os.listdir(looks.own_folder(lib)), ["my-glow", "top-files"])  # geen importresten
        # dezelfde naam: pas na de vraag vervangen
        with self.assertRaises(looks.LookExists):
            looks.import_zip(self.zipped({"my-glow/look.json": good, "my-glow/bg.glsl": BG}, "c.zip"), lib)
        looks.import_zip(self.zipped({"my-glow/look.json": good, "my-glow/bg.glsl": BG}, "c.zip"), lib, replace=True)
        self.assertFalse(os.path.exists(os.path.join(lib, "_looks", "my-glow", "LICENSE.txt")))  # echt vervangen
        # een look van de studio kan niet vervangen worden
        with self.assertRaises(looks.LookError) as cm:
            looks.import_zip(self.zipped({"plain/look.json": good, "plain/bg.glsl": BG}, "d.zip"), lib, replace=True)
        self.assertIn("studio has a look", str(cm.exception))
        # delen en verwijderen
        import zipfile
        with zipfile.ZipFile(io_bytes(looks.export_zip("my-glow", lib))) as z:
            self.assertEqual(sorted(z.namelist()), ["my-glow/bg.glsl", "my-glow/look.json"])
        with zipfile.ZipFile(io_bytes(looks.export_zip("neon-grid", lib))) as z:  # ook een look van de studio
            self.assertIn("neon-grid/synthwave.glsl", z.namelist())
        looks.remove(lib, "my-glow")
        self.assertFalse(os.path.exists(os.path.join(lib, "_looks", "my-glow")))
        with self.assertRaises(FileNotFoundError):
            looks.remove(lib, "plain")  # niet de eigen look van de studio
        with self.assertRaises(looks.LookError):
            looks.remove(lib, "../library")

    def test_l8_veilig(self):
        lib = os.path.join(self.tmp, "library")
        os.makedirs(lib)
        good = json.dumps(GOOD)
        for files, says in (
                ({"../evil.glsl": BG, "look.json": good}, "leaves the look"),
                ({"a/../../evil/look.json": good}, "leaves the look"),
                ({"C:/x/look.json": good}, "leaves the look"),
                ({"look.json": good, "bg.glsl": BG, "run.js": "alert(1)"}, '"run.js"'),
                ({"look.json": good, "bg.glsl": BG, "x.exe": "MZ"}, '"x.exe"'),
                ({"a/look.json": good, "b/bg.glsl": BG}, "one folder"),
                ({"bg.glsl": BG}, "look.json is missing"),
                ({"look.json": good}, "bg.glsl is not in the look"),  # dezelfde keuring als elke look
                ({"look.json": json.dumps(dict(GOOD, license="CC-BY-NC-4.0")), "bg.glsl": BG}, "license"),
                ({"look.json": good, "bg.glsl": "x" * (70 * 1024)}, "larger than")):
            with self.assertRaises(looks.LookError) as cm:
                looks.import_zip(self.zipped(files), lib)
            self.assertIn(says, str(cm.exception), files)
        with open(os.path.join(self.tmp, "not.zip"), "wb") as f:
            f.write(b"not a zip at all")
        with self.assertRaises(looks.LookError):
            looks.import_zip(os.path.join(self.tmp, "not.zip"), lib)
        with open(os.path.join(self.tmp, "big.zip"), "wb") as f:  # groter dan 1 MB: niet eens geopend
            f.write(b"\0" * (1024 * 1024 + 1))
        with self.assertRaises(looks.LookError) as cm:
            looks.import_zip(os.path.join(self.tmp, "big.zip"), lib)
        self.assertIn("larger than", str(cm.exception))
        self.assertEqual(os.listdir(looks.own_folder(lib)), [])  # niets bleef achter
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "evil.glsl")))

    def test_l8_routes(self):
        from tests import TestClient
        from app import server
        c = TestClient(server.app)
        files = {"file": ("glow.zip", open(self.zipped({"route-glow/look.json": json.dumps(dict(GOOD, name="Route Glow")),
                                                         "route-glow/bg.glsl": BG}), "rb").read(), "application/zip")}
        try:
            r = c.post("/api/lyricvideo/looks/import", files=files)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["look"]["key"], "route-glow")
            self.assertTrue(next(lk for lk in r.json()["looks"] if lk["key"] == "route-glow")["own"])
            self.assertEqual(c.post("/api/lyricvideo/looks/import", files=files).status_code, 409)  # al geïnstalleerd
            self.assertEqual(c.post("/api/lyricvideo/looks/import?replace=true", files=files).status_code, 200)
            z = c.get("/api/lyricvideo/looks/route-glow/zip")
            self.assertEqual((z.status_code, z.headers["content-type"]), (200, "application/zip"))
            self.assertEqual(c.get("/api/lyricvideo/looks/nope/zip").status_code, 404)
            bad = {"file": ("bad.zip", open(self.zipped({"look.json": "{}", "run.js": "x"}, "bad.zip"), "rb").read(), "application/zip")}
            r = c.post("/api/lyricvideo/looks/import", files=bad)
            self.assertEqual(r.status_code, 400)
            self.assertIn("run.js", r.json()["detail"])
            self.assertEqual(c.delete("/api/lyricvideo/looks/plain").status_code, 404)
        finally:
            self.assertEqual(c.delete("/api/lyricvideo/looks/route-glow").status_code, 200)
        self.assertNotIn("route-glow", [lk["key"] for lk in c.get("/api/lyricvideo/looks").json()["looks"]])


class VervangTest(unittest.TestCase):
    """1.1.1 (review van buiten, 22 dec): vervangen en verwijderen wisten de oude map eerst. Een bestand dat open stond
    liet een half gewiste look achter, een mislukte verplaatsing verloor hem. Nu: eerst opzij (één stap), dan pas weg."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="ace_looks_111_")
        self.lib = os.path.join(self.tmp, "library")
        os.makedirs(self.lib)
        self.own = os.path.join(self.lib, "_looks")
        good = json.dumps(dict(GOOD, name="My Glow"))
        self.new = {"my-glow/look.json": good, "my-glow/bg.glsl": BG}
        looks.import_zip(self.zipped({**self.new, "my-glow/LICENSE.txt": "MIT"}, "oud.zip"), self.lib)

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    zipped = RouteTest.zipped

    def heel(self):  # de oude look staat er nog helemaal (met zijn LICENSE) en er ligt niets opzij
        names = sorted(os.listdir(self.own))
        return names == ["my-glow"] and sorted(os.listdir(os.path.join(self.own, "my-glow"))) == [
            "bg.glsl", "license.txt", "look.json"]  # names are installed in lower case

    def test_nieuwe_kan_niet_op_zijn_plaats_oude_blijft(self):
        from unittest import mock
        real = os.replace

        def fail_new(src, dst):  # de nieuwe look (uit .import-…) verplaatsen mislukt
            if ".import-" in src:
                raise OSError(13, "Access is denied")
            return real(src, dst)
        with mock.patch.object(looks.os, "replace", side_effect=fail_new):
            with self.assertRaises(looks.LookError) as cm:
                looks.import_zip(self.zipped(self.new, "nieuw.zip"), self.lib, replace=True)
        self.assertIn("could not be put in place", str(cm.exception))
        self.assertTrue(self.heel(), os.listdir(self.own))

    def test_bestand_open_niets_veranderd(self):
        from unittest import mock
        real = os.replace

        def locked(src, dst):  # Windows: een map met een open bestand erin kan niet hernoemd worden
            if os.path.basename(src) == "my-glow" and ".old-" in dst:
                raise PermissionError(32, "The process cannot access the file")
            return real(src, dst)
        with mock.patch.object(looks.os, "replace", side_effect=locked):
            with self.assertRaises(looks.LookBusy) as cm:
                looks.import_zip(self.zipped(self.new, "nieuw.zip"), self.lib, replace=True)
            self.assertIn("Nothing was changed", str(cm.exception))
            self.assertTrue(self.heel())
            with self.assertRaises(looks.LookBusy):
                looks.remove(self.lib, "my-glow")
        self.assertTrue(self.heel())

    def test_vervangen_en_verwijderen_lukken_zonder_resten(self):
        looks.import_zip(self.zipped(self.new, "nieuw.zip"), self.lib, replace=True)
        self.assertEqual(os.listdir(self.own), ["my-glow"])  # geen .old-… en geen .import-…
        self.assertEqual(sorted(os.listdir(os.path.join(self.own, "my-glow"))), ["bg.glsl", "look.json"])
        looks.remove(self.lib, "my-glow")
        self.assertEqual(os.listdir(self.own), [])

    def test_bij_de_start_terugzetten_of_opruimen(self):
        # de nieuwe kwam nooit aan: de oude gaat terug op zijn plaats
        os.replace(os.path.join(self.own, "my-glow"), os.path.join(self.own, ".old-my-glow-1a2b3c4d"))
        # en een oude naast een look die er wel staat: die mag weg
        os.makedirs(os.path.join(self.own, ".old-my-glow-99887766"))
        self.assertEqual(looks.clean_imports(self.lib), 1)
        self.assertTrue(self.heel(), os.listdir(self.own))


def io_bytes(data):
    import io
    return io.BytesIO(data)


if __name__ == "__main__":
    unittest.main()
