"""Timing constraints: the project's SDC file, the clocks the tools cannot work out, and what nextpnr gets.

What the open-source flow does with timing constraints (tested with Yosys 0.71 and nextpnr 0.11):

* Yosys (synthesis) reads none: it always maps the logic for the smallest depth.
* nextpnr reads an SDC file, but only `create_clock -period [-name]` on ports, nets or cell pins
  (`set_false_path` is parsed and ignored); any other command stops it with an error.
* A clock put on an input port does not reach the flip-flops: they are clocked by the net after the
  input buffer, which then stays at nextpnr's 12 MHz default.  Nothing propagates through the rPLL,
  the oscillator or CLKDIV either.
* No input / output path is timed: the timing data has no delay for the I/O buffers (Apicula does not
  decode them), so set_input_delay / set_output_delay cannot be checked.

So the project's SDC file is kept complete (it stays valid for other tools) and every line is checked
here; the build writes its own SDC for nextpnr: one create_clock per clock, on the net that really
clocks the logic, including the board oscillator and the clocks derived from rPLL, OSCZ and CLKDIV
settings.  Input / output delays are recorded but reported as not checked.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field

BOARD_CLOCK_PIN = "CLK"
OSC_BASE_MHZ = 250.0             # GW1NZ OSCZ: 250 MHz / FREQ_DIV (also blocks.OSC_BASE)
NEXTPNR_DEFAULT_MHZ = 12.0       # what nextpnr checks a clock without constraint against

# SDC 2.1 commands (and the Tcl / Gowin report commands often found in SDC files)
SDC_COMMANDS = {
    "create_clock", "create_generated_clock", "set_clock_groups", "set_clock_latency", "set_clock_uncertainty",
    "set_clock_transition", "set_propagated_clock", "set_clock_sense", "set_sense", "set_input_delay", "set_output_delay",
    "set_false_path", "set_multicycle_path", "set_max_delay", "set_min_delay", "set_max_time_borrow", "set_disable_timing",
    "set_case_analysis", "set_input_transition", "set_load", "set_drive", "set_driving_cell", "set_fanout_load",
    "set_max_fanout", "set_max_transition", "set_max_capacitance", "set_min_capacitance", "set_operating_conditions",
    "set_wire_load_model", "set_wire_load_mode", "set_wire_load_min_block_size", "set_wire_load_selection_group",
    "set_logic_zero", "set_logic_one", "set_logic_dc", "set_ideal_latency", "set_ideal_network", "set_ideal_transition",
    "set_data_check", "set_clock_gating_check", "group_path", "set_units", "set_hierarchy_separator", "current_design",
    "current_instance", "set_max_area", "set_voltage", "set_max_dynamic_power", "set_max_leakage_power",
    "set_port_fanout_number", "set_resistance", "set_timing_derate", "set_min_pulse_width", "set_min_porosity",
    "create_voltage_area", "set_level_shifter_strategy", "set_level_shifter_threshold", "sdc_version", "set_input_jitter",
    "set_system_jitter", "set_clock_jitter", "set_max_skew", "set_bus_skew",
    # Gowin timing-constraint files may also ask for reports
    "report_timing", "report_high_fanout_nets", "report_route_congestion", "report_min_pulse_width",
    "report_max_frequency", "report_exceptions", "report_clock",
}
QUERIES = {"get_ports", "get_nets", "get_pins", "get_cells", "get_regs", "get_clocks", "all_inputs", "all_outputs",
           "all_clocks", "all_registers", "get_lib_cells", "get_libs", "list"}

# The two build flows.  "oss": Yosys / nextpnr, which use the clocks only.  "gowin": Gowin EDA, whose
# timing analysis applies the commands below (SUG940, chapter 5) and rejects the others.
FLOW_OSS, FLOW_GOWIN = "oss", "gowin"
GOWIN_SDC = {"create_clock", "create_generated_clock", "set_clock_latency", "set_clock_uncertainty", "set_clock_groups",
             "set_input_delay", "set_output_delay", "set_false_path", "set_max_delay", "set_min_delay",
             "set_multicycle_path", "set_operating_conditions", "report_timing", "report_high_fanout_nets",
             "report_route_congestion", "report_min_pulse_width", "report_max_frequency", "report_exceptions"}

# clock cells: inputs / outputs (the elaborated netlist has no port directions for primitives)
BUFFERS = {"IBUF": ("I", "O"), "BUFG": ("I", "O")}
CLOCK_CELLS = {"rPLL", "OSCZ", "CLKDIV", "CLKDIV2", "DHCEN", "DQCE", "DCS"} | set(BUFFERS)
OUTPUTS = {"rPLL": ("CLKOUT", "CLKOUTP", "CLKOUTD", "CLKOUTD3", "LOCK"), "OSCZ": ("OSCOUT",),
           "CLKDIV": ("CLKOUT",), "CLKDIV2": ("CLKOUT",), "DHCEN": ("CLKOUT",), "DQCE": ("CLKOUT",), "DCS": ("CLKOUT",),
           "IBUF": ("O",), "BUFG": ("O",)}


# clock inputs of sequential cells (synthesized: DFF*, BSRAM, IOLOGIC...; elaborated: $dff, $mem_v2...)
CLOCK_PINS = {"CLK", "CLKA", "CLKB", "CLKIN", "HCLKIN", "PCLK", "FCLK", "ICLK", "OCLK", "RD_CLK", "WR_CLK",
              "CLK0", "CLK1", "CLK2", "CLK3"}


CONSTANT_CELLS = {"GND", "VCC"}


class SdcError(Exception):
    def __init__(self, line: int, text: str):
        super().__init__("line %d: %s" % (line, text))
        self.line = line
        self.text = text


# ---------------------------------------------------------------------------------------------
# parsing (the Tcl subset SDC files use)

class Brace(str):
    """A {braced} word: literal text, no substitution."""


@dataclass
class Cmd:
    words: list                   # str / Brace / Cmd (a [bracketed] command)
    line: int
    text: str = ""

    @property
    def name(self) -> str:
        w = self.words[0] if self.words else ""
        return w if isinstance(w, str) else ""


class _Scanner:
    def __init__(self, text: str):
        self.s = text
        self.i = 0
        self.line = 1

    def peek(self, k: int = 0) -> str:
        j = self.i + k
        return self.s[j] if j < len(self.s) else ""

    def get(self) -> str:
        c = self.s[self.i]
        self.i += 1
        if c == "\n":
            self.line += 1
        return c

    def blank(self) -> None:
        while True:
            c = self.peek()
            if c in (" ", "\t", "\r"):
                self.get()
            elif c == "\\" and self.peek(1) in ("\n", "\r"):      # line continuation
                self.get()
                while self.peek() in ("\r", "\n"):
                    if self.get() == "\n":
                        break
            else:
                return

    def script(self) -> list[Cmd]:
        out = []
        while self.i < len(self.s):
            cmd = self.command(nested=False)
            if cmd:
                out.append(cmd)
        return out

    def command(self, nested: bool) -> Cmd | None:
        words: list = []
        line = self.line
        start = self.i
        while True:
            self.blank()
            c = self.peek()
            if c == "":
                if nested:
                    raise SdcError(line, "missing ] at the end of the file")
                break
            if c in "\n;":
                self.get()
                if nested:
                    continue
                if words:
                    break
                line, start = self.line, self.i
                continue
            if c == "#" and not words:
                while self.peek() not in ("", "\n"):
                    self.get()
                continue
            if c == "]":
                if nested:
                    break
                raise SdcError(self.line, "unexpected ]")
            if not words:
                line, start = self.line, self.i
            words.append(self.word(nested))
        if not words:
            return None
        return Cmd(words, line, self.s[start:self.i].strip().rstrip(";"))

    def word(self, nested: bool):
        c = self.peek()
        line = self.line
        if c == "{":
            self.get()
            depth, out = 1, []
            while True:
                if self.peek() == "":
                    raise SdcError(line, "missing } (opened here)")
                ch = self.get()
                if ch == "\\" and self.peek():
                    out.append(ch + self.get())
                    continue
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        break
                out.append(ch)
            if self.peek() not in ("", " ", "\t", "\r", "\n", ";", "]"):
                raise SdcError(line, "extra characters after a closing brace }")
            return Brace("".join(out))
        if c == '"':
            self.get()
            out = []
            while True:
                if self.peek() == "":
                    raise SdcError(line, 'missing " (opened here)')
                ch = self.get()
                if ch == "\\" and self.peek():
                    out.append(self.get())
                    continue
                if ch == '"':
                    break
                out.append(ch)
            return "".join(out)
        if c == "[":
            self.get()
            sub = self.command(nested=True)
            if self.peek() != "]":
                raise SdcError(line, "missing ]")
            self.get()
            if self.peek() not in ("", " ", "\t", "\r", "\n", ";", "]"):
                raise SdcError(line, "text glued after [...]: separate the words with a space")
            if sub is None:
                raise SdcError(line, "empty []")
            sub.line = line
            return sub
        out = []
        while True:
            ch = self.peek()
            if ch in ("", " ", "\t", "\r", "\n", ";") or (ch == "]" and nested):
                break
            if ch == "\\" and self.peek(1) not in ("", "\n", "\r"):
                self.get()
                out.append(self.get())
                continue
            if ch == "[":
                # data[3] / data[*] written without braces: take the index literally (Tcl would not)
                m = re.match(r"\[[0-9*:?]+\]", self.s[self.i:])
                if not m:
                    raise SdcError(line, "a [command] inside a word is not supported: write names with brackets in braces, e.g. {data[0]}")
                for _ in m.group(0):
                    out.append(self.get())
                continue
            out.append(self.get())
        return "".join(out)


def name_match(name: str, pattern: str) -> bool:
    """SDC name pattern: * and ? are wildcards; brackets are bus indices (data[3], data[*]), not
    character classes as in a shell pattern."""
    if "*" not in pattern and "?" not in pattern:
        return name == pattern
    rx = "".join(".*" if c == "*" else "." if c == "?" else re.escape(c) for c in pattern)
    return re.fullmatch(rx, name) is not None


def parse(text: str) -> list[Cmd]:
    """Commands of an SDC file (raises SdcError on a syntax error)."""
    return _Scanner(text).script()


# ---------------------------------------------------------------------------------------------
# the design seen by the constraints (a Yosys JSON netlist: elaborated or synthesized)

def _first(conn: dict, port: str) -> int | None:
    """First bit of a cell connection (None: unconnected or a constant)."""
    bits = conn.get(port) or [None]
    return bits[0] if isinstance(bits[0], int) else None


def _bitnames(name: str, entry: dict) -> list[str]:
    bits = entry["bits"]
    if len(bits) == 1 and not entry.get("offset") and "upto" not in entry:
        return [name]
    off = entry.get("offset", 0)
    return ["%s[%d]" % (name, off + i) for i in range(len(bits))]


class Design:
    def __init__(self, netlist: dict, top: str):
        mods = netlist.get("modules", {})
        if top not in mods:
            raise KeyError("top module %r not found" % top)
        m = mods[top]
        self.ports: dict[str, tuple[str, int]] = {}              # bit name -> (direction, bit)
        for name, port in m.get("ports", {}).items():
            for n, b in zip(_bitnames(name, port), port["bits"]):
                if isinstance(b, int):
                    self.ports[n] = (port["direction"], b)
        self.port_of_bit = {b: n for n, (_, b) in self.ports.items()}
        self.nets: dict[str, int] = {}                           # bit name -> bit
        self.names_of: dict[int, list[str]] = defaultdict(list)
        for name, net in m.get("netnames", {}).items():
            hidden = net.get("hide_name") or name.startswith("$")
            for n, b in zip(_bitnames(name, net), net["bits"]):
                if isinstance(b, int):
                    self.nets[n] = b
                    if not hidden:
                        self.names_of[b].append(n)
        for b in self.names_of:
            self.names_of[b].sort(key=lambda n: (n.count("."), len(n), n))
        self.cells = m.get("cells", {})
        self.driver: dict[int, tuple[str, str]] = {}             # bit -> (cell, port[index])
        self.loads: dict[int, list[tuple[str, str]]] = defaultdict(list)
        for cname, c in self.cells.items():
            dirs = c.get("port_directions") or {}
            outs = set(OUTPUTS.get(c["type"], ()))
            for port, bits in c.get("connections", {}).items():
                out = dirs.get(port) == "output" or (not dirs and port in outs)
                for i, b in enumerate(bits):
                    if not isinstance(b, int):
                        continue
                    pname = port if len(bits) == 1 else "%s[%d]" % (port, i)
                    if out:
                        self.driver[b] = (cname, pname)
                    else:
                        self.loads[b].append((cname, pname))

    def cell(self, path: str) -> str | None:
        for cand in (path, path.replace("/", ".")):
            if cand in self.cells:
                return cand
        return None

    def pin_bit(self, cell: str, port: str) -> int | None:
        m = re.fullmatch(r"(\w+)(?:\[(\d+)\])?", port)
        if not m or m[1] not in self.cells[cell].get("connections", {}):
            return None
        bits = self.cells[cell]["connections"][m[1]]
        i = int(m[2]) if m[2] else 0
        return bits[i] if i < len(bits) and isinstance(bits[i], int) else None

    def name_of(self, bit: int) -> str:
        if bit in self.port_of_bit:
            return self.port_of_bit[bit]
        names = self.names_of.get(bit)
        if names:
            return names[0]
        if bit in self.driver:
            cell, port = self.driver[bit]
            c = self.cells[cell]
            io = BUFFERS.get(c["type"])
            ib = _first(c.get("connections", {}), io[0]) if io else None
            if ib is not None and ib != bit:                  # unnamed buffer output: name of what it buffers
                return self.name_of(ib)
            return "%s/%s" % (cell, port)
        return "net%d" % bit

    def buffered(self, bit: int) -> list[int]:
        """The bit and the outputs of the plain buffers (IBUF, BUFG) it drives, transitively."""
        out, todo = [], [bit]
        while todo:
            b = todo.pop()
            if b in out:
                continue
            out.append(b)
            for cname, port in self.loads.get(b, []):
                c = self.cells[cname]
                io = BUFFERS.get(c["type"])
                if io and port == io[0]:
                    ob = _first(c["connections"], io[1])
                    if isinstance(ob, int):
                        todo.append(ob)
        return out


# ---------------------------------------------------------------------------------------------
# analysis

@dataclass
class Note:
    line: int | None
    kind: str             # clock (sent to nextpnr) | io (recorded) | kept (not checked) | info | warning | error
    text: str


@dataclass
class Clock:
    name: str
    period: float                 # ns
    source: str                   # sdc | generated | board | derived | virtual
    target: str = ""              # "port clk", "net fast_clk", "pin u_pll.u_pll/CLKOUT"
    line: int | None = None
    how: str = ""
    bits: list = field(default_factory=list)

    @property
    def mhz(self) -> float:
        return 1000.0 / self.period


@dataclass
class IoDelay:
    line: int
    direction: str                # input | output
    clock: str
    delay: float
    which: str                    # max | min | max/min
    ports: list
    clock_fall: bool = False


@dataclass
class Analysis:
    clocks: list = field(default_factory=list)
    io_delays: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    design: bool = False          # targets checked against a netlist
    emit: list = field(default_factory=list)      # (clock, kind, object) for nextpnr
    unclocked: list = field(default_factory=list) # (net, number of clock pins) that no clock reaches
    clock_of: dict = field(default_factory=dict)  # bit -> clock name (every net a clock reaches)
    flow: str = FLOW_OSS                          # the build flow the notes are written for
    gowin: list = field(default_factory=list)     # (line, command) in Gowin's syntax, for the Gowin flow

    @property
    def errors(self) -> list:
        return [n for n in self.notes if n.kind == "error"]

    @property
    def warnings(self) -> list:
        return [n for n in self.notes if n.kind == "warning"]

    def nextpnr_sdc(self, title: str = "") -> str:
        out = ["# generated by mkbus_gw1nz%s - do not edit: change the SDC file of the project (Constraints page)" %
               (" for " + title if title else ""),
               "# nextpnr reads only create_clock: the I/O delays and other commands of the project's SDC file are not used here.",
               ""]
        for clk, kind, obj in self.emit:
            out.append("# %s: %.6g MHz, %s" % (clk.name, clk.mhz, clk.how))
            out.append("create_clock -name {%s} -period %.6f [%s {%s}]" % (clk.name, clk.period, kind, obj))
        return "\n".join(out) + "\n"

    def gowin_sdc(self, title: str = "") -> str:
        """The SDC file given to Gowin EDA: every command Gowin supports, on the line it has in the
        project's file (so Gowin's messages point at the right line), written the way Gowin's reader
        wants it (names in braces, variables replaced), then the automatic board clock."""
        rows: dict = {}
        for line, text in self.gowin:
            while line in rows:                       # two commands on one line: the next free line
                line += 1
            rows[line] = text
        out = [rows.get(i, "") for i in range(1, max(rows, default=0) + 1)]
        out += ["", "# generated by mkbus_gw1nz%s from the SDC file of the project - do not edit (Constraints page)" %
                (" for " + title if title else "")]
        for clk in self.clocks:
            if clk.source == "board":
                out.append("# %s: %.6g MHz, %s" % (clk.name, clk.mhz, clk.how))
                out.append("create_clock -name {%s} -period %.6f [get_ports {%s}]" % (clk.name, clk.period, clk.target.split(" ", 1)[1]))
        return "\n".join(out) + "\n"

    def to_dict(self) -> dict:
        return dict(clocks=[dict(name=c.name, period=round(c.period, 6), mhz=round(c.mhz, 6), source=c.source, target=c.target,
                                 line=c.line, how=c.how) for c in self.clocks],
                    io_delays=[dict(line=d.line, direction=d.direction, clock=d.clock, delay=d.delay, which=d.which,
                                    ports=d.ports, clock_fall=d.clock_fall) for d in self.io_delays],
                    notes=[dict(line=n.line, kind=n.kind, text=n.text) for n in self.notes],
                    unclocked=[dict(net=n, pins=k) for n, k in self.unclocked],
                    design=self.design, errors=len(self.errors), warnings=len(self.warnings), flow=self.flow)


def _num(s, line: int, what: str) -> float:
    try:
        v = float(s)
    except (TypeError, ValueError):
        raise SdcError(line, "%s: %r is not a number" % (what, s))
    if not math.isfinite(v):
        raise SdcError(line, "%s: %r is not a number" % (what, s))
    return v


def _pval(params: dict, key: str, default):
    """Yosys JSON parameter: integers come as 32-bit binary strings."""
    v = params.get(key)
    if v is None:
        return default
    if isinstance(default, int) and not isinstance(default, bool):
        if isinstance(v, int):
            return v
        s = str(v).strip()
        if re.fullmatch(r"[01]{8,}", s):
            return int(s, 2)
        try:
            return int(float(s))
        except ValueError:
            return default
    return str(v).strip().strip('"')


class _Ctx:
    """State while walking the SDC file."""

    def __init__(self, design: Design | None, an: Analysis, flow: str = FLOW_OSS, prefix: str = ""):
        self.d = design
        self.an = an
        self.flow = flow
        self.prefix = prefix              # Gowin flow with a generated top level: instance path of the design
        self.vars: dict[str, str] = {}
        self.clocks: dict[str, Clock] = {}
        self.by_bit: dict[int, Clock] = {}
        self.pending: list = []           # generated clocks waiting for their source clock
        self.seen: set = set()            # warnings already given

    def note(self, line, kind, text):
        self.an.notes.append(Note(line, kind, text))

    # -- words -----------------------------------------------------------------------------------
    def subst(self, w, line: int):
        if isinstance(w, Cmd) or isinstance(w, Brace):
            return w

        def rep(m):
            name = m.group(1) or m.group(2)
            if name not in self.vars:
                raise SdcError(line, "variable $%s is not set (set %s <value> first)" % (name, name))
            return self.vars[name]
        return re.sub(r"\$\{(\w+)\}|\$(\w+)", rep, w)

    def options(self, cmd: Cmd, flags: dict) -> tuple[dict, list]:
        """Split the words after the command name into options and positional words.
        flags: option -> True (takes a value) / False (switch)."""
        opts, pos = {}, []
        words = cmd.words[1:]
        i = 0
        while i < len(words):
            w = self.subst(words[i], cmd.line)
            if isinstance(w, str) and not isinstance(w, Brace) and w.startswith("-") and not re.fullmatch(r"-[\d.]+(e-?\d+)?", w):
                key = w
                if key not in flags:
                    # unique prefixes are accepted by SDC tools (-per for -period)
                    full = [f for f in flags if f.startswith(key)]
                    if len(full) != 1:
                        raise SdcError(cmd.line, "%s: unknown option %s" % (cmd.name, w))
                    key = full[0]
                if flags[key]:
                    if i + 1 >= len(words):
                        raise SdcError(cmd.line, "%s: %s needs a value" % (cmd.name, key))
                    opts[key] = self.subst(words[i + 1], cmd.line)
                    i += 2
                else:
                    opts[key] = True
                    i += 1
                continue
            pos.append(w)
            i += 1
        return opts, pos

    # -- object queries --------------------------------------------------------------------------
    def objects(self, w, line: int, default: str = "ports") -> list[tuple[str, str, int | None]]:
        """[(kind, name, bit)] of a query ([get_ports clk]) or of plain names (taken as `default`).
        Without a design: the names, bit None."""
        if isinstance(w, Cmd):
            q = w.name
            if q not in QUERIES:
                raise SdcError(line, "[%s ...] is not supported here (use get_ports, get_nets, get_pins or get_clocks)" % q)
            if q == "all_inputs":
                return self._match("ports", ["*"], line, direction=("input", "inout"))
            if q == "all_outputs":
                return self._match("ports", ["*"], line, direction=("output", "inout"))
            if q == "all_clocks":
                return [("clock", c, None) for c in self.clocks]
            if q in ("all_registers", "get_lib_cells", "get_libs", "list"):
                raise SdcError(line, "[%s] is not supported by this checker" % q)
            opts, pats = self.options(w, {"-hierarchical": False, "-hier": False, "-nocase": False, "-regexp": False,
                                          "-quiet": False, "-of_objects": True, "-filter": True, "-hsc": True})
            if "-of_objects" in opts or "-filter" in opts or "-regexp" in opts:
                raise SdcError(line, "%s: -of_objects / -filter / -regexp are not supported by this checker" % q)
            names = []
            for p in pats:
                if isinstance(p, Cmd):
                    raise SdcError(line, "%s: nested queries are not supported" % q)
                names += p.split()
            if not names:
                raise SdcError(line, "%s: no name given" % q)
            kind = {"get_ports": "ports", "get_nets": "nets", "get_pins": "pins", "get_cells": "cells", "get_regs": "cells",
                    "get_clocks": "clocks"}[q]
            return self._match(kind, names, line, quiet="-quiet" in opts)
        names = w.split() if isinstance(w, str) else []
        return self._match(default, names, line)

    def _match(self, kind: str, names: list, line: int, direction=None, quiet=False) -> list:
        out = []
        for n in names:
            if kind == "clocks":
                hits = [c for c in self.clocks if name_match(c, n)]
                if not hits and self.flow == FLOW_GOWIN:
                    # Gowin makes the clocks of the PLL / oscillator itself, under its own names
                    if ("gwclock", n) not in self.seen:
                        self.seen.add(("gwclock", n))
                        self.note(line, "warning", "clock %s is not defined in this file. Fine if it is one that Gowin makes "
                                                   "itself (e.g. u_pll/u_pll/CLKOUT.default_gen_clk); a create_generated_clock "
                                                   "with your own -name is clearer" % n)
                    out.append(("clock", n, None))
                    continue
                if not hits:
                    raise SdcError(line, "no clock named %s (define it first with create_clock)" % n)
                out += [("clock", c, None) for c in hits]
                continue
            if self.d is None:
                out.append((kind[:-1], n, None))
                continue
            if kind == "ports":
                hits = [(p, b) for p, (dr, b) in self.d.ports.items()
                        if (name_match(p, n) or p.split("[")[0] == n) and (not direction or dr in direction)]
                what = "port"
            elif kind == "nets":
                hits = [(m, self.d.nets[m]) for m in self.d.nets if name_match(m, n) and
                        (m == n or not m.startswith("$"))]
                if not hits:
                    hits = [(m, b) for m, b in self.d.nets.items() if m.split("[")[0] == n]
                what = "net"
            elif kind == "pins":
                if "/" not in n:
                    raise SdcError(line, "get_pins %s: write the pin as <cell>/<port>, e.g. u_pll/CLKOUT" % n)
                cpath, port = n.rsplit("/", 1)
                cell = self.d.cell(cpath)
                cells = [cell] if cell else [c for c in self.d.cells if name_match(c, cpath) or
                                             name_match(c, cpath.replace("/", "."))]
                hits = []
                for c in cells:
                    b = self.d.pin_bit(c, port)
                    if b is not None:
                        hits.append(("%s/%s" % (c, port), b))
                what = "cell pin"
            else:
                hits = [(c, None) for c in self.d.cells if name_match(c, n) or name_match(c, n.replace("/", "."))]
                what = "cell"
            if not hits and not quiet and self.flow == FLOW_GOWIN and kind != "ports":
                # Gowin names the nets and cells of its own netlist (clk_d, count_0_s0, u_pll/u_pll/CLKOUT):
                # a name the open-source view does not have may still be right
                if ("gwname", n) not in self.seen:
                    self.seen.add(("gwname", n))
                    self.note(line, "warning", "%s %s is not in the design as the open-source tools see it. Gowin names the "
                                               "nets and cells of its own netlist: the Gowin build tells if the name is "
                                               "wrong" % (what, n))
                out.append((kind[:-1], n, None))
                continue
            if not hits and not quiet:
                near = self._near(kind, n)
                raise SdcError(line, "no %s named %s in the design%s" % (what, n, ". Did you mean: " + ", ".join(near) if near else ""))
            out += [(kind[:-1], h, b) for h, b in hits]
        return out

    def _near(self, kind: str, n: str) -> list:
        import difflib
        pool = {"ports": list(self.d.ports), "nets": [m for m in self.d.nets if not m.startswith("$")],
                "pins": [], "cells": list(self.d.cells)}.get(kind, [])
        return difflib.get_close_matches(n, pool, n=3, cutoff=0.6)

    # -- clocks ----------------------------------------------------------------------------------
    def add_clock(self, clk: Clock, line: int | None) -> None:
        if clk.name in self.clocks:
            old = self.clocks[clk.name]
            if old.source in ("sdc", "generated", "virtual"):
                self.note(line, "error", "clock %s is defined twice (also line %s): give each clock its own -name" % (clk.name, old.line))
                return
        for b in clk.bits:
            if b in self.by_bit and self.by_bit[b].source in ("sdc", "generated"):
                other = self.by_bit[b]
                self.note(line, "warning", "%s is already clock %s (line %s): this line replaces it" % (clk.target, other.name, other.line))
                self.clocks.pop(other.name, None)
        self.clocks[clk.name] = clk
        for b in clk.bits:
            for bb in self.d.buffered(b) if self.d else [b]:
                self.by_bit[bb] = clk


def _create_clock(ctx: _Ctx, cmd: Cmd) -> None:
    opts, pos = ctx.options(cmd, {"-period": True, "-name": True, "-waveform": True, "-add": False, "-comment": True})
    if "-period" not in opts:
        raise SdcError(cmd.line, "create_clock needs -period <ns>")
    period = _num(opts["-period"], cmd.line, "-period")
    if period <= 0:
        raise SdcError(cmd.line, "-period must be positive (nanoseconds)")
    if len(pos) > 1:
        raise SdcError(cmd.line, "create_clock: one target expected, found %d words (put several names in one [get_ports {a b}])" % len(pos))
    objs = ctx.objects(pos[0], cmd.line) if pos else []
    for kind, _, _ in objs:
        if kind not in ("port", "net", "pin"):
            raise SdcError(cmd.line, "create_clock applies to ports, nets or cell pins, not to a %s" % kind)
    extra = []
    if "-waveform" in opts:
        try:
            edges = [float(x) for x in str(opts["-waveform"]).split()]
        except ValueError:
            raise SdcError(cmd.line, "-waveform: two numbers expected, e.g. {0 5}")
        if len(edges) != 2 or not 0 <= edges[0] < edges[1] <= edges[0] + period:
            raise SdcError(cmd.line, "-waveform: rise and fall times within one period expected, e.g. {0 %g}" % (period / 2))
        if abs((edges[1] - edges[0]) - period / 2) > 1e-6 and ctx.flow == FLOW_OSS:
            extra.append("nextpnr assumes a 50 % duty cycle (the -waveform is kept for other tools)")
    if "-add" in opts and ctx.flow == FLOW_OSS:
        extra.append("-add (several clocks on one net) is not supported by nextpnr: only this clock is used")
    if not objs:
        name = opts.get("-name")
        if not name:
            raise SdcError(cmd.line, "create_clock without target needs a -name (virtual clock)")
        ctx.add_clock(Clock(str(name), period, "virtual", "virtual", cmd.line, "virtual clock (reference of I/O delays)"), cmd.line)
        ctx.note(cmd.line, "io", "virtual clock %s, %.6g MHz: reference for I/O delays, not a clock of the design" % (name, 1000 / period))
        return
    if len(objs) > 1 and "-name" in opts:
        raise SdcError(cmd.line, "-name with several targets: write one create_clock per clock")
    for kind, name, bit in objs:
        cname = str(opts.get("-name") or name)
        if ctx.d is not None and kind == "port" and ctx.d.ports[name][0] == "output":
            raise SdcError(cmd.line, "%s is an output port: a clock comes in on an input" % name)
        clk = Clock(cname, period, "sdc", "%s %s" % (kind, name), cmd.line, "SDC line %d" % cmd.line, [bit] if bit is not None else [])
        ctx.add_clock(clk, cmd.line)
    ctx.note(cmd.line, "clock", "clock %s: %.6g MHz (%.6g ns)%s" % (
        ", ".join(str(opts.get("-name") or n) for _, n, _ in objs), 1000 / period, period,
        "" if ctx.d is not None else "; target checked when the design elaborates"))
    for e in extra:
        ctx.note(cmd.line, "warning", e)


def _generated_clock(ctx: _Ctx, cmd: Cmd) -> None:
    opts, pos = ctx.options(cmd, {"-name": True, "-source": True, "-master_clock": True, "-divide_by": True,
                                  "-multiply_by": True, "-duty_cycle": True, "-invert": False, "-edges": True,
                                  "-edge_shift": True, "-add": False, "-combinational": False, "-comment": True})
    if "-source" not in opts:
        raise SdcError(cmd.line, "create_generated_clock needs -source (the pin or port of the master clock)")
    if "-edges" in opts or "-edge_shift" in opts:
        if ctx.flow == FLOW_GOWIN:
            ctx.note(cmd.line, "applied", "create_generated_clock with -edges: applied by Gowin's timing analysis (not "
                                          "listed in the clocks table)")
        else:
            ctx.note(cmd.line, "kept", "create_generated_clock with -edges is not checked: write -divide_by / -multiply_by, "
                                       "or a create_clock on the target")
        return
    div = _num(opts.get("-divide_by", 1), cmd.line, "-divide_by")
    mul = _num(opts.get("-multiply_by", 1), cmd.line, "-multiply_by")
    if div <= 0 or mul <= 0:
        raise SdcError(cmd.line, "-divide_by / -multiply_by must be positive")
    if len(pos) != 1:
        raise SdcError(cmd.line, "create_generated_clock: one target expected")
    objs = ctx.objects(pos[0], cmd.line)
    src = ctx.objects(opts["-source"], cmd.line)
    master = opts.get("-master_clock")
    if master is not None:
        master = ctx.objects(master, cmd.line, default="clocks")[0][1]
    ctx.pending.append((cmd, opts, objs, src, master, div, mul))
    ctx.note(cmd.line, "clock", "generated clock %s: source / %g x %g%s" % (
        opts.get("-name") or ", ".join(n for _, n, _ in objs), div, mul,
        " (converted to a create_clock for nextpnr)" if ctx.flow == FLOW_OSS else ""))


def _resolve_generated(ctx: _Ctx) -> bool:
    progress = False
    for item in list(ctx.pending):
        cmd, opts, objs, src, master, div, mul = item
        base = None
        if master:
            base = ctx.clocks.get(master)
        elif ctx.d is not None:
            for _, _, b in src:
                if b is not None and b in ctx.by_bit:
                    base = ctx.by_bit[b]
                    break
        else:
            names = [n for _, n, _ in src]
            base = next((c for c in ctx.clocks.values() if c.target.split(" ", 1)[-1] in names), None)
        if base is None:
            continue
        ctx.pending.remove(item)
        progress = True
        period = base.period * div / mul
        for kind, name, bit in objs:
            cname = str(opts.get("-name") or name)
            ctx.add_clock(Clock(cname, period, "generated", "%s %s" % (kind, name), cmd.line,
                                "SDC line %d: %s x %g / %g" % (cmd.line, base.name, mul, div), [bit] if bit is not None else []), cmd.line)
    return progress


def _io_delay(ctx: _Ctx, cmd: Cmd) -> None:
    opts, pos = ctx.options(cmd, {"-clock": True, "-clock_fall": False, "-max": False, "-min": False, "-rise": False,
                                  "-fall": False, "-add_delay": False, "-reference_pin": True, "-level_sensitive": False,
                                  "-source_latency_included": False, "-network_latency_included": False, "-comment": True})
    direction = "input" if cmd.name == "set_input_delay" else "output"
    if len(pos) != 2:
        raise SdcError(cmd.line, "%s: <delay> <ports> expected" % cmd.name)
    delay = _num(pos[0], cmd.line, "delay")
    clock = ""
    if "-clock" in opts:
        clock = ctx.objects(opts["-clock"], cmd.line, default="clocks")[0][1]
    else:
        ctx.note(cmd.line, "warning", "%s without -clock: the delay has no reference clock" % cmd.name)
    ports = ctx.objects(pos[1], cmd.line)
    for kind, name, _ in ports:
        if kind != "port":
            raise SdcError(cmd.line, "%s applies to ports, not to a %s" % (cmd.name, kind))
        if ctx.d is not None:
            dr = ctx.d.ports[name][0]
            if dr != "inout" and dr != direction:
                raise SdcError(cmd.line, "%s is an %s port: %s applies to %s ports" % (name, dr, cmd.name, direction))
    for kind, name, bit in ports:
        clk = ctx.by_bit.get(bit) if bit is not None else None
        if clk is not None and clk.source != "virtual":
            ctx.note(cmd.line, "warning", "%s carries clock %s: I/O delays are for the data pins of an interface" % (name, clk.name))
    which = "max" if "-max" in opts and "-min" not in opts else "min" if "-min" in opts and "-max" not in opts else "max/min"
    names = [n for _, n, _ in ports]
    ctx.an.io_delays.append(IoDelay(cmd.line, direction, clock, delay, which, names, "-clock_fall" in opts))
    ctx.note(cmd.line, "io", "%s delay %g ns (%s) on %s, clock %s: %s" % (
        direction, delay, which, ", ".join(names), clock or "?",
        "checked by Gowin's timing analysis" if ctx.flow == FLOW_GOWIN else
        "recorded, not checked by the open-source tools (no timing data for the I/O buffers)"))


def _derive(ctx: _Ctx) -> None:
    """Clocks of the rPLL / OSCZ / CLKDIV / clock gates outputs, from their settings."""
    d = ctx.d
    for _ in range(32):
        progress = _resolve_generated(ctx)
        for cname, c in d.cells.items():
            t = c["type"]
            if t not in CLOCK_CELLS or t in BUFFERS:
                continue
            conn, prm = c.get("connections", {}), c.get("parameters", {})

            def inp(port):
                b = _first(conn, port)
                return ctx.by_bit.get(b) if isinstance(b, int) else None

            outs = []                                        # (port, period, how)
            if t == "rPLL":
                src = inp("CLKIN")
                if not src:
                    continue
                if any(str(_pval(prm, k, "false")).lower() == "true" for k in ("DYN_IDIV_SEL", "DYN_FBDIV_SEL")):
                    if ("dyn", cname) not in ctx.seen:
                        ctx.seen.add(("dyn", cname))
                        ctx.note(None, "warning", "rPLL %s has dynamic dividers: its output frequency is not known before run time; "
                                                  "write a create_clock on its outputs with the highest frequency used" % cname)
                    continue
                idiv, fbdiv, sdiv = _pval(prm, "IDIV_SEL", 0), _pval(prm, "FBDIV_SEL", 0), _pval(prm, "DYN_SDIV_SEL", 2)
                fclkin = _pval(prm, "FCLKIN", "100.0")
                try:
                    if abs(float(fclkin) - src.mhz) > src.mhz * 1e-3 and ("fclkin", cname) not in ctx.seen:
                        ctx.seen.add(("fclkin", cname))
                        ctx.note(None, "warning", "rPLL %s: FCLKIN = %s MHz but its input clock %s is %.6g MHz: set FCLKIN to the real "
                                                  "input frequency (the PLL settings depend on it)" % (cname, fclkin, src.name, src.mhz))
                except ValueError:
                    pass
                byp = lambda k: str(_pval(prm, k, "false")).lower() == "true"
                p_out = src.period if byp("CLKOUT_BYPASS") else src.period * (idiv + 1) / (fbdiv + 1)
                p_p = src.period if byp("CLKOUTP_BYPASS") else p_out
                how = "rPLL %s from %s: x %d / %d" % (cname, src.name, fbdiv + 1, idiv + 1)
                outs += [("CLKOUT", p_out, how), ("CLKOUTP", p_p, how + " (phase output)")]
                dsrc = p_p if str(_pval(prm, "CLKOUTD_SRC", "CLKOUT")).upper() == "CLKOUTP" else p_out
                if byp("CLKOUTD_BYPASS"):
                    outs.append(("CLKOUTD", src.period, "rPLL %s CLKOUTD bypass: %s" % (cname, src.name)))
                elif sdiv > 0:
                    outs.append(("CLKOUTD", dsrc * sdiv, how + ", CLKOUTD / %d" % sdiv))
                d3src = p_p if str(_pval(prm, "CLKOUTD3_SRC", "CLKOUT")).upper() == "CLKOUTP" else p_out
                outs.append(("CLKOUTD3", d3src * 3, how + ", CLKOUTD3 / 3"))
            elif t == "OSCZ":
                div = _pval(prm, "FREQ_DIV", 100)
                if div <= 0:
                    continue
                outs.append(("OSCOUT", 1000.0 * div / OSC_BASE_MHZ, "internal oscillator %s: %g MHz / %d (+-5 %%)" % (cname, OSC_BASE_MHZ, div)))
            elif t in ("CLKDIV", "CLKDIV2"):
                src = inp("HCLKIN")
                if not src:
                    continue
                try:
                    div = 2.0 if t == "CLKDIV2" else float(_pval(prm, "DIV_MODE", "2"))
                except ValueError:
                    continue
                outs.append(("CLKOUT", src.period * div, "%s %s: %s / %g" % (t, cname, src.name, div)))
            elif t in ("DHCEN", "DQCE"):
                src = inp("CLKIN")
                if src:
                    outs.append(("CLKOUT", src.period, "%s %s: gated %s" % (t, cname, src.name)))
            elif t == "DCS":
                srcs = [s for s in (inp("CLK%d" % i) for i in range(4)) if s]
                if srcs:
                    fast = min(srcs, key=lambda s: s.period)
                    outs.append(("CLKOUT", fast.period, "DCS %s: fastest of its inputs (%s)" % (cname, fast.name)))
            for port, period, how in outs:
                b = _first(conn, port)
                if not isinstance(b, int):
                    continue
                cur = ctx.by_bit.get(b)
                if cur is not None:
                    if cur.source in ("sdc", "generated") and abs(cur.period - period) > period * 1e-3 and ("cmp", b) not in ctx.seen:
                        ctx.seen.add(("cmp", b))
                        ctx.note(cur.line, "warning", "clock %s: %.6g MHz here, but the %s settings give %.6g MHz" % (
                            cur.name, cur.mhz, how.split(" from")[0].split(":")[0], 1000 / period))
                    continue
                if not d.loads.get(b):                       # output not used
                    continue
                name = d.name_of(b)
                while name in ctx.clocks:
                    name += "_"
                ctx.add_clock(Clock(name, period, "derived", "%s %s/%s" % ("pin", cname, port), None, how, [b]), None)
                progress = True
        if not progress:
            break


def _gowin_word(ctx: _Ctx, w, line: int) -> str:
    """One word of a command the way Gowin's SDC reader wants it: [get_ports {a b}], variables replaced."""
    if isinstance(w, Cmd):
        parts, names = [w.name], []
        for x in w.words[1:]:
            x = ctx.subst(x, line)
            if isinstance(x, Cmd):
                raise SdcError(line, "%s: nested queries are not supported" % w.name)
            if not isinstance(x, Brace) and x.startswith("-"):
                parts.append(x)
            else:
                names += [_prefixed(ctx, w.name, n) for n in str(x).split()]
        if names:
            parts.append("{%s}" % " ".join(names))
        return "[%s]" % " ".join(parts)
    w = ctx.subst(w, line)
    return "{%s}" % w if isinstance(w, Brace) or w == "" or re.search(r"\s", w) else w


