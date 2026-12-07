"""Tests of the adapter detection parser, the project.toml writer and the cockpit API
(no FPGA tools needed).  Run:  python -m unittest discover -s fpga/tests
"""
import _env  # noqa: F401  (test settings: first import)
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from mkbus_gw1nz import cables, project

SCAN = """Bus device vid:pid       probe_type manufacturer serial product
001 008    0x1a86:0x55dd ch347_jtag  WCH          0001   USB To UART+JTAG
003 002    0x0403:0x6010 FTDI2232    FTDI         FT1234 Dual RS232-HS
Error: can't open device with vid:pid = 0x1366:0x0105. Error code -3 Access denied (insufficient permissions)
"""


class CablesTest(unittest.TestCase):
    def test_parse_scan(self):
        found = cables.parse_scan(SCAN)
        self.assertEqual([a.usb_id for a in found], ["1a86:55dd", "0403:6010", "1366:0105"])
        self.assertEqual([a.accessible for a in found], [True, True, False])
        self.assertEqual(found[0].cable(), "ch347_jtag")
        self.assertEqual(found[1].cable(), "ft2232")            # generic name for a shared FTDI USB ID
        self.assertEqual(found[2].cable({"jlink": (0x1366, 0x0105)}), "jlink")
        self.assertIn("USB To UART+JTAG", found[0].describe())

    def test_old_message_typo(self):                           # older openFPGALoader wrote "vid:vid"
        self.assertEqual(cables.parse_scan("can't open device with vid:vid = 0x1a86:0x55dd.")[0].usb_id, "1a86:55dd")

    def test_explicit_cable_needs_no_scan(self):
        self.assertEqual(cables.resolve(None, "ft2232_b"), "ft2232_b")

    def test_udev(self):
        self.assertIn('ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="55dd"', cables.udev_rules(["1A86:55DD"]))


TEMPLATES = Path(project.__file__).with_name("templates")


class ProjectWriteTest(unittest.TestCase):
    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(TEMPLATES / "blinky", d, dirs_exist_ok=True)
            p = project.load(d)
            data = p.raw
            data["pins"]["data[2]"] = {"pin": "J3.1", "open_drain": True, "drive": 12}
            data["program"]["cable"] = "ft2232"
            q = project.save(d, data, {"clk": "oscillator"})
            self.assertEqual(q.pins, data["pins"])
            self.assertEqual(q.cable, "ft2232")
            self.assertEqual(q.raw["project"]["sources"], ["rtl/*.v"])
            self.assertIn("# oscillator", (Path(d) / "project.toml").read_text())


