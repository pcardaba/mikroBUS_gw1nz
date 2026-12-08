"""Tests of the Gowin EDA flow: report readers, the SDC file written for Gowin, VHDL ports, the setup
script, and a whole build with a stand-in for gw_sh (Gowin EDA itself is not needed).

With the real tools:  MKBUS_TEST_GOWIN=<setup script or folder> python -m unittest discover -s fpga/tests
"""
import _env  # noqa: F401  (test settings: first import)
import os
import shutil
import stat
import tempfile
import unittest
from pathlib import Path

from mkbus_gw1nz import checks, constraints, flow, gowin, ipcores, project, timing, vhdl
from mkbus_gw1nz.board import Board
from mkbus_gw1nz.cli import TEMPLATES, new_project
from mkbus_gw1nz.toolchain import Toolchain, ToolError

DATA = Path(__file__).with_name("data")
REAL = os.environ.get("MKBUS_TEST_GOWIN", "")

NET = {"modules": {"top": {
    "ports": {"clk": {"direction": "input", "bits": [2]}, "data": {"direction": "input", "bits": [3, 4, 5, 6]},
              "q": {"direction": "output", "bits": [7]}},
    "cells": {}, "netnames": {"clk": {"bits": [2]}, "data": {"bits": [3, 4, 5, 6]}, "q": {"bits": [7]}}}}}


class ReportsTest(unittest.TestCase):
    def test_pnr_report(self):
        r = gowin.parse_pnr_report((DATA / "gowin_pnr.rpt.txt").read_text())
        self.assertEqual(r["version"], "V1.9.11.03 Education")
        self.assertEqual(r["utilization"]["Logic"], (10, 1152))
        self.assertEqual(r["utilization"]["I/O Port"], (6, 41))
        self.assertEqual(r["detail"]["ALU"], 8)
        ports = {x["port"]: x for x in r["ports"]}
        self.assertEqual(sorted(ports), ["clk", "din", "dout", "extra", "led", "rst_n"])
        self.assertTrue(all(x["constrained"] for x in r["ports"]))
        self.assertEqual((ports["clk"]["direction"], ports["dout"]["direction"]), ("input", "output"))

    def test_timing_report(self):
        t = gowin.parse_timing_report((DATA / "gowin_timing.tr").read_text())
        self.assertEqual((t["setup_violated"], t["hold_violated"], t["endpoints"]), (1, 0, 16))
        self.assertEqual(t["fmax"]["clk"], (21.957, 24.576))
        self.assertEqual([c["name"] for c in t["clocks"]], ["clk", "u_osc/OSCOUT.default_clk"])     # Gowin's own clock of OSCZ
        self.assertAlmostEqual(t["hold_worst"], 0.778)
        fail, ok = t["paths"][0], t["paths"][1]
        self.assertAlmostEqual(fail["slack"], -4.854)
        self.assertAlmostEqual(fail["budget"] - fail["delay"], fail["slack"])       # the bar of the Timing page
        self.assertEqual([s["type"] for s in fail["steps"]], ["clk-to-q", "routing", "logic", "io"])
        self.assertAlmostEqual(fail["steps"][-1]["delay"], 39.0)                    # the output delay of the SDC file
        self.assertEqual((ok["from_clock"], ok["start"]["name"], ok["end"]["name"]), ("clk", "din_ibuf", "d_0_s0"))
        self.assertEqual(ok["steps"][0]["type"], "io")                              # starts with the input delay
        self.assertEqual(ok["steps"][-1]["type"], "setup")

    def test_messages_get_project_paths(self):
        with tempfile.TemporaryDirectory() as d:
            p = project.load(new_project(Path(d) / "x", "blinky"))
            root = p.root.resolve().as_posix()
            self.assertEqual(gowin._relative(p, 'Input rst_n is unused("%s/rtl/top.v":7)' % root), "Input rst_n is unused (rtl/top.v:7)")
            self.assertEqual(gowin._relative(p, '"%s/build/gowin/x.sdc":5 | \'syntax error\' near token \'a\'' % root),
                             "timing.sdc:5: 'syntax error' near token 'a'")


