"""Tests of the source checks (message parsing; a real Yosys run when the core tools are installed)."""
import _env  # noqa: F401  (test settings: first import)
import shutil
import tempfile
import unittest
from pathlib import Path

from mkbus_gw1nz import checks, project

TEMPLATES = Path(project.__file__).with_name("templates")


class ParseTest(unittest.TestCase):
    def test_yosys_messages(self):
        lines = ["rtl/a.v:3: Warning: Identifier `\\enabel' is implicitly declared.",
                 "rtl/a.v:7: ERROR: syntax error, unexpected ';'",
                 "ERROR: Module `\\foo' referenced in module `\\top' in cell `\\u' is not part of the design.",
                 "rtl/a.v:7: ERROR: syntax error, unexpected ';'"]          # Yosys repeats the error
        m = checks.parse_yosys(lines)
        self.assertEqual(len(m), 3)
        self.assertEqual(m[0], dict(file="rtl/a.v", line=3, kind="warning", text="Identifier `enabel` is implicitly declared."))
        self.assertEqual((m[1]["kind"], m[1]["line"]), ("error", 7))
        self.assertIsNone(m[2]["file"])
        self.assertIn("`foo`", m[2]["text"])

    def test_iverilog_and_verilator_patterns(self):
        m = checks._IVERILOG.match("sim/tb.v:8: error: Unknown module type: topx")
        self.assertEqual((m["file"], m["line"], m["kind"]), ("sim/tb.v", "8", "error"))
        self.assertIsNone(checks._IVERILOG.match("sim/tb.v:29: syntax error")["kind"])     # counted as an error
        m = checks._VERILATOR.match("%Warning-WIDTHTRUNC: rtl/top.v:31:23: Operator ASSIGN expects 5 bits")
        self.assertEqual((m["kind"], m["code"], m["file"], m["line"]), ("Warning", "WIDTHTRUNC", "rtl/top.v", "31"))


def yosys_available():
    import importlib.util
    return importlib.util.find_spec("yowasp_yosys") is not None or shutil.which("yosys") is not None


@unittest.skipUnless(yosys_available(), "Yosys not installed")
class CheckerTest(unittest.TestCase):
    def test_incremental_check(self):
        from mkbus_gw1nz.toolchain import Toolchain
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(TEMPLATES / "blinky", d, dirs_exist_ok=True)
            p, tc, c = project.load(d), Toolchain(), checks.Checker()
            r = c.run(p, tc)
            self.assertEqual(r["errors"], 0, r)
            self.assertEqual(r["bits"], {"clk": "input", "rst_n": "input", "led": "output"})
            (Path(d) / "rtl" / "bad.v").write_text("module bad(input a); assign = ; endmodule\n")
            p = project.load(d)
            self.assertNotEqual(c.signature, c.signature_of(p))         # a new file changes the signature
            r = c.run(p, tc)
            bad = [f for f in r["files"] if f["file"] == "rtl/bad.v"][0]
            self.assertFalse(bad["ok"])
            self.assertEqual(bad["messages"][0]["line"], 1)
            self.assertTrue(r["elab"]["skipped"])
            (Path(d) / "rtl" / "bad.v").write_text("module bad(input a); missing m(.a(a)); endmodule\n")
            top = Path(d) / "rtl" / "top.v"                             # modules are checked when used
            top.write_text(top.read_text().replace("endmodule", "    bad u_bad(.a(clk));\nendmodule"))
            r = c.run(project.load(d), tc)
            self.assertTrue(any("`missing`" in m["text"] for m in r["elab"]["messages"]), r["elab"])

    def test_sources_outside_the_project(self):
        """A source in a sibling folder (here under /tmp, which YoWASP's Yosys only reaches by a relative path)."""
        from mkbus_gw1nz.toolchain import Toolchain
        with tempfile.TemporaryDirectory() as d:
            proj, common = Path(d) / "proj", Path(d) / "common"
            shutil.copytree(TEMPLATES / "blinky", proj)
            common.mkdir()
            (proj / "rtl" / "top.v").rename(common / "top.v")
            text = (proj / "project.toml").read_text().replace('sources = ["rtl/*.v"]', 'sources = ["%s/*.v"]' % common.as_posix())
            (proj / "project.toml").write_text(text)
            r = checks.Checker().run(project.load(proj), Toolchain())
            self.assertEqual(r["errors"], 0, r)
            self.assertEqual([f["file"] for f in r["files"] if f["role"] == "source"], ["../common/top.v"])
            self.assertEqual(r["bits"], {"clk": "input", "rst_n": "input", "led": "output"})


if __name__ == "__main__":
    unittest.main()
