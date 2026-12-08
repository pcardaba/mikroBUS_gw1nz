"""Extra command-line options of the open-source tools ([oss] in project.toml, Tool options of the Build
page): checked (options the build owns are refused), written back by the cockpit, and given to the tools.

Run:  python -m unittest discover fpga/tests
"""
import _env  # noqa: F401  (test settings: first import)
import tempfile
import unittest
from pathlib import Path

from mkbus_gw1nz import cli, flow, project
from mkbus_gw1nz.board import Board
from mkbus_gw1nz.gui import App
from mkbus_gw1nz.project import ProjectError
from mkbus_gw1nz.toolchain import Toolchain, ToolError


class TestCheck(unittest.TestCase):
    def test_accepted(self):
        got = flow.tool_options({"synth_gowin": "-noalu -nowidelut",
                                 "nextpnr": "--placer-heap-alpha 0.2 --tmg-ripup --vopt ireg_in_iob -o oreg_in_iob "
                                            "--placer-heap-alpha -0.1 --router router2",
                                 "gowin_pack": "--compress"})
        self.assertEqual(got["synth_gowin"], ["-noalu", "-nowidelut"])
        self.assertEqual(got["nextpnr"][-2:], ["--router", "router2"])
        self.assertEqual(flow.tool_options({"nextpnr": ""}), {})

    def test_refused(self):
        for tool, text, why in [
                ("nextpnr", "--seed 3", "seed field"), ("nextpnr", "--see=3", "seed field"),   # unambiguous beginning
                ("nextpnr", "-qv", "messages"), ("nextpnr", "--sdc x.sdc", "Constraints"),
                ("nextpnr", "--vopt cst=x.cst", "Pins"), ("nextpnr", "--vopt=family=GW1N-1", "FPGA"),
                ("nextpnr", "-ocst=x", "Pins"), ("nextpnr", "--no-route", "routed"), ("nextpnr", '"open', "quotation"),
                ("gowin_pack", "-co x.fs", "build"), ("gowin_pack", "--out x.fs", "build"),
                ("gowin_pack", "--jtag_as_gpio", "JTAG"), ("gowin_pack", "--reconfign_as_gpio", "RELOAD"),
                ("synth_gowin", "-top other", "Project"), ("synth_gowin", "'-noalu; shell'", "end the command"),
                ("synth_gowin", "-noalu;tee", "end the command")]:
            with self.subTest(tool=tool, text=text):
                with self.assertRaises(flow.FlowError) as e:
                    flow.tool_options({tool: text})
                self.assertIn(why, str(e.exception))

    def test_all_problems_listed(self):
        with self.assertRaises(flow.FlowError) as e:
            flow.tool_options({"nextpnr": "--seed 1 --freq 50", "gowin_pack": "--done_as_gpio"})
        self.assertEqual(str(e.exception).count("[oss]"), 3)


class TestProjectFile(unittest.TestCase):
    def test_read_write(self):
        with tempfile.TemporaryDirectory() as d:
            root = cli.new_project(Path(d) / "p", "blinky")
            p = project.load(root)
            self.assertEqual(p.oss_options, {})
            data = dict(p.raw, oss={"nextpnr": "--tmg-ripup", "synth_gowin": ["-noalu", "-nowidelut"], "gowin_pack": ""})
            p = project.save(root, data)
            self.assertEqual(p.oss_options, {"nextpnr": "--tmg-ripup", "synth_gowin": "-noalu -nowidelut"})
            text = (root / project.PROJECT_FILE).read_text()
            self.assertIn("[oss]", text)
            self.assertNotIn("gowin_pack", text.split("[oss]")[1].split("[pins]")[0])
            with self.assertRaises(ProjectError):
                project.save(root, dict(p.raw, oss={"nextpnr": 3}))
            self.assertEqual(project.load(root).oss_options["nextpnr"], "--tmg-ripup")   # the last valid file is kept
            (root / project.PROJECT_FILE).write_text(text.replace("[oss]", '[oss]\nyosys = "-q"'))
            with self.assertRaises(ProjectError) as e:
                project.load(root)
            self.assertIn("yosys", str(e.exception))

    def test_cockpit_save(self):
        with tempfile.TemporaryDirectory() as d:
            root = cli.new_project(Path(d) / "p", "blinky")
            app = App(str(root))
            view = app.api("POST", "/api/project/save", {}, {"oss_options": {"nextpnr": " --tmg-ripup ", "gowin_pack": ""}})
            self.assertEqual(view["oss_options"], {"nextpnr": "--tmg-ripup"})
            tools = {t["key"]: t for t in view["tools"]}
            self.assertIn("--timing-allow-fail", tools["nextpnr"]["given"])
            self.assertIn("-top top", tools["synth_gowin"]["given"])
            with self.assertRaises(flow.FlowError):
                app.api("POST", "/api/project/save", {}, {"oss_options": {"nextpnr": "--seed 2"}})
            self.assertEqual(project.load(root).oss_options, {"nextpnr": "--tmg-ripup"})
            view = app.api("POST", "/api/project/save", {}, {"oss_options": {}})
            self.assertEqual(view["oss_options"], {})
            self.assertNotIn("[oss]", (root / project.PROJECT_FILE).read_text())


class TestBuild(unittest.TestCase):
    """The options reach the tools (real open-source tools of the core install)."""

    def test_build(self):
        try:
            tc = Toolchain(flow="oss")
            tc.yosys()
        except ToolError as e:
            self.skipTest(str(e))
        with tempfile.TemporaryDirectory() as d:
            root = cli.new_project(Path(d) / "p", "blinky")
            p = project.load(root)
            project.save(root, dict(p.raw, oss={"synth_gowin": "-noalu", "nextpnr": "--placer-heap-alpha 0.15",
                                                "gowin_pack": "--compress"}))
            p = project.load(root)
            log = []
            res = flow.build(p, Board(), tc, log=log.append)
            self.assertTrue(res.ok)
            self.assertFalse(res.utilization.get("ALU", (0, 0))[0], "synth_gowin -noalu: no ALU cell")
            self.assertIn("--placer-heap-alpha 0.15", (p.build_dir / "nextpnr.log").read_text().splitlines()[0])
            self.assertIn("--compress", (p.build_dir / "pack.log").read_text().splitlines()[0])
            self.assertTrue(any("extra nextpnr options" in l for l in log))
            self.assertEqual(flow.last_result(p)["options"]["gowin_pack"], "--compress")
            # an option the build owns stops the build before any tool runs
            (root / project.PROJECT_FILE).write_text((root / project.PROJECT_FILE).read_text()
                                                     .replace("--compress", "--jtag_as_gpio"))
            with self.assertRaises(flow.FlowError):
                flow.build(project.load(root), Board(), tc, log=log.append)


if __name__ == "__main__":
    unittest.main()