class SdcTest(unittest.TestCase):
    SDC = ("set P 10\n"
           "create_clock -name sys -period $P [get_ports clk]\n"
           "set_input_delay -clock sys -max 2 [get_ports data[*]]\n"
           "set_output_delay -clock sys 1 \\\n    [get_ports q]\n"
           "set_false_path -from [get_clocks sys] -to [get_pins {foo_s0/D}]\n"
           "set_load 3 [get_ports q]\n"
           "create_clock -name inner -period 5 [get_nets {clk_d}]\n")

    def test_names_with_bus_index(self):
        # data[3] is a bus bit, not a character class (the Constraints page writes [get_ports {data[3]}])
        self.assertTrue(timing.name_match("data[3]", "data[3]"))
        self.assertFalse(timing.name_match("data3", "data[3]"))
        self.assertTrue(timing.name_match("data[3]", "data[*]"))
        self.assertTrue(timing.name_match("u_a.clk", "u_?.c*"))
        an = timing.analyse("create_clock -period 10 [get_ports clk]\nset_input_delay -clock clk 1 [get_ports {data[3]}]",
                            timing.Design(NET, "top"))
        self.assertEqual(an.errors, [])
        self.assertEqual(an.io_delays[0].ports, ["data[3]"])

    def test_open_source_flow_keeps(self):
        an = timing.analyse(self.SDC, timing.Design(NET, "top"), flow="oss")
        kinds = {n.line: n.kind for n in an.notes}
        self.assertEqual((kinds[6], kinds[7]), ("kept", "kept"))
        self.assertEqual(kinds[8], "error")                 # clk_d: a net of Gowin's netlist, unknown to Yosys
        self.assertEqual(an.gowin, [])

    def test_gowin_flow_applies(self):
        an = timing.analyse(self.SDC, timing.Design(NET, "top"), ("clk", 24.576), flow="gowin")
        self.assertEqual(an.errors, [])
        kinds = [(n.line, n.kind) for n in an.notes]
        self.assertIn((6, "applied"), kinds)                # false path: Gowin applies it
        self.assertIn((7, "warning"), kinds)                # set_load: not a Gowin command
        self.assertIn((8, "warning"), kinds)                # a name of Gowin's netlist: cannot be checked here
        self.assertIn((8, "clock"), kinds)
        self.assertIn("checked by Gowin", next(n.text for n in an.notes if n.kind == "io"))
        text = an.gowin_sdc("t").splitlines()
        self.assertEqual(text[0], "")                                                       # "set P 10": replaced
        self.assertEqual(text[1], "create_clock -name sys -period 10 [get_ports {clk}]")    # same line as in the file
        self.assertEqual(text[2], "set_input_delay -clock sys -max 2 [get_ports {data[*]}]")
        self.assertEqual(text[3], "set_output_delay -clock sys 1 [get_ports {q}]")          # continuation joined
        self.assertEqual(text[5], "set_false_path -from [get_clocks {sys}] -to [get_pins {foo_s0/D}]")
        self.assertNotIn("set_load", "\n".join(text))
        self.assertNotIn("create_clock -name {clk}", "\n".join(text))                       # the file constrains the port

    def test_board_clock_added(self):
        for design in (timing.Design(NET, "top"), None):                                    # None: a design Yosys cannot read
            an = timing.analyse("", design, ("clk", 24.576), flow="gowin")
            self.assertIn("create_clock -name {clk} -period 40.690104 [get_ports {clk}]", an.gowin_sdc())
        an = timing.analyse("create_clock -period 40.69 [get_ports {clk}]", None, ("clk", 24.576), flow="gowin")
        self.assertEqual(an.gowin_sdc().count("create_clock"), 1)

    def test_generated_top_level_prefix(self):
        # ports without a pin: Gowin builds a generated top level, the design is its instance mkbus_user_top
        sdc = self.SDC + "set_input_delay -clock [get_clocks {u_pll/u_pll/CLKOUT.default_gen_clk}] 1 [get_ports {data[0]}]\n"
        an = timing.analyse(sdc, timing.Design(NET, "top"), ("clk", 24.576), flow="gowin", prefix=constraints.WRAP_INST + "/")
        text = an.gowin_sdc("t").splitlines()
        self.assertEqual(text[1], "create_clock -name sys -period 10 [get_ports {clk}]")                 # ports: same names
        self.assertEqual(text[5], "set_false_path -from [get_clocks {sys}] -to [get_pins {mkbus_user_top/foo_s0/D}]")
        self.assertEqual(text[7], "create_clock -name inner -period 5 [get_nets {mkbus_user_top/clk_d}]")
        self.assertEqual(text[8], "set_input_delay -clock [get_clocks {mkbus_user_top/u_pll/u_pll/CLKOUT.default_gen_clk}] 1 "
                                  "[get_ports {data[0]}]")                                              # a clock Gowin derives

    def test_unknown_clock_is_a_warning_for_gowin(self):
        sdc = "set_input_delay -clock [get_clocks {u_pll/u_pll/CLKOUT.default_gen_clk}] 1 [get_ports {data[0]}]"
        self.assertEqual(len(timing.analyse(sdc, timing.Design(NET, "top"), flow="oss").errors), 1)
        an = timing.analyse(sdc, timing.Design(NET, "top"), flow="gowin")
        self.assertEqual((len(an.errors), len(an.warnings), len(an.gowin)), (0, 1, 1))


class VhdlTest(unittest.TestCase):
    SRC = """library ieee; use ieee.std_logic_1164.all;
        -- entity commented is port (x : in bit); end;
        entity Top is
            generic (N : integer := 8);
            port (clk, rst_n : in std_logic;        -- two names
                  leds : out std_logic_vector(1 downto 0);
                  bus_io : inout ieee.std_logic_1164.std_logic_vector(0 to 2) := (others => 'Z');
                  tick : buffer std_logic);
        end entity Top;
        architecture rtl of Top is begin end;
        entity wide is port (d : in std_logic_vector(N-1 downto 0)); end wide;"""

    def test_ports(self):
        self.assertEqual(vhdl.entities(self.SRC), ["Top", "wide"])
        self.assertEqual(vhdl.ports(self.SRC, "top"), {
            "clk": "input", "rst_n": "input", "leds[0]": "output", "leds[1]": "output",
            "bus_io[0]": "inout", "bus_io[1]": "inout", "bus_io[2]": "inout", "tick": "output"})
        self.assertIsNone(vhdl.ports(self.SRC, "wide"))             # range from a generic: unknown
        self.assertIsNone(vhdl.ports(self.SRC, "nothere"))


class ProjectTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mkbus_gw_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.root = new_project(self.tmp / "p", "blinky")

    def test_vhdl_and_gowin_files(self):
        toml = (self.root / "project.toml").read_text() + '\n[gowin]\nfiles = ["extra.cst"]\noptions = { place_option = 2, vhdl_std = "vhd2008" }\n'
        (self.root / "project.toml").write_text(toml.replace('sources = ["rtl/*.v"]', 'sources = ["rtl/*.v", "rtl/*.vhd"]'))
        (self.root / "rtl" / "sub.vhd").write_text("entity sub is port (a : in bit); end;")
        (self.root / "extra.cst").write_text("// more\n")
        p = project.load(self.root)
        self.assertEqual([f.name for f in p.sources], ["top.v"])                 # what the open-source tools read
        self.assertEqual([f.name for f in p.vhdl], ["sub.vhd"])
        self.assertEqual([f.name for f in p.gowin_files], ["extra.cst"])
        self.assertEqual(p.gowin_options, {"place_option": 2, "vhdl_std": "vhd2008"})
        self.assertEqual(p.problems, [])
        again = project.save(self.root, p.raw)                                   # the cockpit keeps the section
        self.assertEqual(again.gowin_options, p.gowin_options)
        self.assertEqual([f.name for f in again.gowin_files], ["extra.cst"])
        # open-source flow: a clear refusal, and an error on the file in the live check
        with self.assertRaises(flow.FlowError) as cm:
            flow.build(p, Board(), Toolchain(flow="oss"), log=lambda l: None)
        self.assertIn("VHDL", str(cm.exception))
        tcl = gowin.script(p, Board(), p.build_dir / "gowin" / "p.cst", p.build_dir / "gowin" / "p.sdc")
        self.assertIn("sub.vhd}", tcl)
        self.assertNotIn("extra.cst}", tcl)                                      # merged into the generated .cst
        self.assertIn("set_option -place_option {2}", tcl)
        self.assertIn("set_option -vhdl_std {vhd2008}", tcl)
        self.assertIn("set_option -use_mspi_as_gpio {1}", tcl)                   # as the open-source flow does
        self.assertIn("set_option -verilog_std {v2001}", tcl)

    def test_bad_project_files_give_errors_not_tracebacks(self):
        toml = self.root / "project.toml"
        good = toml.read_text()
        for bad in ('sources = 5', 'sources = ["rtl/*.v"]\n[gowin]\noptions = 3', 'sources = ["rtl/*.v"]\n[gowin]\nsdc = "x"',
                    'sources = ["rtl/*.v"]\n[clock]\nmhz = "fast"'):
            toml.write_text(good.replace('sources = ["rtl/*.v"]', bad))
            with self.assertRaises(project.ProjectError):
                project.load(self.root)

    def test_names_survive_the_writer(self):
        data = dict(project=dict(name="café \U0001f600", top="top", sources=["rtl/*.v"]), pins={})
        self.assertEqual(project.save(self.root, data).name, "café \U0001f600")
        if os.name != "nt":                                   # (a quote is not allowed in a Windows folder name)
            dest = new_project(self.tmp / 'we"ird', "blinky")
            self.assertEqual(project.load(dest).name, 'we"ird')

    def test_port_on_two_pins(self):
        bits = {"leds[0]": "output", "leds[1]": "output"}
        res = constraints.check(Board(), {"leds": ["J4.1", "J4.2"], "leds[0]": "J4.3"}, bits)
        self.assertEqual(len([e for e in res.errors if "two board pins" in e]), 1)

    def test_vhdl_port_ranges(self):
        text = "entity top is port (clk : in std_logic; d : out std_logic_vector(0 to 3); q : out std_logic_vector(7 downto 4)); end;"
        self.assertEqual(vhdl.port_ranges(text, "top"), [("clk", "input", None), ("d", "output", (0, 3)), ("q", "output", (7, 4))])
        self.assertEqual(vhdl.ports(text, "top")["d[3]"], "output")
        self.assertIsNone(vhdl.port_ranges("entity top is port (d : out std_logic_vector(N-1 downto 0)); end;", "top"))

    def test_live_check_with_vhdl(self):
        (self.root / "rtl" / "sub.vhd").write_text("entity sub is port (a : in bit); end;")
        toml = self.root / "project.toml"
        toml.write_text(toml.read_text().replace('sources = ["rtl/*.v"]', 'sources = ["rtl/*.v", "rtl/*.vhd"]'))
        p = project.load(self.root)
        r = checks.Checker().run(p, Toolchain(flow="oss"))
        f = next(x for x in r["files"] if x["role"] == "vhdl")
        self.assertFalse(f["ok"])
        self.assertTrue(r["elab"]["skipped"])
        r = checks.Checker().run(p, Toolchain(flow="gowin"))
        self.assertEqual((r["errors"], r["elab"]["ok"], sorted(r["bits"])), (0, True, ["clk", "led", "rst_n"]))
        # a VHDL top level: the ports come from the entity
        (self.root / "rtl" / "vtop.vhd").write_text("entity vtop is port (clk : in bit; q : out bit_vector(1 downto 0)); end;")
        toml.write_text(toml.read_text().replace('top = "top"', 'top = "vtop"'))
        p = project.load(self.root)
        r = checks.Checker().run(p, Toolchain(flow="gowin"))
        self.assertEqual((r["errors"], r["bits"]), (0, {"clk": "input", "q[0]": "output", "q[1]": "output"}))
        self.assertEqual(flow.ports(p, Toolchain(flow="gowin")), r["bits"])


def _spec(label, ident, category, devices):
    return ('<?xml version="1.0"?>\n<ipcore>\n <ip label="%s" id="%s" version= "1.2" category="%s">x</ip>\n'
            ' <docs><doc type="summary">/doc/a.html</doc><doc type="help">/doc/missing.html</doc></docs>\n <devices>\n%s </devices>\n</ipcore>\n'
            % (label, ident, category, "".join('  <device supported="%s">%s</device>\n' % d for d in devices)))