def _prefixed(ctx: _Ctx, query: str, name: str) -> str:
    """A name of a query for Gowin, below the instance path of the generated top level (if any): cells,
    pins and nets; clocks that Gowin derives itself (hierarchical names), not the ones of the file."""
    if not ctx.prefix:
        return name
    if query in ("get_cells", "get_pins", "get_nets") or (query == "get_clocks" and "/" in name and name not in ctx.clocks):
        return ctx.prefix + name
    return name


def _gowin_cmd(ctx: _Ctx, cmd: Cmd) -> str:
    return " ".join([cmd.name] + [_gowin_word(ctx, w, cmd.line) for w in cmd.words[1:]])


def analyse(text: str, design: Design | None = None, board_clock: tuple[str, float] | None = None,
            flow: str = FLOW_OSS, prefix: str = "") -> Analysis:
    """Check an SDC file.  design: the netlist the names are checked against (None: syntax and values only).
    board_clock: (top-level port on the board oscillator pin, MHz), constrained automatically if the file does not.
    flow: the build flow, which decides what each command is worth ("oss": the clocks go to nextpnr, the
    rest is kept; "gowin": Gowin's timing analysis applies the commands it supports).
    prefix: Gowin flow, instance path of the design under a generated top level ("inst/"), added to the
    cell / pin / net names given to Gowin."""
    an = Analysis(design=design is not None, flow=flow)
    ctx = _Ctx(design, an, flow, prefix)
    gowin = flow == FLOW_GOWIN
    later = []                            # I/O delays: checked once every clock (derived ones too) is known
    try:
        cmds = parse(text)
    except SdcError as e:
        an.notes.append(Note(e.line, "error", e.text))
        return an
    for cmd in cmds:
        name = cmd.name
        errors_before = len(an.notes)
        try:
            if not name:
                raise SdcError(cmd.line, "a command name is expected first")
            if name == "set":
                if len(cmd.words) != 3 or isinstance(cmd.words[2], Cmd):
                    raise SdcError(cmd.line, "set <variable> <value> expected (expressions are not supported)")
                ctx.vars[cmd.words[1]] = ctx.subst(cmd.words[2], cmd.line)
                continue
            if name == "create_clock":
                _create_clock(ctx, cmd)
            elif name == "create_generated_clock":
                _generated_clock(ctx, cmd)
            elif name in ("set_input_delay", "set_output_delay"):
                later.append((cmd, dict(ctx.vars)))
            elif name == "set_units":
                opts, _ = ctx.options(cmd, {"-time": True, "-capacitance": True, "-resistance": True, "-voltage": True,
                                            "-current": True, "-power": True})
                if "-time" in opts and str(opts["-time"]).lower() not in ("ns", "1ns"):
                    raise SdcError(cmd.line, "only nanoseconds are supported (set_units -time ns)")
                ctx.note(cmd.line, "info", "units: times in ns")
            elif name in ("sdc_version", "current_design"):
                ctx.note(cmd.line, "info", "%s: noted" % name)
            elif gowin and name in GOWIN_SDC:
                ctx.note(cmd.line, "applied", "%s: applied by Gowin's timing analysis" % name)
            elif gowin and name in SDC_COMMANDS:
                ctx.note(cmd.line, "warning", "%s is not supported by Gowin's timing analysis: left out of the build "
                                              "(kept in the file for other tools)" % name)
            elif name == "set_false_path":
                ctx.note(cmd.line, "kept", "false path: kept for other tools, not applied (nextpnr ignores false paths); "
                                           "a crossing between unrelated clocks is still reported")
            elif name in SDC_COMMANDS:
                ctx.note(cmd.line, "kept", "%s: kept for other tools, not checked by the open-source tools" % name)
            elif name in QUERIES or name == "expr":
                raise SdcError(cmd.line, "%s alone does nothing: use it inside a command, e.g. create_clock ... [get_ports clk]" % name
                               if name != "expr" else "expressions are not supported: write the number")
            else:
                near = __import__("difflib").get_close_matches(name, sorted(SDC_COMMANDS), n=1)
                raise SdcError(cmd.line, "unknown SDC command %s%s" % (name, " (did you mean %s?)" % near[0] if near else ""))
            if gowin and name in GOWIN_SDC and name not in ("set_input_delay", "set_output_delay") and \
                    not any(n.kind == "error" for n in an.notes[errors_before:]):
                an.gowin.append((cmd.line, _gowin_cmd(ctx, cmd)))
        except SdcError as e:
            an.notes.append(Note(e.line, "error", e.text))
    # board oscillator: constrained automatically when the file does not
    if board_clock and design is not None:
        port, mhz = board_clock
        bits = [design.ports[port][1]] if port in design.ports else []
        if bits:
            mine = ctx.by_bit.get(bits[0])
            if mine is None:
                name = port if port not in ctx.clocks else port + "_osc"
                ctx.add_clock(Clock(name, 1000.0 / mhz, "board", "port " + port, None,
                                    "board oscillator X1 (pin CLK), automatic", bits), None)
            elif abs(mine.mhz - mhz) > mhz * 1e-3:
                ctx.note(mine.line, "warning", "port %s is on the board oscillator (%.6g MHz), but clock %s says %.6g MHz" % (
                    port, mhz, mine.name, mine.mhz))
    elif board_clock and gowin:
        # no netlist to look at (a design Yosys cannot read): the clock of the oscillator port is still added
        port, mhz = board_clock
        if not any(c.target == "port " + port for c in ctx.clocks.values()):
            ctx.add_clock(Clock(port if port not in ctx.clocks else port + "_osc", 1000.0 / mhz, "board", "port " + port, None,
                                "board oscillator X1 (pin CLK), automatic"), None)
    if design is not None:
        _derive(ctx)
    else:
        while _resolve_generated(ctx):
            pass
    for cmd, variables in later:
        ctx.vars = variables
        try:
            _io_delay(ctx, cmd)
            if gowin:
                an.gowin.append((cmd.line, _gowin_cmd(ctx, cmd)))
        except SdcError as e:
            an.notes.append(Note(e.line, "error", e.text))
    for cmd, opts, objs, src, master, div, mul in ctx.pending:
        an.notes.append(Note(cmd.line, "error" if design is not None else "info",
                             "generated clock: no clock found at its -source %s" % ", ".join(n for _, n, _ in src)
                             if design is not None else "generated clock: computed when the design elaborates"))
    an.clocks = list(ctx.clocks.values())
    an.clock_of = {b: c.name for b, c in ctx.by_bit.items()}
    if design is not None:
        an.unclocked = _unclocked(design, ctx.by_bit)
        for net, k in an.unclocked:
            an.notes.append(Note(None, "warning", "net %s clocks %d cell input(s) but no clock constraint reaches it: %s.  "
                                                  "Add a create_clock on it, or better keep one clock and use a clock enable"
                                                  % (net, k, "Gowin then checks that logic against its default frequency only"
                                                     if gowin else "nextpnr does not time that logic")))
    # what nextpnr gets: each clock on the nets that clock the logic (after the input buffers)
    if design is not None:
        for clk in an.clocks:
            for b in clk.bits:
                for bb in design.buffered(b):
                    if bb in design.driver:
                        cell, port = design.driver[bb]
                        an.emit.append((clk, "get_pins", "%s/%s" % (cell, port)))
                    elif bb in design.port_of_bit:
                        if len(design.buffered(b)) == 1:          # no input buffer (elaborated netlist)
                            an.emit.append((clk, "get_ports", design.port_of_bit[bb]))
                    else:
                        an.emit.append((clk, "get_nets", design.name_of(bb)))
    an.notes.sort(key=lambda n: (n.line is None, n.line or 0))
    return an


