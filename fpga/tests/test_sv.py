"""Tests of the SystemVerilog support (sv.py): reader choice, package order, Gowin primitive stubs, and a
real design with packages and imports checked, synthesized and drawn with the slang reader."""
import _env  # noqa: F401  (test settings: first import)
import shutil
import tempfile
import unittest
from pathlib import Path

from mkbus_gw1nz import checks, project, sv, views

from test_checks import yosys_available

PKG = """package types_pkg;
  localparam int LED_W = 4;
  localparam logic [1:0] MASK = 2'b10;
  typedef enum logic [1:0] {S_IDLE, S_RUN} state_e;
  typedef struct packed { logic run; logic beat; logic [1:0] mask; } led_t;
endpackage
"""
# file names sort before the package file: the reader must not depend on the order
CORE = """module blink_core
  import types_pkg::*;
(input logic clk, input logic rst_n, output led_t leds);
  state_e state;
  logic [7:0] cnt;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin cnt <= '0; state <= S_IDLE; end
    else begin cnt <= cnt + 1'b1; if (&cnt) state <= (state == S_IDLE) ? S_RUN : S_IDLE; end
  always_comb begin
    leds = '0;
    leds.run = (state == S_RUN);
    leds.beat = cnt[7];
    leds.mask = types_pkg::MASK;
  end
endmodule
"""
TOP = """import types_pkg::*;
module top (input logic clk, input logic btn_n, output logic [LED_W-1:0] led, output logic pll_lock);
  logic fast_clk;
  rPLL #(.FCLKIN("24.576"), .IDIV_SEL(0), .FBDIV_SEL(1), .ODIV_SEL(16)) u_pll (
    .CLKIN(clk), .CLKOUT(fast_clk), .LOCK(pll_lock), .RESET(1'b0), .RESET_P(1'b0), .CLKFB(1'b0),
    .FBDSEL(6'b0), .IDSEL(6'b0), .ODSEL(6'b0), .PSDA(4'b0), .DUTYDA(4'b0), .FDLY(4'b0));
  led_t leds;
  blink_core u_core (.clk(fast_clk), .rst_n(btn_n), .leds(leds));
  assign led = leds;
endmodule
"""


def sv_project(d: Path, reader: str | None = None) -> Path:
    (d / "rtl").mkdir()
    (d / "rtl" / "a_core.sv").write_text(CORE)
    (d / "rtl" / "a_top.sv").write_text(TOP)
    (d / "rtl" / "types_pkg.sv").write_text(PKG)
    extra = 'reader = "%s"\n' % reader if reader else ""
    (d / "project.toml").write_text('[project]\nname = "svt"\ntop = "top"\nsources = ["rtl/*.sv"]\n%s\n[pins]\n' % extra)
    return d