class IpCoresTest(unittest.TestCase):
    """The IP cores page, without Gowin EDA: what is read from the installation and from gw_sh's answers."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="mkbus_ip_"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_catalogue_keeps_the_cores_of_this_fpga(self):
        cores = {"FIFO": _spec("FIFO", "fifo", "Soft IP Core|Memory Control|FIFO", [("true", "GW1NZ-*"), ("true", "GW2A-*")]),
                 "ANY": _spec("I2C MASTER", "i2c_master", "Soft IP Core|Interface", [("true", "*"), ("false", "GW1Q-0P5A-*")]),
                 "BIG": _spec("DDR3", "ddr3", "Soft IP Core|Memory", [("true", "GW2A-*")]),
                 "NOT": _spec("USB", "usb", "Soft IP Core|Interface", [("true", "*"), ("false", "GW1NZ-1-*")]),
                 "ONE": _spec("Small", "small", "Soft IP Core|X", [("true", "GW1NZ-1-*")]),
                 "HARD": _spec("rPLL", "clock_rpll", "Hard Module|CLOCK", [("true", "GW1NZ-*")])}
        for d, text in cores.items():
            (self.tmp / d / "doc").mkdir(parents=True)
            (self.tmp / d / (d.lower() + ".ipspec")).write_text(text)
            (self.tmp / d / "doc" / "a.html").write_text("<p>x</p>")
        (self.tmp / "FIFO" / "libFIFO.so").write_bytes(b"\x00\x01BSRAM\x00junk{x}\x00S\x00S\x00R\x00A\x00M\x00\x00\x00_ZN3foo\x00Full-Single Threshold\x00")
        found = ipcores.catalogue(self.tmp, Board())
        self.assertEqual(sorted(c["id"] for c in found), ["fifo", "i2c_master", "small"])     # hard modules: Blocks page
        fifo = next(c for c in found if c["id"] == "fifo")
        self.assertEqual((fifo["label"], fifo["category"], fifo["version"], sorted(fifo["docs"])), ("FIFO", "Memory Control|FIFO", "1.2", ["summary"]))
        self.assertEqual(ipcores.library_words(fifo["library"]), ["BSRAM", "SSRAM", "Full-Single Threshold"])

    def test_settings_from_the_answers_of_gw_sh(self):
        from unittest import mock
        props = [("En_Reset", "false"), ("Width", "1"), ("Depth", "2"), ("Impl", "BSRAM"), ("Level", "1"), ("Mode", "8:1")]
        first = ("@s En_Reset\nERROR: Value Type '__mkbus__' is not valid\n@n En_Reset\nERROR: Value Type '987654321' is not valid\n"
                 "@s Width\nERROR: Value Type '__mkbus__' is not valid\n@n Width\nERROR: Value '987654321' is out of the range for "
                 "configuration option 'SIZE_W' for IP 'm'. Valid value is (1,1024).\n"
                 "@s Depth\nERROR: Value Type '__mkbus__' is not valid\n@n Depth\nERROR: Value '987654321' is no found in configuration option 'DEPTH_W' for IP 'm'.\n"
                 "@s Impl\nERROR: Value '__mkbus__' is no found in configuration option 'IMPL' for IP 'm'.\n@n Impl\nERROR: Value '987654321' is no found in configuration option 'IMPL' for IP 'm'.\n"
                 "@s Level\nERROR: Value Type '__mkbus__' is not valid\n@n Level\nERROR: The value of the Set must be less than Write Depth.\n"
                 "@s Mode\nERROR: Value '__mkbus__' is no found in configuration option 'MODE' for IP 'm'.\n@n Mode\nERROR: Value '987654321' is no found in configuration option 'MODE' for IP 'm'.\n@end\n")

        def answers(gw, board, lines, keep=None, timeout=300):
            if any("__mkbus__" in l for l in lines):
                return first, self.tmp
            out = []
            for l in lines:                                   # the candidates: Gowin keeps 2, 4, 8 and BSRAM / SSRAM
                m = re.match(r'puts "(@[cw] .*)"', l)
                if m:
                    out.append(m[1])
                m = re.match(r"catch \{set_property -name (\w+) -value \{?([^}\s]*)\}? ", l)
                if m and not ((m[1] == "Depth" and m[2] in ("2", "4", "8")) or (m[1] == "Impl" and m[2] in ("BSRAM", "SSRAM"))):
                    out.append("ERROR: Value '%s' is no found in configuration option" % m[2])
            return "\n".join(out) + "\n@end\n", self.tmp
        import re
        lib = self.tmp / "lib.so"
        lib.write_bytes(b"\x00BSRAM\x00SSRAM\x00other\x00")
        with mock.patch.object(ipcores, "_run", answers):
            knobs = {k["name"]: k for k in ipcores.knobs(None, Board(), dict(id="fifo", library=str(lib)), props)}
        self.assertEqual({n: k["type"] for n, k in knobs.items()},
                         {"En_Reset": "bool", "Width": "int", "Depth": "choice", "Impl": "choice", "Level": "int", "Mode": "text"})
        self.assertEqual((knobs["Width"]["min"], knobs["Width"]["max"]), (1, 1024))
        self.assertEqual((knobs["Level"]["min"], knobs["Level"]["max"]), (None, None))     # limits depend on other settings
        self.assertEqual(knobs["Depth"]["choices"], ["2", "4", "8"])
        self.assertEqual(knobs["Impl"]["choices"], ["BSRAM", "SSRAM"])
        self.assertEqual(knobs["Mode"]["choices"], ["8:1"])                               # no other value found: typed by hand

    def test_what_gw_sh_prints(self):
        out = "noise\n@ip 0\n\n@ip 1\ngenerate ipc /x/m1/m1.ipc\nCONFIG.A {1}\nCONFIG.B_c {x y}\n@ip 2\nCONFIG.A {1}\n@end\n"
        self.assertEqual([a for a, _ in ipcores._sections(out, "ip")], ["0", "1", "2"])
        self.assertEqual(ipcores._properties(dict(ipcores._sections(out, "ip"))["1"]), [("A", "1"), ("B_c", "x y")])
        from unittest import mock
        cores = [dict(id="a"), dict(id="b"), dict(id="c")]
        with mock.patch.object(ipcores, "_run", lambda *a, **k: (out, self.tmp)):
            # a core that tells settings but writes no configuration file (the third) cannot be generated
            self.assertEqual(list(ipcores.creatable(None, Board(), cores)), ["b"])
        with self.assertRaises(flow.FlowError):
            ipcores._tcl("a{b")
        text = "//Copyright\n//--------Copy here to design--------\n\n\tfifo your_instance_name(\n\t\t.Q(Q) //output Q\n\t);\n\n//--------Copy end-------------------\n"
        self.assertEqual(ipcores.template(text), "fifo your_instance_name(\n    .Q(Q) //output Q\n);\n")

    def test_instances_in_a_project(self):
        root = new_project(self.tmp / "p", "blinky")
        d = root / "ip" / "fifo8"
        d.mkdir(parents=True)
        for name in ("fifo8.v", "fifo8.vo", "fifo8_tmp.v", "fifo8.ipc"):
            (d / name).write_text("`pragma protect begin_protected\n" if name == "fifo8.v" else
                                  "module fifo8 (input Clk, output Q);\n    assign Q = Clk;\nendmodule\n" if name == "fifo8.vo" else "// x\n")
        (d / "fifo8.ip.json").write_text('{"name": "fifo8", "core": "fifo_sc", "label": "FIFO SC", "values": {"Depth": "16"}}')
        (d / "notes.txt").write_text("mine")
        (root / "rtl" / "top.v").write_text("module top #(parameter DIV_BITS = 4) (input wire clk, input wire rst_n, output wire led);\n"
                                            "    fifo8 u (.Clk(clk), .Q(led));\nendmodule\n")
        toml = root / "project.toml"
        toml.write_text(toml.read_text() + '\n[gowin]\nfiles = ["ip/fifo8/fifo8.v"]\n')
        p = project.load(root)
        inst = ipcores.instances(p)
        self.assertEqual([(i["name"], i["core"], i["values"], i["in_project"], i["folder"]) for i in inst],
                         [("fifo8", "fifo_sc", {"Depth": "16"}, True, "ip/fifo8")])
        self.assertEqual(ipcores.modules(p), {"fifo8"})
        self.assertEqual([f.name for f in ipcores.sim_netlists(p)], ["fifo8.vo"])
        # the live check does not call the encrypted core "not defined" (it cannot read it; Gowin can)
        r = checks.Checker().run(p, Toolchain(flow="gowin"))
        self.assertEqual((r["errors"], r["elab"]["ok"], sorted(r["bits"])), (0, True, ["clk", "led", "rst_n"]))
        with self.assertRaises(flow.FlowError):
            ipcores.remove(p, "nothere")
        self.assertEqual(ipcores.remove(p, "fifo8"), ["ip/fifo8/fifo8.v"])
        self.assertEqual(sorted(f.name for f in d.iterdir()), ["notes.txt"])            # only what the page wrote is deleted


# A stand-in for gw_sh: runs the "puts" of a script, and for a build writes the files Gowin would.
FAKE_GW_SH = r"""#!/bin/sh
script="$1"
grep '^set_device' "$script" >/dev/null && echo "current device: GW1NZ-1  $(sed -n 's/^set_device //p' "$script")"
sed -n 's/^puts //p' "$script"
grep '^run all' "$script" >/dev/null || exit 0
[ -n "$DISPLAY" ] && { echo "a display is set"; exit 3; }
[ "$QT_QPA_PLATFORM" = offscreen ] || { echo "not offscreen"; exit 3; }
name=$(sed -n 's/^set_option -output_base_name {\(.*\)}/\1/p' "$script")
echo "GowinSynthesis start"
if grep 'place_option {9}' "$script" >/dev/null; then
    echo "ERROR  (EX3863) : Syntax error near 'endmodule'(\"$PWD/../../rtl/top.v\":10)"
    exit 1
