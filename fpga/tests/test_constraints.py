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

    def test_missing_port_lists_free_pins(self):
        r = check({"a": "SCK"}, {"a": "input", "b": "output"})
        self.assertTrue(any("without a pin" in e and "MISO" in e and "SCK," not in e for e in r.errors), r.errors)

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


if __name__ == "__main__":
    unittest.main()
