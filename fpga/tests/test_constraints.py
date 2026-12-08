"""Unit tests of the board pin database and the [pins] checker (no FPGA tools needed).

Run:  python -m unittest discover fpga/tests
"""
import _env  # noqa: F401  (test settings: first import)
import unittest

from mkbus_gw1nz import constraints
from mkbus_gw1nz.board import Board

BOARD = Board()


def check(pins, bits):
    return constraints.check(BOARD, pins, bits)


class BoardTest(unittest.TestCase):
    def test_aliases_resolve_to_the_same_pin(self):
        for ref in ("SCK", "sck", "IOR7A", "J1.4", "27", 27, "MB_SCK"):
            self.assertEqual(BOARD.pin(ref).fpga_pin, 27, ref)

    def test_pin_count_and_uniqueness(self):
        self.assertEqual(len(BOARD.pins), 31)          # CLK, RESET, 11 mikroBUS, 18 header
        self.assertEqual(len({p.fpga_pin for p in BOARD.pins}), 31)

    def test_no_dedicated_pins_exposed(self):
        # JTAG, MODE, DONE, READY, RECONFIG_N, JTAGSEL_N stay out of the user pins
        for pkg in (3, 4, 5, 7, 42, 43, 44, 45, 46, 48):
            with self.assertRaises(KeyError):
                BOARD.pin(pkg)

    def test_unknown_pin(self):
        with self.assertRaises(KeyError):
            BOARD.pin("IOT99Z")


class CheckTest(unittest.TestCase):
    def test_ok_with_options(self):
        r = check({"clk": "CLK", "led": {"pin": "J4.1", "drive": "12mA", "slew": "slow", "pull": "none"}},
                  {"clk": "input", "led": "output"})
        self.assertEqual(r.errors, [])
        cst = constraints.cst_text(BOARD, r)
        self.assertIn('IO_LOC  "led" 47;', cst)
        self.assertIn('IO_PORT "led" IO_TYPE=LVCMOS33 PULL_MODE=NONE DRIVE=12 SLEW_RATE=SLOW;', cst)
        self.assertIn('IO_PORT "clk" IO_TYPE=LVCMOS33 PULL_MODE=NONE;', cst)   # board default pull

    def test_every_port_gets_lvcmos33(self):
        r = check({"a": "SCL"}, {"a": "inout"})
        self.assertIn('IO_PORT "a" IO_TYPE=LVCMOS33 PULL_MODE=NONE;', constraints.cst_text(BOARD, r))

    def test_bad_option_value_and_name(self):
        r = check({"led": {"pin": "J4.1", "drive": 10, "pullup": True}}, {"led": "output"})
        self.assertEqual(len(r.errors), 2, r.errors)

    def test_output_on_input_only_pin(self):
        r = check({"x": "RESET"}, {"x": "output"})
        self.assertTrue(any("input only" in e for e in r.errors), r.errors)

    def test_pin_used_twice(self):
        r = check({"a": "SCK", "b": "IOR7A"}, {"a": "input", "b": "input"})
        self.assertTrue(any("assigned twice" in e for e in r.errors), r.errors)

    def test_missing_input_lists_free_pins(self):
        r = check({"a": "SCK"}, {"a": "input", "b": "input"})
        self.assertTrue(any("input(s) without a pin" in e and "b = { tie = 0 }" in e and "MISO" in e and "SCK," not in e
                            for e in r.errors), r.errors)
        self.assertEqual(r.unconnected, [])

    def test_extra_entry_is_a_warning(self):
        r = check({"a": "SCK", "ghost": "MISO"}, {"a": "input"})
        self.assertEqual(r.errors, [])
        self.assertEqual(len(r.warnings), 1)

    def test_option_not_applicable_is_dropped(self):
        r = check({"i": {"pin": "INT", "drive": 4}, "o": {"pin": "PWM", "hysteresis": "high"}},
                  {"i": "input", "o": "output"})
        self.assertEqual(r.errors, [])
        self.assertEqual(len(r.warnings), 2)
        self.assertNotIn("DRIVE", constraints.cst_text(BOARD, r))

    def test_bus_list_follows_port_lsb(self):
        bits = {"d[4]": "output", "d[5]": "output"}
        r = check({"d": ["J3.1", {"pin": "J3.2", "open_drain": True}]}, bits)
        self.assertEqual(r.errors, [])
        cst = constraints.cst_text(BOARD, r)
        self.assertIn('IO_LOC  "d[4]" 8;', cst)
        self.assertIn('IO_PORT "d[5]" IO_TYPE=LVCMOS33 PULL_MODE=UP OPEN_DRAIN=ON;', cst)

    def test_port_bits_from_netlist(self):
        net = {"modules": {"top": {"ports": {
            "clk": {"direction": "input", "bits": [2]},
            "led": {"direction": "output", "bits": [3, 4, 5]},
            "x": {"direction": "output", "bits": [6, 7], "offset": 1}}}}}
        self.assertEqual(constraints.port_bits(net, "top"),
                         {"clk": "input", "led[0]": "output", "led[1]": "output", "led[2]": "output",
                          "x[1]": "output", "x[2]": "output"})