fi
echo "WARN  (CV0016) : Input rst_n is unused(\"$PWD/../../rtl/top.v\":6)"
echo "Reading netlist file: x"
mkdir -p impl/pnr
echo "Bitstream generation in progress......"
cp "$FAKE_GOWIN_DATA/gowin_pnr.rpt.txt" "impl/pnr/$name.rpt.txt"
cp "$FAKE_GOWIN_DATA/gowin_timing.tr" "impl/pnr/$name.tr"
grep 'place_option {8}' "$script" >/dev/null && sed -i.bak 's/^\(led  *| -  *| [0-9/ ]*| \)Y/\1N/' "impl/pnr/$name.rpt.txt"
echo "1111" > "impl/pnr/$name.fs"
"""


# Like Gowin's library: the models read the global reset from an instance called GSR
FAKE_PRIM_SIM = """`timescale 1ns / 1ps
module GSR (GSRI);
    input GSRI;
    wire GSRO;
    assign GSRO = GSRI;
endmodule
module OSCZ (OSCOUT, OSCEN);
    output OSCOUT;
    input OSCEN;
    parameter FREQ_DIV = 100;
    wire gsrt = GSR.GSRO;
    reg c = 1'b0;
    always #(2.0 * FREQ_DIV) c = ~c;
    assign OSCOUT = c & OSCEN & (gsrt === 1'b1);
endmodule
"""
OSC_TOP = """module top (input wire clk, input wire rst_n, output wire led);
    wire osc;
    OSCZ #(.FREQ_DIV(10)) u_osc (.OSCEN(1'b1), .OSCOUT(osc));
    reg [3:0] n = 0;
    always @(posedge osc) n <= n + 1'b1;
    assign led = n[3];
endmodule
"""
OSC_TB = """`timescale 1ns / 1ps
module tb;
    wire led;
    top dut (.clk(1'b0), .rst_n(1'b1), .led(led));
    integer edges = 0;
    always @(posedge led) edges = edges + 1;
    initial begin
        #10000;
        if (edges > 10) $display("PASS: the oscillator runs (%0d)", edges);
        else $display("FAIL: no clock from the oscillator");
        $finish;
    end