def _unclocked(d: Design, by_bit: dict) -> list:
    """Nets driving clock pins that no clock reaches (a counter output used as a clock, a data pin...)."""
    count: dict = defaultdict(int)
    for b, loads in d.loads.items():
        if b in by_bit:
            continue
        drv = d.driver.get(b)
        if drv is None and b not in d.port_of_bit:
            continue                                          # undriven
        if drv is not None and d.cells[drv[0]]["type"] in CONSTANT_CELLS:
            continue                                          # tied to 0 / 1: an unused clock pin
        for cname, port in loads:
            c = d.cells[cname]
            if port.split("[")[0] in CLOCK_PINS and c["type"] not in BUFFERS:
                count[b] += 1
    out = []
    for b, k in count.items():
        if b in d.port_of_bit and any(bb in by_bit for bb in d.buffered(b)):
            continue
        out.append((d.name_of(b), k))
    return sorted(out)


CONSTRAINING = re.compile(r"constraining clock net '([^']+)' to ([\d.]+) MHz")


def constrained_nets(log_text: str) -> dict:
    """{net: MHz} of the clocks nextpnr constrained (its log)."""
    return {m[1]: float(m[2]) for m in CONSTRAINING.finditer(log_text)}


def starter(port: str | None, mhz: float) -> str:
    """Contents of a new SDC file."""
    lines = ["# Timing constraints (SDC) of this project.",
             "# The build sends the clocks to nextpnr (place and route); the clocks of the rPLL, OSCZ and CLKDIV are",
             "# worked out from their settings.  I/O delays and other commands are kept for other tools but not",
             "# checked by the open-source tools.  Times in nanoseconds.",
             ""]
    if port:
        lines += ["# board oscillator X1 on pin CLK: %g MHz" % mhz,
                  "create_clock -name %s -period %.4f [get_ports {%s}]" % (port.split("[")[0], 1000.0 / mhz, port)]
    else:
        lines += ["# no port on the oscillator pin CLK yet; example:",
                  "# create_clock -name clk -period %.4f [get_ports {clk}]" % (1000.0 / mhz)]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------------------------
