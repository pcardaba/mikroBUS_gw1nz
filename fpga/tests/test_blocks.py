"""Tests of the Blocks / Memory generators (Yosys and Icarus Verilog parts run when installed)."""
import _env  # noqa: F401  (test settings: first import)
import importlib.util
import itertools
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from mkbus_gw1nz import blockdocs, blocks, constraints, flow, project
from mkbus_gw1nz.board import Board
from mkbus_gw1nz.toolchain import Toolchain

HAVE_YOSYS = bool(importlib.util.find_spec("yowasp_yosys") or shutil.which("yosys"))


def module_ports(text):
    return re.findall(r"^\s*(?:input|output)\s+(?:wire|reg)\s+(?:\[[^\]]+\]\s+)?(\w+)", text, re.M)


class MemoryTest(unittest.TestCase):
    def test_header_round_trip_and_instance(self):
        g = blocks.memory(dict(name="buf", kind="sdp", depth=512, width=32, two_clocks=True, init=True))
        kind, params = blocks.parse_header(g["module"])
        self.assertEqual((kind, params["depth"], params["width"]), ("memory", 512, 32))
        self.assertEqual(sorted(g["files"]), ["mem/buf.hex", "rtl/buf.v"])
        self.assertEqual(len(g["files"]["mem/buf.hex"].split()), 512)
        inst_ports = re.findall(r"\.(\w+)\s*\(", g["instance"])
        self.assertEqual(inst_ports, module_ports(g["module"]))
        self.assertIn("no_rw_check", g["module"])                       # default: undefined collision, no extra logic

    def test_validation(self):
        with self.assertRaises(Exception):
            blocks.memory(dict(name="1bad"))
        with self.assertRaises(Exception):
            blocks.memory(dict(name="x", kind="tdp", write_mode="read_first"))   # not supported by the DP block
        with self.assertRaises(Exception):
            blocks.memory(dict(name="x", depth=1))

    @unittest.skipUnless(shutil.which("iverilog") or Toolchain().find("iverilog"), "Icarus Verilog not installed")
    def test_all_variants_compile(self):
        iv = Toolchain().find("iverilog")
        with tempfile.TemporaryDirectory() as d:
            n = 0
            for kind, impl, ar, oreg, two, en in itertools.product(["sp", "sdp", "tdp", "rom"], ["auto", "lut"], [0, 1], [0, 1], [0, 1], [0, 1]):
                g = blocks.memory(dict(name="m%d" % n, kind=kind, depth=32, width=8, impl=impl, async_read=ar, out_reg=oreg,
                                       two_clocks=two, enable=en))
                f = Path(d) / ("m%d.v" % n)
                f.write_text(g["module"])
                r = subprocess.run([iv, "-g2012", "-t", "null", str(f)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, (kind, impl, ar, oreg, two, en, r.stderr))
                n += 1

    @unittest.skipUnless(HAVE_YOSYS, "Yosys not installed")
    def test_estimates(self):
        tc = Toolchain()
        for params, bsram, lutram in [(dict(kind="sp", depth=1024, width=16), 1, 0),
                                      (dict(kind="sdp", depth=4096, width=16), 4, 0),
                                      (dict(kind="tdp", depth=1024, width=8), 1, 0),
                                      (dict(kind="sdp", depth=16, width=8, impl="lut", async_read=True), 0, 2)]:
            g = blocks.memory(dict(params, name="m"))
            e = blocks.estimate(g["module"], "m", tc)
            self.assertEqual((e["bsram"], e["lutram"], e["luts"]), (bsram, lutram, 0), params)


class HardBlocksTest(unittest.TestCase):
    def test_oscillator(self):
        g = blocks.oscillator(dict(name="osc", mhz=26))
        self.assertIn("FREQ_DIV(10)", g["module"])                       # 250 / 10 = 25 MHz, nearest to 26
        self.assertIn("`ifdef SYNTHESIS", g["module"])
        self.assertEqual(len(blocks.osc_options()), 64)

    @unittest.skipUnless(HAVE_YOSYS, "Yosys not installed")
    def test_templates_and_pll(self):
        tc = Toolchain()
        for b in blocks.CATALOGUE:
            if b["kind"] == "template":
                t = blocks.template(b["prim"], tc)
                self.assertIn(b["prim"], t)
        self.assertNotIn("IDLE", blocks.template("FLASH64KZ", tc))       # model-internal parameter hidden
        g = blocks.pll(dict(name="pll", mhz=98.304), tc, 24.576)
        self.assertIn(".FBDIV_SEL(3)", g["module"])
        self.assertIn("98.304 MHz achieved", g["info"])


PLL_TB = """`timescale 1ns / 1ps
module tb;
    reg clk = 1'b0;
    always #20.345 clk = ~clk;                       // 24.576 MHz
    reg rst = 1'b0, pd = 1'b0;
    wire co, cp, cd, cd3, lk;
    pll u (.clock_in(clk), .reset(rst), .power_down(pd), .clock_out(co), .clock_phase(cp), .clock_div(cd),
           .clock_div3(cd3), .locked(lk));
    realtime last_co = 0, p_co = 0, rise_cp = 0, d_cp = 0, h_cp = 0, last_cd = 0, p_cd = 0, last_cd3 = 0, p_cd3 = 0;
    always @(posedge co) begin if (last_co > 0) p_co = $realtime - last_co; last_co = $realtime; end
    always @(posedge cp) begin rise_cp = $realtime; d_cp = $realtime - last_co; end
    always @(negedge cp) h_cp = $realtime - rise_cp;
    always @(posedge cd) begin if (last_cd > 0) p_cd = $realtime - last_cd; last_cd = $realtime; end
    always @(posedge cd3) begin if (last_cd3 > 0) p_cd3 = $realtime - last_cd3; last_cd3 = $realtime; end
    initial begin
        wait (lk);
        #3000;
        $display("RESULT %f %f %f %f %f", p_co, d_cp, h_cp, p_cd, p_cd3);
        pd = 1'b1;
        #200;
        $display("STOPPED %b %b %b", lk, co, cd);
        $finish;
    end
endmodule
"""


class PllTest(unittest.TestCase):
    """The PLL wrapper with every option: ports, simulation model, and a real build."""
    ALL = dict(name="pll", mhz=98.304, outp=True, phase=4, duty=4, outd=True, sdiv=8, outd3=True, reset=True, power_down=True)

    @unittest.skipUnless(HAVE_YOSYS, "Yosys not installed")
    def test_variants(self):
        tc = Toolchain()
        iv = Toolchain().find("iverilog")
        with tempfile.TemporaryDirectory() as d:
            for i, opts in enumerate([{}, dict(lock=False), self.ALL, dict(self.ALL, dyn_phase=True, dyn_div=True, d_src="CLKOUTP"),
                                      dict(outd=True, sdiv=128, d_src="CLKOUTP", outd3=True, d3_src="CLKOUTP")]):
                g = blocks.pll(dict(opts, name="p%d" % i), tc, 24.576)
                self.assertEqual(re.findall(r"\.(\w+)\s*\(", g["instance"]), module_ports(g["module"]), opts)
                kind, params = blocks.parse_header(g["module"])
                self.assertEqual(blocks.pll(params, tc, 24.576)["module"], g["module"])      # edit again: same module
                if iv:
                    f = Path(d) / ("p%d.v" % i)
                    f.write_text(g["module"])
                    r = subprocess.run([iv, "-g2012", "-t", "null", str(f)], capture_output=True, text=True)
                    self.assertEqual(r.returncode, 0, (opts, r.stderr))
        with self.assertRaises(Exception):
            blocks.pll(dict(dyn_phase=True), tc, 24.576)            # dynamic phase needs CLKOUTP
        with self.assertRaises(Exception):
            blocks.pll(dict(outd=True, sdiv=7), tc, 24.576)         # odd divider

    @unittest.skipUnless(HAVE_YOSYS and (shutil.which("iverilog") or Toolchain().find("iverilog")), "Yosys / Icarus Verilog not installed")
    def test_simulation_model(self):
        tc = Toolchain()
        g = blocks.pll(self.ALL, tc, 24.576)
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "pll.v").write_text(g["module"])
            (Path(d) / "tb.v").write_text(PLL_TB)
            iv, vvp = tc.find("iverilog"), tc.find("vvp")
            # the toolchain's environment, as the flow uses it (on Windows vvp needs it to find its libraries)
            r = subprocess.run([iv, "-g2012", "-o", "sim", "tb.v", "pll.v"], cwd=d, capture_output=True, text=True, env=tc.env())
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run([vvp, "-n", "sim"], cwd=d, capture_output=True, text=True, env=tc.env())
            out = r.stdout
            self.assertIn("RESULT", out, "vvp exit %s\nstdout: %s\nstderr: %s" % (r.returncode, r.stdout, r.stderr))
        period = 1000 / 98.304
        res = [float(x) for x in re.search(r"RESULT (.*)", out)[1].split()]
        for got, want in zip(res, [period, period * 4 / 16, period * 4 / 16, period * 8, period * 3]):
            self.assertAlmostEqual(got, want, delta=0.01, msg=out)
        self.assertIn("STOPPED 0 0 0", out)

    @unittest.skipUnless(HAVE_YOSYS, "Yosys not installed")
    def test_every_option_builds(self):
        tc = Toolchain()
        g = blocks.pll(dict(self.ALL, dyn_phase=True, dyn_div=True), tc, 24.576)
        top = """module top(input clk, input rst_n, output a, output b, output c, output e, output f);
    reg [23:0] n = 0;
    always @(posedge clk) n <= n + 1;
    pll u (.clock_in(clk), .reset(~rst_n), .power_down(1'b0), .idiv_sel(6'd0), .fbdiv_sel(6'd3), .odsel(6'b111100),
           .phase(n[3:0]), .duty(n[7:4]), .fine_delay(n[11:8]), .clock_out(a), .clock_phase(b), .clock_div(c),
           .clock_div3(e), .locked(f));
endmodule
"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "rtl").mkdir()
            (Path(d) / "rtl" / "pll.v").write_text(g["module"])
            (Path(d) / "rtl" / "top.v").write_text(top)
            (Path(d) / "project.toml").write_text('[project]\nname = "t"\ntop = "top"\nsources = ["rtl/*.v"]\n'
                                                  '[pins]\nclk = "CLK"\nrst_n = "RESET"\na = "J4.1"\nb = "J4.2"\nc = "J4.3"\n'
                                                  'e = "J4.4"\nf = "J4.5"\n')
            res = flow.build(project.load(d), Board(), tc, log=lambda _l: None)
            self.assertTrue(res.bitstream.exists())


class DocsTest(unittest.TestCase):
    def test_every_block_documented(self):
        for b in blocks.CATALOGUE:
            d = blockdocs.DOCS.get(b["id"])
            self.assertTrue(d and d["what"] and d["links"], b["id"])
            for label, url in d["links"]:
                self.assertTrue(url.startswith("https://cdn.gowinsemi.com.cn/") and ".pdf" in url, url)

    def test_every_pin_has_timing(self):
        for bid, d in blockdocs.DOCS.items():
            rows = [n for n, _, _ in d.get("pins", [])]
            self.assertEqual(set(d.get("timing", {})), set(rows), bid)
            if rows:
                self.assertTrue(d.get("rules"), bid)
            clocks = {n for n, (k, _, _) in d.get("timing", {}).items() if k == "clock"}
            for n, (kind, clk, note) in d.get("timing", {}).items():
                self.assertIn(kind, blockdocs.TIMING_KINDS, (bid, n))
                self.assertTrue(note, (bid, n))
                if kind == "sync":
                    self.assertIn(clk, clocks, (bid, n))                  # "sync to X": X is a clock pin of the block

    @unittest.skipUnless(HAVE_YOSYS, "Yosys not installed")
    def test_every_port_documented(self):
        tc = Toolchain()
        prims = {b["id"]: b.get("prim") for b in blocks.CATALOGUE}
        prims.update(pll="rPLL", osc="OSCZ", memory=None)
        for bid, prim in prims.items():
            if prim:
                ports = {p["name"] for p in blocks.primitive(prim, tc)["ports"]}
                self.assertEqual(set(blockdocs.pin_names(blockdocs.DOCS[bid])), ports, bid)

    def test_board_pins(self):
        d = blocks.doc("OSER4", Board())
        self.assertTrue(any(p.startswith("SCK ") for p in d["board_pins"]))
        self.assertIn("IOT10A (IOT10A)", d["board_pins_not"])
        self.assertIn("PWM (IOR6C)", blocks.doc("IDDR", Board())["board_pins_not"])


class IologicPinTest(unittest.TestCase):
    """Pins without I/O logic are reported at the pin check, before nextpnr's cryptic error."""
    @staticmethod
    def netlist(cell, pad_port):
        return {"modules": {"top": {"ports": {"q": {"direction": "output", "bits": [4]}},
                                    "cells": {"u": {"type": cell, "connections": {pad_port: [9]}},
                                              "b": {"type": "OBUF", "connections": {"I": [9], "O": [4]}}}}}}

    def check(self, cell, pad, pin):
        res = constraints.check(Board(), {"q": pin}, {"q": "output"})
        constraints.check_iologic(Board(), res, self.netlist(cell, pad), "top")
        return res.errors

    def test_pin_features(self):
        pins = {p.name: p for p in Board().pins}
        f = constraints.io_features
        self.assertEqual({k: v[0] for k, v in f(pins["SCK"]).items()}, dict(gclk=True, pll=False, ddr_in=True, ddr_out=True, ser=True))
        self.assertFalse(any(v[0] for k, v in f(pins["PWM"]).items() if k != "gclk"))
        self.assertEqual([f(pins["IOT10A"])[k][0] for k in ("ddr_out", "ser")], [True, False])
        self.assertEqual([f(pins["CLK"])[k][0] for k in ("pll", "ddr_in", "ddr_out")], [True, True, False])
        self.assertEqual(set(f(pins["SCK"])), set(constraints.FEATURES))
        self.assertEqual(blocks.doc("OSER4", Board())["board_count"], 17)       # 19 outputs with I/O logic - IOT10A/B
        self.assertEqual(blocks.doc("IDDR", Board())["board_count"], 21)        # + CLK and RESET (input only)

    def test_rules(self):
        self.assertTrue(self.check("ODDR", "Q0", "PWM"))          # IOR6C: no I/O logic
        self.assertFalse(self.check("ODDR", "Q0", "IOT10A"))
        self.assertTrue(self.check("OSER4", "Q0", "IOT10A"))      # serializer clock does not route there
        self.assertFalse(self.check("OSER4", "Q0", "SCK"))


if __name__ == "__main__":
    unittest.main()