# a top level as Yosys writes it: sel is [0:1] (ascending), q is [7:4]
NET = {"modules": {"top": {"ports": {
    "clk": {"direction": "input", "bits": [2]},
    "rst_n": {"direction": "input", "bits": [3]},
    "sel": {"direction": "input", "bits": [4, 5], "upto": 1},
    "q": {"direction": "output", "bits": [6, 7, 8, 9], "offset": 4},
    "io": {"direction": "inout", "bits": [10, 11]},
    "dbg": {"direction": "output", "bits": [12]}}}}}
BITS = constraints.port_bits(NET, "top")


class UnconnectedTest(unittest.TestCase):
    PINS = {"clk": "CLK", "rst_n": {"tie": 1}, "sel": ["J4.1", {"tie": 0}], "q[4]": "J4.2", "q[6]": "J4.3", "io": ["SDA", "SCL"]}

    def test_bit_names(self):
        self.assertEqual(constraints.bit_names("sel", NET["modules"]["top"]["ports"]["sel"]), ["sel[1]", "sel[0]"])   # [0:1]: MSB first
        self.assertEqual(constraints.bit_names("q[5]", {"bits": [7], "offset": 5}), ["q[5]"])      # split off by splitnets
        self.assertEqual(constraints.bit_names("s", {"bits": [7], "offset": 3}), ["s[3]"])         # [3:3] s

    def test_outputs_left_out_and_ties(self):
        r = check(self.PINS, BITS)
        self.assertEqual(r.errors, [])
        self.assertEqual(r.unconnected, ["q[5]", "q[7]", "dbg"])
        self.assertEqual([(t.bit, t.value) for t in r.ties], [("rst_n", 1), ("sel[1]", 0)])     # list entry: from the port's LSB
        self.assertTrue(any("q[5], q[7], dbg without a pin: not connected" in w for w in r.warnings), r.warnings)
        cst = constraints.cst_text(BOARD, r)
        self.assertNotIn("rst_n", cst)
        self.assertNotIn("q[5]", cst)
        self.assertIn('IO_LOC  "sel[0]" 47;', cst)

    def test_tie_errors(self):
        r = check({"clk": "CLK", "rst_n": {"tie": 2}, "sel": [{"tie": 0, "pin": "J4.1"}, {"tie": True}],
                   "dbg": {"tie": 0}, "q[4]": {"tie": 1}}, BITS)
        text = "\n".join(r.errors)
        self.assertIn("rst_n: tie = 2 not allowed", text)
        self.assertIn("sel[0]: tie = ... is instead of a pin", text)
        self.assertIn("sel[1]: tie = True not allowed", text)
        self.assertIn("dbg is an output: only an input can be tied", text)
        self.assertIn("q[4] is an output", text)
        r = check({"clk": "CLK", "rst_n": "RESET", "sel": ["J4.1", "J4.2"], "sel[0]": {"tie": 1}}, BITS)
        self.assertTrue(any("port sel[0] is assigned twice: board pin IOT10A and tie = 1" in e for e in r.errors), r.errors)

    def test_input_left_out_is_an_error(self):
        r = check({"clk": "CLK", "sel": ["J4.1", {"tie": 0}]}, BITS)
        self.assertTrue(any(e.startswith("input(s) without a pin in [pins]: rst_n.") and "rst_n = { tie = 0 }" in e
                            for e in r.errors), r.errors)

    def test_yosys_trim(self):
        r = check(self.PINS, BITS)
        self.assertEqual(constraints.yosys_trim(r, NET, "top"), [
            "splitnets -ports top/w:q top/w:sel",
            "delete -port top/w:q\\[5\\] top/w:q\\[7\\] top/w:dbg top/w:rst_n top/w:sel\\[1\\]",
            "cd top", "connect -set rst_n 1'1", "connect -set sel[1] 1'0", "cd .."])
        full = check({"clk": "CLK", "rst_n": "RESET", "sel": ["J4.1", "J4.2"], "q": ["J4.3", "J4.4", "J4.5", "J4.6"],
                      "io": ["SDA", "SCL"], "dbg": "J4.7"}, BITS)
        self.assertEqual(constraints.yosys_trim(full, NET, "top"), [])         # every port has a pin: nothing changes

    def test_fix_split_ports(self):
        net = {"modules": {"top": {"ports": {"q[5]": {"direction": "output", "bits": [3], "offset": 5}, "led": {"direction": "output", "bits": [4]}},
                                   "netnames": {"q[5]": {"bits": [3], "offset": 5}}}}}
        self.assertTrue(constraints.fix_split_ports(net, "top"))
        self.assertEqual(net["modules"]["top"]["ports"]["q[5]"], {"direction": "output", "bits": [3]})
        self.assertEqual(constraints.port_bits(net, "top"), {"q[5]": "output", "led": "output"})
        self.assertFalse(constraints.fix_split_ports(net, "top"))

    def test_wrapper(self):
        r = check(self.PINS, BITS)
        v = constraints.wrapper_verilog(r, constraints.port_ranges(NET, "top"), "top")
        for line in ("module mkbus_wrapper (", "input wire clk,", "input wire [0:0] sel,", "output wire \\q[4] ,",
                     "output wire \\q[6] ,", "inout wire [1:0] io", "wire [0:1] mkbus_sel;", "assign mkbus_sel[0] = sel[0];",
                     "assign mkbus_sel[1] = 1'b0;", "assign \\q[6]  = mkbus_q[6];", "top mkbus_user_top (", ".rst_n(1'b1),",
                     ".sel(mkbus_sel),", ".q(mkbus_q),", ".io(io),", ".dbg()"):
            self.assertIn(line, v)
        r = check({"clk": "CLK", "rst_n": "RESET", "sel": ["J4.1", "J4.2"], "io[1]": "SDA"}, BITS)     # some bits of an inout bus
        v = constraints.wrapper_verilog(r, constraints.port_ranges(NET, "top"), "top")
        self.assertIn(".io({io[1], mkbus_nc_io[0]})", v)
        self.assertIn("inout wire [1:1] io", v)
        self.assertIn(".q()", v)

    def test_unwrap(self):
        self.assertEqual(constraints.unwrap("mkbus_user_top/u_pll/CLKOUT.default_gen_clk mkbus_user_top/count_0_s0/Q"),
                         "u_pll/CLKOUT.default_gen_clk count_0_s0/Q")
        self.assertEqual(constraints.unwrap("a/mkbus_user_top/x"), "a/mkbus_user_top/x")       # only at the start of a name


if __name__ == "__main__":
    unittest.main()