class ExcludeTest(unittest.TestCase):
    def test_exclude_files_patterns_folders(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(TEMPLATES / "blinky", d, dirs_exist_ok=True)
            rtl = Path(d) / "rtl"
            (rtl / "old_a.v").write_text("module old_a; endmodule\n")
            (rtl / "attic").mkdir()
            (rtl / "attic" / "b.v").write_text("module b; endmodule\n")
            p = project.load(d)
            data = p.raw
            data["project"]["sources"] = ["rtl/**/*.v"]
            data["project"]["exclude"] = ["rtl/old_*.v", "rtl/attic"]
            q = project.save(d, data)
            self.assertEqual([q.rel(f) for f in q.sources], ["rtl/top.v"])
            self.assertEqual(q.excluded, {"rtl/old_a.v": "rtl/old_*.v", "rtl/attic/b.v": "rtl/attic"})
            self.assertIn('exclude = ["rtl/old_*.v", "rtl/attic"]', (Path(d) / "project.toml").read_text())
            data["project"]["exclude"] = ["rtl"]                    # nothing left: allowed, reported
            q = project.save(d, data)
            self.assertEqual(q.sources, [])
            self.assertIn("every source file is excluded", q.problems[0])
            with self.assertRaises(project.ProjectError):
                q.require_sources()                                  # build / check / sim refuse

    def test_missing_files_do_not_block_loading(self):
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(TEMPLATES / "blinky", d, dirs_exist_ok=True)
            (Path(d) / "rtl" / "top.v").unlink()
            p = project.load(d)
            self.assertTrue(any("no file matches" in x for x in p.problems), p.problems)


class GuiApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from http.server import ThreadingHTTPServer
        from mkbus_gw1nz import gui
        cls.tmp = tempfile.mkdtemp()
        os.environ["XDG_CONFIG_HOME"] = os.environ["APPDATA"] = cls.tmp      # keep the user's settings clean
        cls.proj = Path(cls.tmp) / "blinky"
        shutil.copytree(TEMPLATES / "blinky", cls.proj)
        cls.app = gui.App(str(cls.proj))
        gui.Handler.app = cls.app
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), gui.Handler)
        cls.app.server = cls.server
        cls.url = "http://127.0.0.1:%d" % cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def call(self, path, body=None, token=True, host=None):
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode())
        if token:
            req.add_header("X-Token", self.app.token)
        if host:
            req.add_header("Host", host)
        if body is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=10) as r:
            return json.loads(r.read() or b"null")

    def status(self, *a, **k):
        try:
            self.call(*a, **k)
            return 200
        except urllib.error.HTTPError as e:
            return e.code

    def test_security(self):
        self.assertEqual(self.status("/api/state", token=False), 403)
        self.assertEqual(self.status("/api/state", host="attacker.example:80"), 403)
        self.assertEqual(self.status("/api/nope"), 404)
        with urllib.request.urlopen(self.url + "/?k=" + self.app.token) as r:        # the link printed by `gui` carries the key
            self.assertIn(self.app.token.encode(), r.read())
        for url in ("/", "/?k=wrong", "/index.html"):                                # nobody else gets the page (and so the key)
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(self.url + url)
            self.assertEqual(cm.exception.code, 403)
            self.assertNotIn(self.app.token.encode(), cm.exception.read())
        with urllib.request.urlopen(self.url + "/app.js") as r:                      # scripts hold no secret
            self.assertEqual(r.status, 200)

    def test_stop_a_job(self):
        # a testbench without $finish never ends: the Stop button ends the tool, the cockpit stays usable
        import sys
        import time
        from mkbus_gw1nz import flow

        def endless(log):
            rc = flow.run([sys.executable, "-c", "import time; print('started', flush=True); time.sleep(120)"],
                          self.proj, self.proj / "build" / "endless.log", None, log)
            if rc:
                raise flow.FlowError("simulation failed")
        self.assertEqual(self.status("/api/stop", {}), 400)                # nothing runs
        job = self.app.start("sim", endless)
        for _ in range(100):
            if job.lines:
                break
            time.sleep(0.05)
        self.assertTrue(self.call("/api/job")["can_stop"])
        self.call("/api/stop", {})
        for _ in range(100):
            if not job.running:
                break
            time.sleep(0.05)
        self.assertEqual((job.running, job.ok, job.error), (False, False, "stopped"))
        self.assertLess(job.seconds, 20)

    def test_gowin_setting(self):
        st = self.call("/api/gowin")
        self.assertEqual((st["setup"], st["ok"], st["flow"]), ("", False, "oss"))
        self.assertEqual(self.call("/api/state")["flow"], "oss")
        self.assertEqual(self.status("/api/gowin", {"flow": "gowin"}), 400)             # not set up: refused
        st = self.call("/api/gowin", {"setup": str(self.proj / "no_such_script.sh")})   # saved, with the reason it fails
        self.assertEqual(st["ok"], False)
        self.assertIn("does not exist", st["error"])
        self.assertEqual(self.call("/api/gowin", {"setup": ""})["setup"], "")
        self.assertEqual((st["sim_models"], st["sim_kind"]), ("auto", "yosys"))         # models of the simulation
        self.assertEqual(self.call("/api/gowin", {"sim_models": "yosys"})["sim_models"], "yosys")
        self.assertIn("Gowin", self.call("/api/gowin", {"sim_models": "gowin"})["sim_error"])   # not set up: said on the page
        self.assertEqual(self.status("/api/gowin", {"sim_models": "best"}), 400)
        self.assertEqual(self.call("/api/gowin", {"sim_models": "auto"})["sim_error"], "")
        self.assertEqual(self.status("/api/project/save", "not an object"), 400)

    def test_ip_cores_need_the_gowin_flow(self):
        r = self.call("/api/ip")
        self.assertEqual((r["enabled"], r["cores"], r["instances"]), (False, [], []))
        self.assertIn("Gowin flow", r["reason"])
        self.assertEqual(self.status("/api/ip/generate", {"core": "fifo", "name": "f0", "values": {}}), 400)

    def test_state_and_board(self):
        st = self.call("/api/state")
        self.assertEqual(st["project"]["name"], "blinky")
        g = st["board"]["geometry"]
        self.assertEqual((g["width"], g["height"]), (25.4, 57.15))
        self.assertEqual(len([p for p in g["pads"] if p["user_pin"]]), 29)   # 11 mikroBUS + 18 header

    def test_pins_check_and_save(self):
        r = self.call("/api/pins/check", {"pins": {"clk": "CLK", "led": {"pin": "J4.1", "drive": 7}},
                                          "bits": {"clk": "input", "led": "output", "rst_n": "input"}})
        self.assertEqual(len(r["errors"]), 2)                            # bad drive, rst_n without pin
        self.assertEqual(self.status("/api/project/save", {"pins": {"x": "NOPE"}}), 400)
        pins = {"clk": "CLK", "rst_n": "RESET", "led": {"pin": "J4.2", "slew": "slow"}}
        v = self.call("/api/project/save", {"pins": pins, "cable": "ft2232"})
        self.assertEqual(v["pins"], pins)
        self.assertEqual(v["cable"], "ft2232")
        self.assertEqual(project.load(self.proj).pins, pins)

    def test_editor_setting(self):
        r = self.call("/api/editors")
        self.assertIn("automatic", r)
        self.assertEqual(self.status("/api/editor", {"custom": "no-such-editor-xyz"}), 400)
        if r["options"]:
            o = r["options"][0]
            self.assertEqual(self.call("/api/editor", o)["current"]["argv"], o["argv"])
        self.assertEqual(self.call("/api/editor", {})["current"], {})          # back to automatic

    def test_exclude_toggle(self):
        rtl = self.proj / "rtl"
        for n in ("old_a.v", "old_b.v"):
            (rtl / n).write_text("module %s; endmodule\n" % n[:-2])
        v = self.call("/api/project/exclude", {"file": "rtl/old_a.v", "exclude": True})
        self.assertEqual(v["excluded"], [{"file": "rtl/old_a.v", "pattern": "rtl/old_a.v"}])
        v = self.call("/api/project/exclude", {"file": "rtl/old_a.v", "exclude": False})
        self.assertEqual(v["excluded"], [])
        # pattern: including one file needs expand=True, which keeps the other file excluded
        self.call("/api/project/save", {"exclude": ["rtl/old_*.v"]})
        self.assertEqual(self.status("/api/project/exclude", {"file": "rtl/old_a.v", "exclude": False}), 400)
        v = self.call("/api/project/exclude", {"file": "rtl/old_a.v", "exclude": False, "expand": True})
        self.assertEqual(v["exclude"], ["rtl/old_b.v"])
        self.assertIn("rtl/old_a.v", v["files"])
        # excluding every source is allowed (reported), and can be undone from the cockpit
        self.call("/api/project/save", {"exclude": ["rtl"]})
        v = self.call("/api/state")["project"]
        self.assertTrue(v["problems"])
        self.assertEqual(self.status("/api/run", {"action": "build"}), 400)
        v = self.call("/api/project/exclude", {"file": "rtl/top.v", "exclude": False, "expand": True})
        self.assertIn("rtl/top.v", v["files"])
        self.call("/api/project/save", {"exclude": []})
        for n in ("old_a.v", "old_b.v"):
            (rtl / n).unlink()
        self.assertEqual(self.call("/api/state")["project"]["problems"], [])

    def test_views_api(self):
        from mkbus_gw1nz import toolchain
        self.assertEqual(self.status("/api/chip"), 400)                # no build yet: clear message
        if not toolchain.web_libs_ok():
            self.assertEqual(self.call("/api/schematic"), {"missing_libs": True})
        self.assertEqual(self.call("/api/waves/list")["files"], [])
        self.assertEqual(self.status("/api/waves/data?file=../../etc/passwd&ids=0&t0=0&t1=1"), 400)
        self.assertEqual(self.status("/lib/../gui.py"), 404)

    def test_blocks_and_memory_api(self):
        b = self.call("/api/blocks")
        self.assertTrue(any(x["id"] == "flash" for x in b["blocks"]))
        g = self.call("/api/memory/generate", {"params": {"name": "ram_t", "kind": "sp", "depth": 64, "width": 8}})
        self.assertIn("module ram_t", g["module"])
        self.assertEqual(self.status("/api/project/addfiles", {"files": {"../escape.v": "x"}}), 400)
        r = self.call("/api/project/addfiles", {"files": g["files"]})
        self.assertEqual(r["written"], ["rtl/ram_t.v"])
        self.assertEqual(self.call("/api/project/addfiles", {"files": g["files"]}), {"exists": ["rtl/ram_t.v"]})
        self.assertEqual(self.call("/api/memory/list")[0]["params"]["depth"], 64)
        (self.proj / "rtl" / "ram_t.v").unlink()

    def test_open_stays_in_project(self):
        self.assertEqual(self.status("/api/open", {"path": "../../etc"}), 400)


if __name__ == "__main__":
    unittest.main()