endmodule
"""


@unittest.skipIf(os.name == "nt", "the stand-in for gw_sh is a shell script")
class FakeToolsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="mkbus_gw_"))
        tools = cls.tmp / "gowin" / "IDE" / "bin"
        tools.mkdir(parents=True)
        (tools / "gw_sh").write_text(FAKE_GW_SH)
        (tools / "gw_sh").chmod(0o755 | stat.S_IEXEC)
        lib = cls.tmp / "gowin" / "IDE" / "simlib" / "gw1n"                 # a two-module stand-in for prim_sim.v
        lib.mkdir(parents=True)
        (lib / "prim_sim.v").write_text(FAKE_PRIM_SIM)
        cls.script = cls.tmp / "setup_gowin.bsh"
        cls.script.write_text('echo "setting up Gowin"\nexport FAKE_GOWIN_DATA="%s"\nexport PATH="%s:$PATH"\n' % (DATA, tools))
        os.environ["FAKE_GOWIN_DATA"] = str(DATA)              # for the folder variant (no script to export it)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)
        os.environ.pop("FAKE_GOWIN_DATA", None)

    def tc(self, setup=None):
        return Toolchain(flow="gowin", gowin_setup=str(setup or self.script))

    def project(self, name="blinky"):
        d = Path(tempfile.mkdtemp(prefix="p_", dir=self.tmp))
        return project.load(new_project(d / name, name))

    def test_setup_script_and_folder(self):
        gw = gowin.locate(str(self.script))
        self.assertTrue(gw.gw_sh.endswith("IDE/bin/gw_sh"))
        self.assertNotIn("FAKE_GOWIN_DATA_X", gw.env)
        st = gowin.status(str(self.script), Board().device)
        self.assertEqual((st["ok"], st["error"]), (True, ""))
        self.assertIn("GW1NZ-LV1QN48C6/I5", st["device"])
        self.assertTrue(gowin.status(str(self.tmp / "gowin"), Board().device)["ok"])           # the installation folder
        self.assertIn("does not exist", gowin.status(str(self.tmp / "nope.sh"), Board().device)["error"])
        empty = self.tmp / "empty.sh"
        empty.write_text("true\n")
        self.assertIn("gw_sh", gowin.status(str(empty), Board().device)["error"])
        failing = self.tmp / "failing.sh"
        failing.write_text("echo broken >&2\nreturn 3\n")
        self.assertIn("failed", gowin.status(str(failing), Board().device)["error"])
        with self.assertRaises(ToolError):
            gowin.locate("")

    def test_simulation_models(self):
        lib = self.tmp / "gowin" / "IDE" / "simlib" / "gw1n" / "prim_sim.v"
        self.assertEqual(gowin.status(str(self.script), Board().device)["simlib"], str(lib))
        self.assertEqual(flow.sim_library(Toolchain(flow="oss", gowin_setup=str(self.script), sim_models="auto"))["kind"], "yosys")
        self.assertEqual(flow.sim_library(Toolchain(flow="oss", gowin_setup=str(self.script), sim_models="yosys"))["kind"], "yosys")
        auto = flow.sim_library(Toolchain(flow="gowin", gowin_setup=str(self.script), sim_models="auto"))      # follows the flow
        self.assertEqual((auto["kind"], auto["files"], auto["roots"]), ("gowin", [lib.as_posix()], ["GSR"]))
        self.assertEqual(flow.sim_library(Toolchain(flow="gowin", gowin_setup="", sim_models="auto"))["kind"], "yosys")
        with self.assertRaises(flow.FlowError):                                 # asked for, not there: said, not replaced
            flow.sim_library(Toolchain(flow="oss", gowin_setup="", sim_models="gowin"))
        tc = Toolchain(flow="oss", gowin_setup=str(self.script), sim_models="gowin")
        if not tc.find("iverilog"):
            self.skipTest("Icarus Verilog is not installed")
        p = self.project()
        (p.root / "rtl" / "top.v").write_text(OSC_TOP)
        (p.root / "sim" / "tb.v").write_text(OSC_TB)
        p = project.load(p.root)
        lines = []
        flow.simulate(p, tc, log=lines.append)                                  # the testbench has no GSR instance
        self.assertTrue(any(l.startswith("PASS") for l in lines), lines)
        self.assertIn("Gowin's simulation library", lines[0])
        self.assertEqual(checks.check_testbench(p, tc), [])
        lines = []
        flow.simulate(p, Toolchain(flow="oss", sim_models="yosys"), log=lines.append)    # Yosys: OSCZ is an empty box
        self.assertTrue(any(l.startswith("FAIL") for l in lines), lines)

    def test_build(self):
        p = self.project()
        lines = []
        res = flow.build(p, Board(), self.tc(), log=lines.append)
        log = "\n".join(lines)
        self.assertTrue(res.ok)
        self.assertEqual(p.bitstream.read_text().strip(), "1111")                       # copied where `program` takes it
        self.assertEqual(res.utilization["Logic"], (10, 1152))
        self.assertFalse(res.timing_ok)                                                 # the report has a setup failure
        self.assertIn("warning: (CV0016) Input rst_n is unused (rtl/top.v:6)", log)
        self.assertIn("[2/4] synthesis (GowinSynthesis)", log)
        work = p.build_dir / "gowin"
        self.assertIn('IO_LOC  "led" 47;', (work / "blinky.cst").read_text())
        self.assertIn("create_clock -name clk -period 40.690 [get_ports {clk}]", (work / "blinky.sdc").read_text())
        last = flow.last_result(p)
        self.assertEqual((last["flow"], last["timing_ok"], last["tool"]), ("gowin", False, "V1.9.11.03 Education"))
        from mkbus_gw1nz import timing_report
        view = timing_report.load(p, Board())
        self.assertEqual((view["flow"], view["built"], view["setup_violated"]), ("gowin", True, 1))
        # clock domain crossings: from the netlist that the open-source synthesis made after Gowin's build
        self.assertIn("clock domain crossings: 1 found, none risky", log)
        self.assertEqual([(g["src_kind"], g["src"], g["dest"], g["level"]) for g in view["crossings"]], [("input", "rst_n", "clk", "ok")])
        self.assertEqual(view["crossings"][0]["src_lines"][0]["file"], "rtl/top.v")
        self.assertEqual(view["crossings_note"], "")
        self.assertLess(view["paths"][0]["slack"], 0)
        self.assertTrue(view["paths"][0]["advice"])
        rows = {r["key"]: r for r in gowin.resources_view(p, Board(), last)["rows"]}
        self.assertEqual((rows["logic"]["used"], rows["io"]["total"]), (10, len(Board().pins)))
        # then an open-source build: its results replace Gowin's
        res = flow.build(p, Board(), Toolchain(flow="oss"), log=lambda l: None)
        self.assertEqual(flow.last_result(p)["flow"], "oss")
        self.assertEqual(timing_report.load(p, Board())["flow"], "oss")

    def test_build_with_ports_without_a_pin(self):
        # rst_n tied, led left out: a generated top level instantiates the design (the stand-in reports the pins)
        p = self.project()
        p = project.save(p.root, dict(p.raw, pins={"clk": "CLK", "rst_n": {"tie": 1}}))
        lines = []
        self.assertTrue(flow.build(p, Board(), self.tc(), log=lines.append).ok)
        log = "\n".join(lines)
        self.assertIn("led without a pin: not connected", log)
        self.assertIn("rst_n        input  -> tied to 1", log)
        work = p.build_dir / "gowin"
        wrapper = (work / "mkbus_wrapper.v").read_text()
        self.assertIn("top mkbus_user_top (", wrapper)
        self.assertIn(".rst_n(1'b1),", wrapper)
        self.assertIn(".led()", wrapper)
        tcl = (work / "build.tcl").read_text()
        self.assertIn("set_option -top_module {mkbus_wrapper}", tcl)
        self.assertIn("mkbus_wrapper.v}", tcl)
        self.assertNotIn("rst_n", (work / "blinky.cst").read_text())
        p = project.save(p.root, dict(p.raw, pins={"clk": "CLK", "rst_n": "RESET", "led": "J4.1"}))   # back to all pins
        self.assertTrue(flow.build(p, Board(), self.tc(), log=lambda l: None).ok)
        self.assertFalse((work / "mkbus_wrapper.v").exists())
        self.assertIn("set_option -top_module {top}", (work / "build.tcl").read_text())

    def test_crossings_when_yosys_cannot_read_the_design(self):
        # VHDL (or anything Yosys does not read): the build is Gowin's and succeeds; the check says why it is missing
        p = self.project()
        (p.root / "rtl" / "sub.vhd").write_text("entity sub is port (a : in bit); end;")
        raw = dict(p.raw, project=dict(p.raw["project"], sources=["rtl/*.v", "rtl/*.vhd"]))
        p = project.save(p.root, raw)
        lines = []
        self.assertTrue(flow.build(p, Board(), self.tc(), log=lines.append).ok)
        self.assertIn("clock domain crossings: not checked: the design has VHDL sources", "\n".join(lines))
        from mkbus_gw1nz import timing_report
        view = timing_report.load(p, Board())
        self.assertIsNone(view["crossings"])
        self.assertIn("VHDL", view["crossings_note"])
        self.assertFalse((p.build_dir / "gowin" / "synth.json").exists())

    def test_errors(self):
        p = self.project()

        def with_option(n):                                     # the stand-in fails on place_option 9, misplaces a port on 8
            return project.save(p.root, dict(p.raw, gowin=dict(options=dict(place_option=n))))
        with self.assertRaises(flow.FlowError) as cm:
            flow.build(with_option(9), Board(), self.tc(), log=lambda l: None)
        self.assertEqual(str(cm.exception), "synthesis failed: (EX3863) Syntax error near 'endmodule' (rtl/top.v:10)")
        self.assertFalse(p.bitstream.exists())
        with self.assertRaises(flow.FlowError) as cm:           # Gowin placed a port by itself: the bitstream is not kept
            flow.build(with_option(8), Board(), self.tc(), log=lambda l: None)
        self.assertIn("without a pin", str(cm.exception))
        self.assertFalse(p.bitstream.exists())
        raw = dict(p.raw, pins={k: v for k, v in p.pins.items() if k != "rst_n"})        # caught before Gowin runs
        p2 = project.save(p.root, raw)
        with self.assertRaises(flow.FlowError) as cm:
            flow.build(p2, Board(), self.tc(), log=lambda l: None)
        self.assertIn("pin check failed", str(cm.exception))
        with self.assertRaises(ToolError):
            flow.build(p, Board(), Toolchain(flow="gowin", gowin_setup=""), log=lambda l: None)


@unittest.skipUnless(REAL, "MKBUS_TEST_GOWIN is not set (setup script or folder of a real Gowin EDA)")
class RealToolsTest(unittest.TestCase):
    def test_templates(self):
        tc = Toolchain(flow="gowin", gowin_setup=REAL)
        self.assertTrue(gowin.status(REAL, Board().device)["ok"])
        with tempfile.TemporaryDirectory(prefix="mkbus_gw_") as d:
            for t in sorted(x.name for x in TEMPLATES.iterdir() if (x / "project.toml").exists()):
                p = project.load(new_project(Path(d) / t, t))
                res = flow.build(p, Board(), tc, log=lambda l: None)
                self.assertTrue(res.ok and res.timing_ok, t)
                self.assertEqual(res.warnings, [], t)
                self.assertGreater(p.bitstream.stat().st_size, 100000, t)

    def test_ip_core(self):
        tc = Toolchain(flow="gowin", gowin_setup=REAL, sim_models="gowin")
        board = Board()
        cores = {c["id"]: c for c in ipcores.overview(tc, board)}
        self.assertTrue(cores["fifo_sc"]["configurable"])
        self.assertFalse(cores["pwm"]["configurable"])                 # known to Gowin, but its command line makes nothing
        info = ipcores.describe(tc, board, "fifo_sc")
        knobs = {k["name"]: k for k in info["knobs"]}
        self.assertEqual(knobs["Write_Data_Width"]["type"], "int")
        self.assertIn("16", knobs["Write_Depth"]["choices"])
        self.assertIn("SSRAM", knobs["FIFO_Implimentation"]["choices"])
        with tempfile.TemporaryDirectory(prefix="mkbus_gw_") as d:
            p = project.load(new_project(Path(d) / "ipt", "blinky"))
            (p.root / "rtl" / "top.v").write_text(
                "module top (input wire clk, input wire rst_n, input wire [7:0] din, input wire wr, input wire rd,\n"
                "            output wire [7:0] dout, output wire empty, output wire full);\n"
                "    fifo8 u_fifo (.Data(din), .Reset(~rst_n), .Clk(clk), .WrEn(wr), .RdEn(rd), .Q(dout), .Empty(empty), .Full(full));\n"
                "endmodule\n")
            with self.assertRaises(flow.FlowError) as cm:
                ipcores.generate(p, tc, board, "fifo_sc", "fifo8", {"Write_Data_Width": 5000})
            self.assertIn("out of the range", str(cm.exception))
            r = ipcores.generate(p, tc, board, "fifo_sc", "fifo8", {"Write_Depth": "16", "Write_Data_Width": 8})
            self.assertEqual((r["values"]["Write_Depth"], r["values"]["Write_Data_Width"]), ("16", "8"))
            self.assertIn(".Data(Data), //input [7:0] Data", r["template"])
            pins = dict(clk="CLK", rst_n="RESET", wr="J4.1", rd="J4.2", empty="J4.3", full="J4.4",
                        din=["J3.%d" % i for i in range(1, 9)], dout=["SCK", "MISO", "MOSI", "CS", "PWM", "INT", "RX", "TX"])
            raw = dict(p.raw, pins=pins, gowin=dict(files=[r["netlist"]]))
            p = project.save(p.root, raw)
            res = flow.build(p, board, tc, log=lambda l: None)
            self.assertTrue(res.ok)
            self.assertEqual(res.utilization.get("BSRAM", (0, 0))[0], 1)

    def test_pll_simulates_with_the_gowin_library(self):
        tc = Toolchain(flow="oss", gowin_setup=REAL, sim_models="gowin")
        if not tc.find("iverilog"):
            self.skipTest("Icarus Verilog is not installed")
        with tempfile.TemporaryDirectory(prefix="mkbus_gw_") as d:
            p = project.load(new_project(Path(d) / "pll", "pll_clock"))
            lines = []
            flow.simulate(p, tc, log=lines.append)
            self.assertTrue(any(l.startswith("PASS: PLL locked") for l in lines), lines)
            lines = []
            flow.simulate(p, Toolchain(flow="oss", sim_models="yosys"), log=lines.append)
            self.assertTrue(any(l.startswith("SKIPPED") for l in lines), lines)


if __name__ == "__main__":
    unittest.main()
