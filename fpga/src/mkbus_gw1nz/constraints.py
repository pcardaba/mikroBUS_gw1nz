"""Pin map of a project -> checked .cst file for nextpnr.

The [pins] table of project.toml maps top-level ports to board pins:

    clk   = "CLK"                                   # board name
    led   = { pin = "IOT10A", drive = 12 }          # with I/O options
    leds  = ["J4.1", "J4.2", "J4.3"]                # bus: bit 0, 1, 2 (from the port's LSB)
    "bus[3]" = "IOT17A"                             # one bit of a bus
    rst_n = { tie = 1 }                             # input without a pin: fixed logic 0 or 1
    sel   = ["J4.2", { tie = 0 }]                   # bus: bit 0 on a pin, bit 1 tied to 0

A top-level output (or inout) that has no entry is not connected: the build takes it out of the design,
and the logic that only drives it is removed.  An input needs a pin or a tie (else its value is unknown).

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
class Tie:
    bit: str                 # input port bit given a fixed value instead of a pin
    value: int               # 0 or 1
    bus: str | None = None
    index: int = 0
    direction: str = ""


@dataclass
class Result:
    assignments: list = field(default_factory=list)
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    twice: set = field(default_factory=set)      # port bits already reported as assigned to two pins
    ties: list = field(default_factory=list)         # Tie: inputs with a fixed value
    unconnected: list = field(default_factory=list)  # output / inout bits without an entry (known after check())

    @property
    def trimmed(self) -> bool:
        """The design is changed at its top level for the build (ports removed or tied)."""
        return bool(self.ties or self.unconnected)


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


def _parse_tie(bit: str, entry: dict, res: Result):
    if "pin" in entry or len(entry) > 1:
        res.errors.append("pin %s: tie = ... is instead of a pin and takes no I/O option (got %s)"
                          % (bit, ", ".join(sorted(entry))))
        return None
    v = entry["tie"]
    if isinstance(v, bool) or v not in (0, 1):
        res.errors.append("pin %s: tie = %r not allowed (allowed: 0, 1)" % (bit, v))
        return None
    return Tie(bit, int(v))


def _parse_entry(board: Board, bit: str, entry, res: Result):
    if isinstance(entry, dict) and "tie" in entry:
        return _parse_tie(bit, entry, res)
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


def _what(x) -> str:
    return "tie = %d" % x.value if isinstance(x, Tie) else "board pin %s" % x.pin.name


def _same_port_twice(res: Result) -> None:
    """A port bit given two pins (or a pin and a tie), e.g. leds = [...] together with "leds[0]" = ...:
    the .cst would place it twice."""
    seen = {}
    for a in res.assignments + res.ties:
        if a.bit in seen and a.bit not in res.twice:
            res.twice.add(a.bit)
            first = seen[a.bit]
            if isinstance(first, Tie) or isinstance(a, Tie):
                res.errors.append("port %s is assigned twice: %s and %s" % (a.bit, _what(first), _what(a)))
            else:
                res.errors.append("port %s is assigned to two board pins: %s and %s" % (a.bit, first.pin.name, a.pin.name))
        seen.setdefault(a.bit, a)


def parse(board: Board, pins: dict) -> Result:
    """Expand and validate the [pins] table (without knowledge of the design)."""
    res = Result()

    def add(a):
        (res.ties if isinstance(a, Tie) else res.assignments).append(a)

    for port, entry in pins.items():
        if isinstance(entry, list):
            for i, e in enumerate(entry):
                a = _parse_entry(board, "%s[%d]" % (port, i), e, res)
                if a:
                    a.bus, a.index = port, i
                    add(a)
        else:
            a = _parse_entry(board, port, entry, res)
            if a:
                add(a)
    used = {}
    for a in res.assignments:
        if a.pin.name in used:
            res.errors.append("board pin %s (%s) is assigned twice: %s and %s" % (a.pin.name, a.pin.where, used[a.pin.name], a.bit))
        used[a.pin.name] = a.bit
    _same_port_twice(res)
    return res


_SPLIT_BIT = re.compile(r".+\[\d+\]")


def bit_names(name: str, entry: dict) -> list[str]:
    """Names of the bits of a port (or net) of a Yosys JSON netlist, in netlist order (LSB first):
    "led", or "d[4]", "d[5]"... An ascending range ([0:3]) has its highest index first.  A bit split
    off a bus by `splitnets -ports` is a one-bit port already named "d[5]" (Yosys keeps an offset)."""
    width = len(entry["bits"])
    off = entry.get("offset", 0)
    if width == 1 and ((not off and "upto" not in entry) or _SPLIT_BIT.fullmatch(name)):
        return [name]
    if entry.get("upto"):
        return ["%s[%d]" % (name, off + width - 1 - i) for i in range(width)]
    return ["%s[%d]" % (name, off + i) for i in range(width)]


def port_bits(netlist: dict, top: str) -> dict:
    """{bit name: direction} of the top module of a Yosys JSON netlist."""
    mods = netlist.get("modules", {})
    if top not in mods:
        raise KeyError("top module %r not found in the netlist (modules: %s)" % (top, ", ".join(sorted(mods))))
    out = {}
    for name, port in mods[top]["ports"].items():
        names = bit_names(name, port)
        for b in reversed(names) if port.get("upto") else names:      # (lowest index first, for the lists)
            out[b] = port["direction"]
    return out


def check(board: Board, pins: dict, bits: dict) -> Result:
    """Validate the pin map against the design ports (bits from port_bits())."""
    res = parse(board, pins)
    # list entries were numbered from 0: shift them to the port's LSB
    for a in res.assignments + res.ties:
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
    ties = []
    for t in res.ties:
        if t.bit not in bits:
            res.warnings.append("pin %s -> tie = %d: no such port in the design, ignored" % (t.bit, t.value))
            continue
        t.direction = bits[t.bit]
        if t.direction != "input":
            res.errors.append("%s is an %s: only an input can be tied to a fixed value (tie = %d). Leave an %s out "
                              "of [pins] to leave it unconnected" % (t.bit, t.direction, t.value, t.direction))
        ties.append(t)
    res.ties = ties
    given = set(by_bit) | {t.bit for t in ties}
    taken = {a.pin.name for a in kept}
    inputs = [b for b, d in bits.items() if b not in given and d == "input"]
    if inputs:
        free = [p.name for p in board.pins if p.name not in taken]
        res.errors.append("input(s) without a pin in [pins]: %s.  Give each one a board pin, or a fixed value: "
                          "%s = { tie = 0 } (or 1).  Free board pins: %s"
                          % (", ".join(inputs), _key(inputs[0]), ", ".join(free)))
    res.unconnected = [b for b, d in bits.items() if b not in given and d != "input"]
    if res.unconnected:
        res.warnings.append("%s without a pin: not connected (the build removes %s and the logic that only drives %s)"
                            % (", ".join(res.unconnected), "it" if len(res.unconnected) == 1 else "them",
                               "it" if len(res.unconnected) == 1 else "them"))
    inouts = [b for b in res.unconnected if bits[b] == "inout"]
    if inouts:
        res.warnings.append("inout %s without a pin: what the design reads from %s is undefined"
                            % (", ".join(inouts), "it" if len(inouts) == 1 else "them"))
    return res


def _key(bit: str) -> str:
    """A port bit as a [pins] key: "rst_n", or "sel[1]" in quotes."""
    return bit if re.fullmatch(r"[A-Za-z0-9_-]+", bit) else '"%s"' % bit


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
# Ports without a pin.  A .cst file cannot say "not connected": nextpnr stops on a port without
# IO_LOC ("Unconstrained IO") and Gowin places it on a pin of its own choice (a random header pin
# driven).  So the build changes the top level instead:
# * open-source flow: Yosys deletes the ports before synthesis (a bus with some bits left out is split
#   into one-bit ports "d[0]", "d[1]"...) and drives the tied inputs with their constant;
# * Gowin flow: GowinSynthesis cannot delete ports, so a generated Verilog top level (WRAP_MODULE)
#   instantiates the design as WRAP_INST and leaves those ports open or tied.  Gowin then names every
#   instance WRAP_INST/...: the SDC file given to Gowin gets the prefix, the reports lose it (unwrap).

WRAP_MODULE = "mkbus_wrapper"
WRAP_INST = "mkbus_user_top"
_UNWRAP = re.compile(r"(?<![\w/\\$.])%s/" % WRAP_INST)


def unwrap(text: str) -> str:
    """Gowin report text without the wrapper's instance prefix (names as in the user's design)."""
    return _UNWRAP.sub("", text)


def _sel(name: str) -> str:
    """A name in a Yosys selection: * ? [ ] \\ are pattern characters there."""
    return re.sub(r"([\[\]*?\\])", r"\\\1", name)


def yosys_trim(res: Result, netlist: dict, top: str) -> list[str]:
    """Yosys commands, after `hierarchy; proc` and before synthesis, that remove the unconnected output
    bits from the top level and tie the inputs given a fixed value (res from check(); netlist: the
    elaborated design, for the port widths).  [] when the pin map gives every port a pin."""
    if not res.trimmed:
        return []
    ports = netlist["modules"][top]["ports"]
    wire = {}                                  # bit name -> (port, name of its wire once split)
    for name, port in ports.items():
        names = bit_names(name, port)
        for b in names:
            wire[b] = (name, b if len(names) > 1 else name)
    bits = res.unconnected + [t.bit for t in res.ties]
    split = sorted({wire[b][0] for b in bits if len(ports[wire[b][0]]["bits"]) > 1})
    t = _sel(top)
    cmds = ["splitnets -ports " + " ".join("%s/w:%s" % (t, _sel(s)) for s in split)] if split else []
    cmds.append("delete -port " + " ".join("%s/w:%s" % (t, _sel(wire[b][1])) for b in bits))
    if res.ties:
        cmds += ["cd %s" % top] + ["connect -set %s 1'%d" % (wire[x.bit][1], x.value) for x in res.ties] + ["cd .."]
    return cmds


def fix_split_ports(netlist: dict, top: str) -> bool:
    """After yosys_trim: the one-bit ports split off a bus keep the bit's offset in the JSON netlist, so
    nextpnr would name "d[5]" as "d[5][5]".  Drops it (in place); True if anything changed."""
    m = netlist.get("modules", {}).get(top)
    changed = False
    for section in ("ports", "netnames"):
        for name, e in (m or {}).get(section, {}).items():
            if len(e.get("bits", ())) == 1 and _SPLIT_BIT.fullmatch(name) and ("offset" in e or "upto" in e):
                e.pop("offset", None)
                e.pop("upto", None)
                changed = True
    return changed


def port_ranges(netlist: dict, top: str) -> list[tuple]:
    """[(port, direction, (left, right) or None for a scalar)] of the top module, in declaration order."""
    out = []
    for name, port in netlist["modules"][top]["ports"].items():
        w, off = len(port["bits"]), port.get("offset", 0)
        if w == 1 and not off and "upto" not in port:
            out.append((name, port["direction"], None))
        else:
            out.append((name, port["direction"], (off, off + w - 1) if port.get("upto") else (off + w - 1, off)))
    return out


def _vid(name: str) -> str:
    """A Verilog identifier, escaped when needed (\\d[3] with its closing space)."""
    return name if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_$]*", name) else "\\%s " % name


def wrapper_verilog(res: Result, ports: list[tuple], top: str) -> str:
    """Verilog top level for the Gowin flow: instantiates `top` as WRAP_INST with the mapped bits as its
    own ports, the unconnected outputs left open and the tied inputs at their value.  ports: from
    port_ranges() (or vhdl.port_ranges()).  Raises ValueError for what cannot be wrapped."""
    mapped = {a.bit for a in res.assignments}
    tied = {t.bit: t.value for t in res.ties}
    decl, body, conns = [], [], []
    vdir = {"input": "input", "output": "output", "inout": "inout"}
    for name, d, rng in ports:
        if rng is None:
            if name in mapped:
                decl.append("%s wire %s" % (vdir[d], _vid(name)))
                conns.append(".%s(%s)" % (_vid(name), _vid(name)))
            else:
                conns.append(".%s(%s)" % (_vid(name), "1'b%d" % tied[name] if name in tied else ""))
            continue
        left, right = rng
        idx = range(min(rng), max(rng) + 1)
        bit = lambda i: "%s[%d]" % (name, i)                                        # noqa: E731
        on = [i for i in idx if bit(i) in mapped]
        if len(on) == len(idx):                                     # the whole bus has pins
            decl.append("%s wire [%d:%d] %s" % (vdir[d], left, right, _vid(name)))
            conns.append(".%s(%s)" % (_vid(name), _vid(name)))
            continue
        if not on and not any(bit(i) in tied for i in idx):        # the whole bus left open
            conns.append(".%s()" % _vid(name))
            continue
        runs = [i for i in on if i - 1 not in on]
        if len(runs) == 1:                                          # one block of pins: a smaller bus
            lo, hi = on[0], on[-1]
            decl.append("%s wire [%d:%d] %s" % (vdir[d], hi if left >= right else lo, lo if left >= right else hi, _vid(name)))
            ref = lambda i: "%s[%d]" % (_vid(name), i)                              # noqa: E731
        else:                                                       # scattered: one port per bit
            decl += ["%s wire %s" % (vdir[d], _vid(bit(i))) for i in on]
            ref = lambda i: _vid(bit(i))                                            # noqa: E731
        if d == "inout":                       # (assign is one-way) a concatenation of nets, left bit first
            nc = _vid("mkbus_nc_" + name)
            body.append("wire [%d:%d] %s;" % (left, right, nc))
            order = range(left, right - 1, -1) if left >= right else range(left, right + 1)
            conns.append(".%s({%s})" % (_vid(name), ", ".join(ref(i) if i in on else "%s[%d]" % (nc, i) for i in order)))
            continue
        inner = _vid("mkbus_" + name)
        body.append("wire [%d:%d] %s;" % (left, right, inner))
        conns.append(".%s(%s)" % (_vid(name), inner))
        for i in on:
            body.append("assign %s = %s[%d];" % (ref(i), inner, i) if d == "output" else
                        "assign %s[%d] = %s;" % (inner, i, ref(i)))
        for i in idx:
            if bit(i) in tied:
                body.append("assign %s[%d] = 1'b%d;" % (inner, i, tied[bit(i)]))
    out = ["// generated by mkbus_gw1nz - do not edit: the top level %s with the ports of [pins] only" % top,
           "// (outputs without a pin left open, inputs with tie = 0/1 at that value)",
           "module %s (" % WRAP_MODULE, ",\n".join("    " + x for x in decl), ");"]
    out += ["    " + x for x in body]
    out += ["    %s %s (" % (_vid(top), WRAP_INST), ",\n".join("        " + c for c in conns), "    );", "endmodule", ""]
    return "\n".join(out)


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
        for n, b in zip(bit_names(name, port), port["bits"]):
            names[b] = n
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
