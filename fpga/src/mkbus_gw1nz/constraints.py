"""Pin map of a project -> checked .cst file for nextpnr.

The [pins] table of project.toml maps top-level ports to board pins:

    clk   = "CLK"                                   # board name
    led   = { pin = "IOT10A", drive = 12 }          # with I/O options
    leds  = ["J4.1", "J4.2", "J4.3"]                # bus: bit 0, 1, 2 (from the port's LSB)
    "bus[3]" = "IOT17A"                             # one bit of a bus

I/O options (all pins are LVCMOS33, banks at 3.3 V):
    pull        = "up" | "down" | "none" | "keeper"   (default: board default, usually up)
    drive       = 4 | 8 | 12 | 16 | 24                (mA, outputs; default 8)
    slew        = "fast" | "slow"                     (outputs; default fast)
    open_drain  = true | false                        (outputs; default false)
    hysteresis  = "none" | "l2h" | "h2l" | "high"     (inputs; default none)
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .board import Board, Pin

OPTIONS = {
    #  key          CST attribute   allowed values              applies to
    "pull":       ("PULL_MODE",  ("up", "down", "none", "keeper"), "any"),
    "drive":      ("DRIVE",      (4, 8, 12, 16, 24),               "out"),
    "slew":       ("SLEW_RATE",  ("fast", "slow"),                 "out"),
    "open_drain": ("OPEN_DRAIN", (True, False),                    "out"),
    "hysteresis": ("HYSTERESIS", ("none", "l2h", "h2l", "high"),   "in"),
}


@dataclass
class Assignment:
    bit: str                 # port bit name as in the netlist / .cst: "led" or "leds[2]"
    pin: Pin
    options: dict            # validated options, without defaults
    direction: str = ""      # input / output / inout, once known from the synthesized netlist
    bus: str | None = None   # list entries: port name and position in the list
    index: int = 0


@dataclass
class Result:
    assignments: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    twice: set = field(default_factory=set)      # port bits already reported as assigned to two pins


def _norm_value(key, value):
    if isinstance(value, str):
        value = value.strip().lower()
        if key == "drive" and value.endswith("ma"):
            value = value[:-2].strip()
        if key == "drive" and value.isdigit():
            value = int(value)
        if key == "open_drain" and value in ("on", "off"):
            value = value == "on"
    return value


def _parse_entry(board: Board, bit: str, entry, res: Result):
    if isinstance(entry, (str, int)):
        ref, opts = entry, {}
    elif isinstance(entry, dict):
        opts = dict(entry)
        if "pin" not in opts:
            res.errors.append("pin %s: missing pin = \"...\"" % bit)
            return None
        ref = opts.pop("pin")
    else:
        res.errors.append("pin %s: expected a pin name or a table, got %r" % (bit, entry))
        return None
    try:
        pin = board.pin(ref)
    except KeyError as e:
        res.errors.append("pin %s: %s" % (bit, e.args[0]))
        return None
    clean = {}
    for k, v in opts.items():
        if k not in OPTIONS:
            res.errors.append("pin %s: unknown option %r (known: %s)" % (bit, k, ", ".join(OPTIONS)))
            continue
        v = _norm_value(k, v)
        allowed = OPTIONS[k][1]
        if v not in allowed or (k != "open_drain" and isinstance(v, bool)):
            res.errors.append("pin %s: %s = %r not allowed (allowed: %s)"
                              % (bit, k, opts[k], ", ".join(str(a).lower() for a in allowed)))
            continue
        clean[k] = v
    return Assignment(bit, pin, clean)


def _same_port_twice(res: Result) -> None:
    """A port bit given two pins, e.g. leds = [...] together with "leds[0]" = ...: the .cst would place it twice."""
    seen = {}
    for a in res.assignments:
        if a.bit in seen and a.bit not in res.twice:
            res.twice.add(a.bit)
            res.errors.append("port %s is assigned to two board pins: %s and %s" % (a.bit, seen[a.bit], a.pin.name))
        seen.setdefault(a.bit, a.pin.name)


def parse(board: Board, pins: dict) -> Result:
    """Expand and validate the [pins] table (without knowledge of the design)."""
    res = Result()
    for port, entry in pins.items():
        if isinstance(entry, list):
            for i, e in enumerate(entry):
                a = _parse_entry(board, "%s[%d]" % (port, i), e, res)
                if a:
                    a.bus, a.index = port, i
                    res.assignments.append(a)
        else:
            a = _parse_entry(board, port, entry, res)
            if a:
                res.assignments.append(a)
    used = {}
    for a in res.assignments:
        if a.pin.name in used:
            res.errors.append("board pin %s (%s) is assigned twice: %s and %s" % (a.pin.name, a.pin.where, used[a.pin.name], a.bit))
        used[a.pin.name] = a.bit
    _same_port_twice(res)
    return res


def port_bits(netlist: dict, top: str) -> dict:
    """{bit name: direction} of the top module of a Yosys JSON netlist."""
    mods = netlist.get("modules", {})
    if top not in mods:
        raise KeyError("top module %r not found in the netlist (modules: %s)" % (top, ", ".join(sorted(mods))))
    out = {}
    for name, port in mods[top]["ports"].items():
        width = len(port["bits"])
        if width == 1 and not port.get("offset") and "upto" not in port:
            out[name] = port["direction"]
        else:
            off = port.get("offset", 0)
            for i in range(width):
                out["%s[%d]" % (name, off + i)] = port["direction"]
    return out


def check(board: Board, pins: dict, bits: dict) -> Result:
    """Validate the pin map against the design ports (bits from port_bits())."""
    res = parse(board, pins)
    # list entries were numbered from 0: shift them to the port's LSB
    for a in res.assignments:
        if a.bus:
            idx = sorted(int(b[len(a.bus) + 1:-1]) for b in bits if b.startswith(a.bus + "[") and b.endswith("]"))
            if idx:
                a.bit = "%s[%d]" % (a.bus, idx[0] + a.index)
    _same_port_twice(res)                        # again: list entries now have the bit numbers of the port
    by_bit = {a.bit: a for a in res.assignments}
    kept = []
    for a in res.assignments:
        if a.bit not in bits:
            res.warnings.append("pin %s -> %s: no such port in the design, ignored" % (a.bit, a.pin.name))
            continue
        a.direction = bits[a.bit]
        if a.direction != "input" and a.pin.direction == "in":
            res.errors.append("%s is an %s but board pin %s (%s) is input only" % (a.bit, a.direction, a.pin.name, a.pin.where))
        for k in list(a.options):
            applies = OPTIONS[k][2]
            if (applies == "out" and a.direction == "input") or (applies == "in" and a.direction == "output"):
                res.warnings.append("pin %s: %s only applies to %sputs, ignored" % (a.bit, k, applies))
                del a.options[k]
        kept.append(a)
    res.assignments = kept
    missing = [b for b in bits if b not in by_bit]
    if missing:
        free = [p.name for p in board.pins if p.name not in {a.pin.name for a in kept} and p.direction != "in"]
        res.errors.append("port(s) without a pin in [pins]: %s.  Free board pins: %s"
                          % (", ".join(missing), ", ".join(free)))
    return res


def cst_text(board: Board, res: Result, title: str = "") -> str:
    lines = ["// generated by mkbus_gw1nz%s - do not edit, change [pins] in project.toml instead" % (" for " + title if title else ""),
             "// %s, all banks %s" % (board.device, board.io_type), ""]
    for a in res.assignments:
        p = a.pin
        attrs = ["IO_TYPE=%s" % board.io_type]
        opts = dict(a.options)
        opts.setdefault("pull", p.default_pull)
        for k, (attr, _, _) in OPTIONS.items():
            if k in opts:
                v = opts[k]
                v = ("ON" if v else "OFF") if isinstance(v, bool) else str(v).upper()
                attrs.append("%s=%s" % (attr, v))
        lines.append('IO_LOC  "%s" %d;  // %s %s (%s)' % (a.bit, p.fpga_pin, p.name, p.where, p.gowin))
        lines.append('IO_PORT "%s" %s;' % (a.bit, " ".join(attrs)))
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------
# I/O logic: DDR registers, serializers, deserializers and delays sit next to the pad, so they only
# work on pins that have them.  GW1NZ-1: the IOL6 / IOR6 pins have no I/O logic (UG289, chapter 4,
# note); nextpnr 0.11 reports "Can't place IOLOGIC".  The serializers' slow clock (PCLK, from a
# CLKDIV) does not route to IOT10A / IOT10B with nextpnr 0.11 (found by building every board pin).

IOLOGIC_CELLS = {                     # cell type -> ports facing the pad (through a buffer)
    "ODDR": ("Q0",), "ODDRC": ("Q0",), "OSER4": ("Q0",), "OSER8": ("Q0",), "OSER10": ("Q",), "OVIDEO": ("Q",),
    "OSER16": ("Q",), "IDDR": ("D",), "IDDRC": ("D",), "IDES4": ("D",), "IDES8": ("D",), "IDES10": ("D",),
    "IVIDEO": ("D",), "IDES16": ("D",), "IEM": ("D",), "IODELAY": ("DI", "DO"),
}
SERIALIZER_CELLS = {"OSER4", "OSER8", "OSER10", "OVIDEO", "OSER16"}
_BUFFERS = {"IBUF": ("I",), "OBUF": ("O",), "TBUF": ("O",), "IOBUF": ("IO",)}
_NO_SERIALIZER = ("IOT10A", "IOT10B")


def has_iologic(pin: Pin) -> bool:
    return not re.match(r"IO[LR]6[A-Z]$", pin.io)


def serializer_ok(pin: Pin) -> bool:
    return has_iologic(pin) and pin.io not in _NO_SERIALIZER


# what a pin can do, for the cockpit (Pins page, Blocks page): key -> label
FEATURES = {
    "gclk": "global clock input",
    "pll": "PLL clock input",
    "ddr_in": "DDR input, deserializer, input delay",
    "ddr_out": "DDR output",
    "ser": "serializer",
}


def io_features(pin: Pin) -> dict:
    """{feature key: (possible, reason when not)} for one board pin."""
    out_ok = pin.direction != "in"
    iol = has_iologic(pin)
    no_iol = "no I/O logic on the IOL6 / IOR6 pins of the GW1NZ-1"
    gclk = "GCLK" in pin.gowin
    return {
        "gclk": (gclk, "" if gclk else "not a dedicated clock pin (a clock still works, through general routing)"),
        "pll": ("PLL" in pin.gowin, "" if "PLL" in pin.gowin else "the PLL input is the CLK pin (oscillator)"),
        "ddr_in": (iol, "" if iol else no_iol),
        "ddr_out": (iol and out_ok, "" if iol and out_ok else ("input-only pin" if not out_ok else no_iol)),
        "ser": (serializer_ok(pin) and out_ok, "" if serializer_ok(pin) and out_ok else
                "input-only pin" if not out_ok else no_iol if not iol else
                "nextpnr cannot route the serializer clock (PCLK) to IOT10A / IOT10B"),
    }


def iologic_ports(netlist: dict, top: str) -> dict:
    """{port bit name: (cell name, cell type)} for the top ports driven by / driving I/O logic cells."""
    m = netlist.get("modules", {}).get(top)
    if not m:
        return {}
    names = {}
    for name, port in m["ports"].items():
        bits = port["bits"]
        single = len(bits) == 1 and not port.get("offset") and "upto" not in port
        for i, b in enumerate(bits):
            names[b] = name if single else "%s[%d]" % (name, port.get("offset", 0) + i)
    on_net = {}                                       # net bit -> [(cell type, connections)]
    for c in m["cells"].values():
        if c["type"] in _BUFFERS:
            for bits in c["connections"].values():
                for b in bits:
                    on_net.setdefault(b, []).append(c)
    out = {}
    for cname, c in m["cells"].items():
        pads = IOLOGIC_CELLS.get(c["type"])
        if not pads:
            continue
        for port in pads:
            for b in c["connections"].get(port, []):
                if b in names:
                    out[names[b]] = (cname, c["type"])
                for buf in on_net.get(b, []):
                    for pb in _BUFFERS[buf["type"]]:
                        for bb in buf["connections"].get(pb, []):
                            if bb in names:
                                out[names[bb]] = (cname, c["type"])
    return out


def check_iologic(board: Board, res: Result, netlist: dict, top: str) -> None:
    """Errors for I/O logic cells placed on pins that cannot have them (clear message instead of nextpnr's)."""
    users = iologic_ports(netlist, top)
    for a in res.assignments:
        if a.bit not in users:
            continue
        cell, typ = users[a.bit]
        pin = "%s (%s, %s)" % (a.pin.name, a.pin.io, a.pin.where)
        if not has_iologic(a.pin):
            ok = [p.name for p in board.pins if has_iologic(p) and (p.direction != "in" or a.direction == "input")]
            res.errors.append("port %s uses %s %s (I/O logic: DDR / serializer / delay), but pin %s has no I/O logic: on the "
                              "GW1NZ-1 the IOL6 / IOR6 pins have none.  Pins with I/O logic: %s"
                              % (a.bit, typ, cell, pin, ", ".join(ok)))
        elif typ in SERIALIZER_CELLS and not serializer_ok(a.pin):
            ok = [p.name for p in board.pins if serializer_ok(p) and p.direction != "in"]
            res.errors.append("port %s uses serializer %s %s on pin %s: nextpnr cannot route the serializer's PCLK clock "
                              "to IOT10A / IOT10B.  Pins for serializers: %s" % (a.bit, typ, cell, pin, ", ".join(ok)))
