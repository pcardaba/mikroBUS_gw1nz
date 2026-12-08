"""Ports without a pin, with the real open-source tools (core install): outputs left out of [pins] are not
connected, inputs given { tie = 0/1 } are fixed.  Both ways of doing it are proved against a reference
design written by hand: the Yosys commands of the open-source flow (equivalence proof) and the generated
top level of the Gowin flow (bounded proof, 40 clock cycles from the initial state).

Run:  python -m unittest discover fpga/tests
"""
import _env  # noqa: F401  (test settings: first import)
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from mkbus_gw1nz import constraints, flow, project
from mkbus_gw1nz.board import Board
from mkbus_gw1nz.toolchain import Toolchain

# sel is ascending ([0:3]), q has an offset ([7:4]) and two scattered bits on pins
TOP = """module top (
    input  wire clk,
    input  wire rst_n,
    input  wire [0:3] sel,
    output wire [7:4] q,
    output wire dbg,
    output wire led
);
    reg [23:0] count = 0;
    always @(posedge clk) if (!rst_n) count <= 0; else count <= count + 1'b1;
    assign led = count[23];
    assign dbg = ^count;
    assign q = {count[20], count[19] ^ sel[3], count[18] & sel[1], count[17] | sel[0] | sel[2]};
endmodule
"""

PINS = {"clk": "CLK", "rst_n": {"tie": 1}, "sel": ["J4.1", {"tie": 0}, {"tie": 1}, {"tie": 0}],
        "q[4]": "J4.2", "q[6]": {"pin": "J4.3", "drive": 12}, "led": "J4.4"}

# what the design is with those pins: reset inactive, sel = {0, 1, 0} on bits 1..3, q[5] q[7] dbg gone
REF = r"""module ref (input wire clk, input wire \sel[0] , output wire \q[4] , output wire \q[6] , output wire led);
    reg [23:0] count = 0;
    always @(posedge clk) count <= count + 1'b1;
    assign led = count[23];
    assign \q[6]  = count[19];
    assign \q[4]  = count[17] | \sel[0]  | 1'b1;
endmodule
"""


class UnconnectedBuildTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="mkbus_nc_"))
        root = cls.tmp / "nc"
        (root / "rtl").mkdir(parents=True)
        (root / "rtl" / "top.v").write_text(TOP)
        (root / "ref.v").write_text(REF)
        cls.p = project.save(root, dict(project=dict(name="nc", top="top", sources=["rtl/*.v"]), pins=PINS))
        cls.tc = Toolchain(flow="oss")
        cls.elab = flow.elaborate(cls.p, cls.tc, log=lambda l: None)
        cls.res = constraints.check(Board(), cls.p.pins, constraints.port_bits(cls.elab, "top"))

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def yosys(self, script: str) -> list[str]:
        lines = []
        flow.run(self.tc.yosys() + ["-p", script], self.p.root, self.p.build_dir / "proof.log", self.tc.env(), lines.append)
        return lines

    def test_pin_map(self):
        self.assertEqual(self.res.errors, [])
        self.assertEqual(self.res.unconnected, ["q[5]", "q[7]", "dbg"])
        self.assertEqual([(t.bit, t.value) for t in self.res.ties], [("rst_n", 1), ("sel[1]", 0), ("sel[2]", 1), ("sel[3]", 0)])

    def test_build(self):
        lines = []
        res = flow.build(self.p, Board(), self.tc, log=lines.append)
        self.assertTrue(res.ok)
        log = "\n".join(lines)
        self.assertIn("q[5], q[7], dbg without a pin: not connected", log)
        self.assertIn("rst_n        input  -> tied to 1", log)
        net = json.loads((self.p.build_dir / "synth.json").read_text())
        self.assertEqual(constraints.port_bits(net, "top"),
                         {"clk": "input", "sel[0]": "input", "q[4]": "output", "q[6]": "output", "led": "output"})
        self.assertNotIn("offset", net["modules"]["top"]["ports"]["q[6]"])      # else nextpnr calls it q[6][6]
        cst = (self.p.build_dir / "nc.cst").read_text()
        self.assertIn('IO_PORT "q[6]" IO_TYPE=LVCMOS33 PULL_MODE=UP DRIVE=12;', cst)
        self.assertTrue(self.p.bitstream.exists())
        # an input left out stops the build before synthesis
        bad = project.save(self.p.root, dict(self.p.raw, pins={k: v for k, v in PINS.items() if k != "rst_n"}))
        with self.assertRaises(flow.FlowError):
            flow.build(bad, Board(), self.tc, log=lambda l: None)
        project.save(self.p.root, dict(self.p.raw, pins=PINS))

    def test_open_source_trim_is_equivalent(self):
        trim = "; ".join(constraints.yosys_trim(self.res, self.elab, "top"))
        out = self.yosys("read_verilog rtl/top.v; hierarchy -top top; proc; %s; rename top dut; read_verilog ref.v; proc; "
                         "opt_clean; equiv_make dut ref eq; hierarchy -top eq; equiv_simple -seq 5; equiv_induct; "
                         "equiv_status -assert" % trim)
        self.assertTrue(any("Equivalence successfully proven" in l for l in out), "\n".join(out[-20:]))

    def test_gowin_wrapper_is_equivalent(self):
        wrapper = self.p.build_dir / "wrapper_proof.v"
        wrapper.parent.mkdir(parents=True, exist_ok=True)
        good = constraints.wrapper_verilog(self.res, constraints.port_ranges(self.elab, "top"), "top")
        bad = good.replace("assign mkbus_sel[2] = 1'b1;", "assign mkbus_sel[2] = 1'b0;")
        self.assertNotEqual(good, bad)
        for text, ok in ((good, True), (bad, False)):                  # the proof does catch a wrong tie
            wrapper.write_text(text)
            out = self.yosys("read_verilog rtl/top.v %s; hierarchy -top mkbus_wrapper; proc; flatten; "
                             "splitnets -ports mkbus_wrapper/w:sel; opt_clean; rename mkbus_wrapper dut; read_verilog ref.v; "
                             "proc; opt_clean; miter -equiv -flatten -make_assert dut ref miter; hierarchy -top miter; "
                             "sat -seq 40 -set-init-zero -prove-asserts" % self.p.rel(wrapper))
            self.assertEqual(any("SUCCESS!" in l for l in out), ok, "\n".join(out[-20:]))


if __name__ == "__main__":
    unittest.main()