class OrderTest(unittest.TestCase):
    def test_packages_first_in_dependency_order(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            files = {"a_top.sv": "import b_pkg::*;\nmodule top; endmodule\n",
                     "b_pkg.sv": "package b_pkg;\n  localparam int W = a_pkg::W + 1;\nendpackage\n",
                     "a_pkg.sv": "// package c_pkg; (a comment, not a package)\npackage a_pkg;\n  localparam int W = 2;\nendpackage\n",
                     "c.v": "module c; endmodule\n"}
            for n, t in files.items():
                (d / n).write_text(t)
            order = [f.name for f in sv.package_order([d / n for n in ("a_top.sv", "b_pkg.sv", "c.v", "a_pkg.sv")])]
            self.assertEqual(order, ["a_pkg.sv", "b_pkg.sv", "a_top.sv", "c.v"])
            plain = [d / "c.v", d / "a_top.sv"]
            self.assertEqual(sv.package_order(plain), plain)            # no package: unchanged

    def test_reader_choice_and_project_option(self):
        with tempfile.TemporaryDirectory() as d:
            p = project.load(sv_project(Path(d)))
            self.assertEqual((p.reader, sv.reader(p)), ("auto", "slang"))
            self.assertEqual([f.name for f in p.sources][0], "types_pkg.sv")     # packages first
            self.assertNotIn("reader", project.dumps(p.raw))                     # auto: not written
            data = dict(p.raw, project=dict(p.raw["project"], reader="yosys"))
            p = project.save(p.root, data)
            self.assertEqual(sv.reader(p), "yosys")
            self.assertIn('reader = "yosys"', (p.root / "project.toml").read_text())
            with self.assertRaises(project.ProjectError):
                project.save(p.root, dict(p.raw, project=dict(p.raw["project"], reader="verific")))
            self.assertEqual(project.load(p.root).reader, "yosys")              # the last valid file is kept
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(Path(project.__file__).with_name("templates") / "blinky", d, dirs_exist_ok=True)
            self.assertEqual(sv.reader(project.load(d)), "yosys")              # Verilog projects keep read_verilog

    def test_slang_module_names(self):
        self.assertEqual(views.display_name("uart_tx$top.u_core.u_tx"), "uart_tx (u_core.u_tx)")
        self.assertEqual(views.display_name("blink_core$top.u_core"), "blink_core (u_core)")
        self.assertEqual(views.display_name("top"), "top")


@unittest.skipUnless(yosys_available(), "Yosys not installed")
class SlangTest(unittest.TestCase):
    def test_primitive_stubs(self):
        from mkbus_gw1nz.toolchain import Toolchain
        with tempfile.TemporaryDirectory() as d:
            stubs = sv.primitive_stubs(Toolchain(), Path(d))
            text = stubs.read_text()
            rpll = text[text.index("module rPLL"):]
            rpll = rpll[:rpll.index("endmodule")]
            self.assertIn("parameter FCLKIN", rpll)
            self.assertIn("output CLKOUT;", rpll)
            self.assertNotIn("always", text)
            self.assertEqual(text.count("(* blackbox *)"), text.count("\nmodule "))

    def test_packages_and_imports(self):
        """The design the built-in reader rejects (import in a module header, package types, package file read
        last) checks, synthesizes with the rPLL kept as a primitive, and is drawn with its hierarchy."""
        from mkbus_gw1nz import flow
        from mkbus_gw1nz.toolchain import Toolchain
        tc = Toolchain()
        with tempfile.TemporaryDirectory() as d:
            p = project.load(sv_project(Path(d)))
            c = checks.Checker()
            r = c.run(p, tc)
            self.assertEqual(r["errors"], 0, r)
            self.assertEqual(r["warnings"], 0, r)                    # (unconnected rPLL outputs are normal)
            self.assertTrue(r["elab"]["ok"], r)
            self.assertEqual(r["bits"], dict({"clk": "input", "btn_n": "input", "pll_lock": "output"},
                                             **{"led[%d]" % i: "output" for i in range(4)}))
            net = flow.synth(p, tc, log=lambda l: None)
            import json
            cells = json.loads(net.read_text())["modules"]["top"]["cells"].values()
            pll = [c_ for c_ in cells if c_["type"] == "rPLL"]
            self.assertEqual(len(pll), 1)
            self.assertEqual(pll[0]["parameters"]["FCLKIN"].strip(), "24.576")
            sch = views.schematic(p, tc)
            self.assertEqual(sch["children"]["top"], ["blink_core (u_core)"])
            # a semantic error is reported in its file, the other files stay clean
            core = Path(d) / "rtl" / "a_core.sv"
            core.write_text(core.read_text().replace("leds.beat = cnt[7];", "leds.beat = cnt[7] ^ nosuch;"))
            r = c.run(project.load(d), tc)
            bad = {f["file"]: f for f in r["files"]}
            self.assertFalse(bad["rtl/a_core.sv"]["ok"], r["files"])
            self.assertEqual(bad["rtl/a_core.sv"]["messages"][0]["line"], 12)
            self.assertIn("nosuch", bad["rtl/a_core.sv"]["messages"][0]["text"])
            self.assertTrue(bad["rtl/types_pkg.sv"]["ok"] and bad["rtl/a_top.sv"]["ok"])
            self.assertTrue(r["elab"]["skipped"])

    def test_builtin_reader_still_available(self):
        from mkbus_gw1nz.toolchain import Toolchain
        with tempfile.TemporaryDirectory() as d:
            p = project.load(sv_project(Path(d), reader="yosys"))
            r = checks.Checker().run(p, Toolchain())
            self.assertGreater(r["errors"], 0)                       # the built-in reader cannot read this design

    def test_flattened_clock_nets(self):
        """slang puts $buf cells on sub-module ports: after flattening, a sub-module's clk is the top clk net
        (else the Constraints page reports it as an unconstrained clock)."""
        from mkbus_gw1nz.toolchain import Toolchain
        with tempfile.TemporaryDirectory() as d:
            shutil.copytree(Path(project.__file__).with_name("templates") / "uart_hello", d, dirs_exist_ok=True)
            toml = Path(d) / "project.toml"
            toml.write_text(toml.read_text().replace("[project]", '[project]\nreader = "slang"', 1))
            from mkbus_gw1nz import flow
            from mkbus_gw1nz.board import Board
            p = project.load(d)
            r = checks.Checker().run(p, Toolchain())
            self.assertEqual(r["errors"], 0, r)
            an = flow.timing_constraints(p, Board(), p.build_dir / "elab.json", log=lambda l: None)
            self.assertEqual([n.text for n in an.notes if n.kind in ("error", "warning")], [])


if __name__ == "__main__":
    unittest.main()