# clock domain crossings (nextpnr does not check them: it only prints a delay after placement)

def _is_comb(t: str) -> bool:
    return t.startswith(("LUT", "MUX2", "ALU", "MULT", "$_", "INV")) or t in ("$and", "$or", "$xor", "$not", "$mux", "$add")


def _base(name: str) -> str:
    return name.split("[")[0]


def crossings(d: Design, clock_of: dict, max_visit: int = 4000) -> list[dict]:
    """Signals entering a flip-flop from another clock domain, or from outside (pins, PLL lock), grouped
    by register.  Each group: src, src_kind (clock | input | async), dest clock, register, bits,
    synchronized (2 flip-flops in a row, nothing in between), logic (gates before the first flip-flop)."""
    regs = {n: c for n, c in d.cells.items() if c["type"].startswith("DFF")}

    def clock_name(b):
        if b is None:
            return None
        if b in clock_of:
            return clock_of[b]
        return d.name_of(b) + " (untimed)"

    def reg_clock(cname):
        return clock_name(_first(d.cells[cname].get("connections", {}), "CLK"))

    def q_name(cname):
        b = _first(d.cells[cname].get("connections", {}), "Q")
        return d.name_of(b) if b is not None else cname

    hits = []                     # (dest reg, pin, src kind, src name, src label, through logic)
    for rname, c in regs.items():
        dest = reg_clock(rname)
        for pin, bits in c.get("connections", {}).items():
            if pin == "CLK" or (c.get("port_directions", {}).get(pin) == "output") or pin == "Q":
                continue
            todo = [(b, 0) for b in bits if isinstance(b, int)]
            seen = set()
            while todo and len(seen) < max_visit:
                b, depth = todo.pop()
                if b in seen:
                    continue
                seen.add(b)
                drv = d.driver.get(b)
                if drv is None:
                    if b in d.port_of_bit:
                        hits.append((rname, pin, "input", d.port_of_bit[b], "pin " + d.port_of_bit[b], depth > 0))
                    continue
                cell = d.cells[drv[0]]
                t = cell["type"]
                if t in CONSTANT_CELLS:
                    continue
                if t.startswith("DFF"):
                    src = reg_clock(drv[0])
                    if src != dest:
                        hits.append((rname, pin, "clock", src, q_name(drv[0]), depth > 0))
                    continue
                if t in BUFFERS:
                    ib = _first(cell.get("connections", {}), BUFFERS[t][0])
                    if ib is not None and ib in d.port_of_bit:
                        hits.append((rname, pin, "input", d.port_of_bit[ib], "pin " + d.port_of_bit[ib], depth > 0))
                    elif ib is not None:
                        todo.append((ib, depth))
                    continue
                if _is_comb(t):
                    dirs = cell.get("port_directions", {})
                    for ip, ibits in cell.get("connections", {}).items():
                        if dirs.get(ip, "input") == "input":
                            todo += [(x, depth + 1) for x in ibits if isinstance(x, int)]
                    continue
                # other blocks: a RAM output belongs to the RAM clock, anything else is asynchronous (PLL LOCK...)
                clk_bits = [_first(cell.get("connections", {}), p) for p in cell.get("connections", {}) if p in CLOCK_PINS]
                clk_bits = [x for x in clk_bits if x is not None and x in clock_of]
                if clk_bits and t != "rPLL":
                    src = clock_of[clk_bits[0]]
                    if src != dest:
                        hits.append((rname, pin, "clock", src, "%s %s" % (t, drv[0]), depth > 0))
                else:
                    hits.append((rname, pin, "async", "%s %s" % (t, drv[1]), "%s %s/%s" % (t, drv[0], drv[1]), depth > 0))
    # synchronizer: the register takes the signal directly on D, and its Q goes only, directly, to D of
    # flip-flops of the same clock
    loads_of = d.loads

    def synchronized(rname):
        q = _first(regs[rname].get("connections", {}), "Q")
        loads = loads_of.get(q, [])
        if not loads:
            return False
        dest = reg_clock(rname)
        return all(l[0] in regs and l[1] == "D" and reg_clock(l[0]) == dest for l in loads)

    groups: dict = {}
    for rname, pin, kind, src, label, logic in hits:
        dest = reg_clock(rname)
        reg = q_name(rname)
        key = (kind, src, dest, _base(reg))
        g = groups.setdefault(key, dict(src_kind=kind, src=src, dest=dest, register=_base(reg), bits=set(), sources=set(),
                                        pins=set(), logic=False, sync_bits=set(), src_line=""))
        g["bits"].add(reg)
        g["sources"].add(label)
        g["pins"].add(pin)
        g["logic"] = g["logic"] or logic or pin != "D"
        if pin == "D" and synchronized(rname):
            g["sync_bits"].add(reg)
        src_attr = regs[rname].get("attributes", {}).get("src", "")
        if src_attr and not g["src_line"]:
            g["src_line"] = src_attr
    out = []
    for g in groups.values():
        n = len(g["bits"])
        sync = len(g["sync_bits"]) == n
        if g["src_kind"] == "clock":
            if n > 1:
                verdict, level = ("bus of %d bits from another clock: synchronizing each bit does not keep the word "
                                  "consistent; use a handshake, a FIFO, or Gray code for a counter" % n), "bad"
            elif g["logic"]:
                verdict, level = ("logic between the clock domains: glitches can be captured; register the signal in "
                                  "its own clock first, then synchronize it"), "bad"
            elif sync:
                verdict, level = "2-flip-flop synchronizer", "ok"
            else:
                verdict, level = ("one flip-flop only: it can go metastable; add a second flip-flop in %s" % g["dest"]), "bad"
        else:
            if sync and not g["logic"]:
                verdict, level = "synchronized (2 flip-flops)", "ok"
            elif sync:
                verdict, level = ("synchronized, with logic before the first flip-flop: fine for a reset or a level "
                                  "(gate glitches may be captured)"), "info"
            else:
                verdict, level = ("sampled directly by %s: fine only if the signal is synchronous to this clock "
                                  "(e.g. data clocked by your own output clock); otherwise synchronize it with 2 flip-flops"
                                  % ("logic" if g["logic"] else "one flip-flop")), "info"
        out.append(dict(src_kind=g["src_kind"], src=g["src"], dest=g["dest"], register=g["register"],
                        bits=sorted(g["bits"]), sources=sorted(g["sources"])[:8], pins=sorted(g["pins"]),
                        verdict=verdict, level=level, src_attr=g["src_line"]))
    order = {"bad": 0, "info": 1, "ok": 2}
    out.sort(key=lambda g: (order[g["level"]], g["src_kind"] != "clock", g["dest"] or "", g["register"]))
    return out
