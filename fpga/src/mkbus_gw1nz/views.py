"""Data for the cockpit's design views: schematic, chip map, waveforms.

* schematic: Yosys turns the sources into a generic netlist (adders, multiplexers, registers, ...,
  before mapping to the FPGA) that netlistsvg draws in the browser, one module at a time;
* chip map: the tile grid of the GW1NZ-1 (from Apicula's chip database) with what nextpnr placed
  in each tile, grouped by module instance;
* waveforms: a VCD reader, with a summary per screen pixel so long simulations stay fast.
"""
from __future__ import annotations

import json
import re
import threading
from array import array
from pathlib import Path

from . import checks, sv
from .board import Board
from .flow import FlowError, run
from .project import Project
from .toolchain import Toolchain

MAX_CELLS = 2000           # a module larger than this is not drawn (unreadable and slow)


# ---------------------------------------------------------------------------------------------
# schematic

def _param_value(v: str) -> str:
    m = re.fullmatch(r"(s?)(\d+)'([01xz]+)", v)
    if not m:
        return v
    bits = m[3]
    if "x" in bits or "z" in bits:
        return v
    n = int(bits, 2)
    if m[1] and bits[0] == "1":
        n -= 1 << len(bits)
    return str(n)


def display_name(name: str) -> str:
    """$paramod\\uart_tx\\CLKS_PER_BIT=s32'0..011010101 -> uart_tx(CLKS_PER_BIT=213);
    uart_tx$top.u_core.u_tx (SystemVerilog reader slang: one module per instance) -> uart_tx (u_core.u_tx)."""
    if not name.startswith("$paramod"):
        base, sep, path = name.lstrip("\\").partition("$")
        if sep and path:
            return "%s (%s)" % (base, path.split(".", 1)[1] if "." in path else path)
        return name.lstrip("\\")
    parts = name.split("\\")
    base = parts[1] if len(parts) > 1 else name
    params = []
    for p in parts[2:]:
        k, _, v = p.partition("=")
        params.append("%s=%s" % (k, _param_value(v)))
    return "%s(%s)" % (base, ", ".join(params)) if params else base


_primitive_ports: dict = {}


def primitive_ports(tc: Toolchain) -> dict:
    """{primitive: {port: direction}} from Yosys' Gowin simulation models (rPLL, OSER4, ...)."""
    share = tc.yosys_share()
    key = str(share)
    if key not in _primitive_ports:
        out = {}
        for f in ("cells_sim.v", "cells_xtra_gw1n.v"):
            path = share / "gowin" / f if share else None
            if not (path and path.exists()):
                continue
            text = re.sub(r"//[^\n]*", "", path.read_text(errors="replace"))
            for m in re.finditer(r"\bmodule\s+(\w+)\b(.*?)\bendmodule\b", text, re.S):
                ports = {}
                for d, decl in re.findall(r"\b(input|output|inout)\b([^;]*);", m[2]):
                    decl = re.sub(r"\[[^\]]*\]|\b(wire|reg|signed)\b", " ", decl)
                    for n in decl.split(","):
                        n = n.strip().split("=")[0].strip()
                        if re.fullmatch(r"\w+", n):
                            ports[n] = d
                out.setdefault(m[1], ports)
        _primitive_ports[key] = out
    return _primitive_ports[key]


def schematic(p: Project, tc: Toolchain) -> dict:
    """Generic netlist per module, for netlistsvg: {top, modules, children, too_big}."""
    p.require_sources()
    out = p.build_dir / "schematic.json"
    p.build_dir.mkdir(parents=True, exist_ok=True)
    if out.exists():
        out.unlink()
    # prep without "hierarchy -check": Gowin primitives (rPLL, ...) stay as boxes
    read = sv.read_script(p, tc, top=p.top)
    if sv.reader(p) == "slang":
        read = read.replace("read_slang ", "read_slang --best-effort-hierarchy ", 1)     # (slang flattens by default)
    script = ("%s; hierarchy -top %s; proc; opt_expr -keepdc; opt_clean; opt -noff -keepdc; "
              "wreduce -keepdc; peepopt; opt_clean; memory_collect; opt -noff -keepdc -fast; "
              "write_json -compat-int %s" % (read, p.top, p.rel(out)))
    lines: list[str] = []
    rc = run(tc.yosys() + ["-q", "-p", script], p.root, p.build_dir / "schematic.log", tc.env(), lines.append)
    if rc or not out.exists():
        msgs = checks.parse_yosys(lines)
        err = next((m for m in msgs if m["kind"] == "error"), None)
        raise FlowError("cannot draw the design: %s" % (("%s:%s: %s" % (err["file"], err["line"], err["text"]))
                                                           if err else "see build/schematic.log"))
    net = json.loads(out.read_text())
    # (blackboxes: the Gowin primitives given to the SystemVerilog reader slang are no sub-modules)
    names = {n: display_name(n) for n, mod in net["modules"].items() if not mod.get("attributes", {}).get("blackbox")}
    prims = primitive_ports(tc)
    modules, children, too_big = {}, {}, []
    for n, mod in net["modules"].items():
        if mod.get("attributes", {}).get("blackbox"):
            continue
        dn = names[n]
        kids = []
        for cell in mod.get("cells", {}).values():
            t = cell["type"]
            if t in names:
                cell["type"] = names[t]
                kids.append(names[t])
            # unconnected ports (".CLKOUTP()") would be drawn as one shared net: leave them out
            conns = {k: v for k, v in cell.get("connections", {}).items() if v}
            cell["connections"] = conns
            dirs = cell.get("port_directions") or prims.get(t, {})
            cell["port_directions"] = {k: dirs.get(k, "input") for k in conns}
        mod["attributes"] = {"top": 1}                     # netlistsvg draws the module marked top
        modules[dn] = mod
        children[dn] = sorted(set(kids))
        if len(mod.get("cells", {})) > MAX_CELLS:
            too_big.append(dn)
    return dict(top=names.get(p.top, p.top), modules=modules, children=children, too_big=too_big)


# ---------------------------------------------------------------------------------------------
# chip map

_grid: dict = {}


def chip_grid(family: str) -> dict:
    """{rows, cols, kinds: [[logic|io|bsram|pll|empty]]} from Apicula's chip database."""
    if family not in _grid:
        import importlib.resources
        from apycula.chipdb import load_chipdb
        with importlib.resources.path("apycula", "%s.msgpack.xz" % family) as path:
            db = load_chipdb(str(path))
        kinds = []
        for row in db.grid:
            line = []
            for t in row:
                bels = set(db.tiles[t].bels) if t in db.tiles else set()
                if any(b.startswith("LUT") for b in bels):
                    k = "logic"
                elif any(b.startswith("IOB") for b in bels):
                    k = "io"
                elif "BSRAM" in bels:
                    k = "bsram"
                elif any("PLL" in b for b in bels):
                    k = "pll"
                else:
                    k = "empty"
                line.append(k)
            kinds.append(line)
        _grid[family] = dict(rows=len(kinds), cols=len(kinds[0]) if kinds else 0, kinds=kinds)
    return _grid[family]


_BEL = re.compile(r"^X(\d+)Y(\d+)/(\w+)$")
_SKIP = {"GND", "VCC", "GSR", "BANDGAP"}


def chip_map(p: Project, family: str) -> dict:
    """Placement of the last build: cells per tile with their module instance, used I/O pins, resources.
    If place and route failed, no cells but the resources counted by synthesis and the failure reason."""
    pnr, synth = p.build_dir / "pnr.json", p.build_dir / "synth.json"
    grid = chip_grid(family)
    if not pnr.exists():
        if synth.exists():
            return dict(grid=grid, cells=[], groups={}, built=synth.stat().st_mtime, failed=_pnr_error(p),
                        resources=resources(p, grid, synth_counts(p, synth)))
        raise FlowError("no placement yet: build the design first")
    net = json.loads(pnr.read_text())
    mod = net["modules"][p.top] if p.top in net["modules"] else next(iter(net["modules"].values()))
    port_of_bit = {}
    for name, port in mod.get("ports", {}).items():
        width = len(port["bits"])
        for i, b in enumerate(port["bits"]):
            port_of_bit[b] = (name if width == 1 else "%s[%d]" % (name, port.get("offset", 0) + i), port["direction"])
    cells, groups = [], {}
    for name, c in mod["cells"].items():
        m = _BEL.match(c.get("attributes", {}).get("NEXTPNR_BEL", ""))
        if not m or c["type"] in _SKIP:
            continue
        x, y, bel = int(m[1]), int(m[2]), m[3]
        clean = name.lstrip("\\")
        entry = dict(x=x, y=y, bel=bel, type=c["type"], name=clean)
        if bel.startswith("IOB"):
            for bits in c.get("connections", {}).values():
                for b in bits:
                    if b in port_of_bit:
                        entry["port"], entry["dir"] = port_of_bit[b]
            entry["group"] = "I/O"
        else:
            entry["group"] = clean.split(".")[0] if "." in clean else "top"
        groups[entry["group"]] = groups.get(entry["group"], 0) + 1
        cells.append(entry)
    return dict(grid=grid, cells=cells, groups=groups, built=pnr.stat().st_mtime, failed=None,
                resources=resources(p, grid, placed_counts(grid, cells)))


def _pnr_error(p: Project) -> str | None:
    log = p.build_dir / "nextpnr.log"
    if log.exists():
        for line in log.read_text(errors="replace").splitlines():
            if "ERROR" in line:
                return line.strip()
    return None


def placed_counts(grid: dict, cells: list) -> dict:
    """Resources actually used by the placement."""
    slots = {(c["x"], c["y"], c["bel"][3:]) for c in cells if re.fullmatch(r"(LUT|ALU)\d", c["bel"])}
    return dict(source="placement",
                logic=len(slots),
                alu=sum(1 for c in cells if re.fullmatch(r"ALU\d", c["bel"])),
                dff=sum(1 for c in cells if re.fullmatch(r"DFF\d", c["bel"])),
                tiles=len({(c["x"], c["y"]) for c in cells if grid["kinds"][c["y"]][c["x"]] == "logic"}),
                io=sum(1 for c in cells if c["bel"].startswith("IOB")),
                bsram=sum(1 for c in cells if c["bel"] == "BSRAM"),
                pll=sum(1 for c in cells if "PLL" in c["bel"]))


_BSRAM_TYPES = {"SP", "SPX9", "SDP", "SDPX9", "SDPB", "SDPX9B", "DP", "DPX9", "DPB", "DPX9B", "ROM", "ROMX9", "pROM", "pROMX9"}


def synth_counts(p: Project, synth: Path) -> dict:
    """Resources the design needs, counted after synthesis (when place and route did not succeed)."""
    net = json.loads(synth.read_text())
    mod = net["modules"].get(p.top) or next(iter(net["modules"].values()))
    n = {}
    for c in mod["cells"].values():
        n[c["type"]] = n.get(c["type"], 0) + 1
    luts = sum(v for k, v in n.items() if re.fullmatch(r"LUT[1-4]", k))
    hard = {}
    for k, v in n.items():
        key = _HARD_OF_CELL.get(k) or ("RAM16SDP4" if k.startswith("RAM16") else None)
        if key:
            hard[key] = hard.get(key, 0) + v
    return dict(source="synthesis", hard=hard,
                logic=luts + n.get("ALU", 0),
                alu=n.get("ALU", 0),
                dff=sum(v for k, v in n.items() if k.startswith("DFF")),
                tiles=None,
                io=sum(v for k, v in n.items() if k in ("IBUF", "OBUF", "TBUF", "IOBUF")),
                bsram=sum(v for k, v in n.items() if k in _BSRAM_TYPES),
                pll=sum(v for k, v in n.items() if k in ("rPLL", "PLLVR")))


# hard blocks: cell type after synthesis -> resource name in nextpnr's report
_HARD_OF_CELL = {"rPLL": "rPLL", "PLLVR": "rPLL", "OSCZ": "OSCZ", "FLASH64KZ": "FLASH64KZ",
                 "ODDR": "IOLOGICO", "ODDRC": "IOLOGICO", "OSER4": "IOLOGICO", "OSER8": "IOLOGICO", "OSER10": "IOLOGICO",
                 "OSER16": "IOLOGICO", "IDDR": "IOLOGICI", "IDDRC": "IOLOGICI", "IDES4": "IOLOGICI", "IDES8": "IOLOGICI",
                 "IDES10": "IOLOGICI", "IDES16": "IOLOGICI", "IODELAY": "IOLOGICI",
                 "DCS": "DCS", "DQCE": "DQCE", "DHCEN": "DHCEN", "CLKDIV": "CLKDIV", "CLKDIV2": "CLKDIV2"}
_HARD_OF_CELL.update({k: "BSRAM" for k in _BSRAM_TYPES})
# availability on the GW1NZ-1 (from nextpnr's report), when no report exists (failed build)
GW1NZ1_AVAILABLE = {"BSRAM": 4, "RAM16SDP4": 72, "rPLL": 1, "OSCZ": 1, "FLASH64KZ": 1, "IOLOGICI": 38, "IOLOGICO": 38,
                    "DCS": 4, "DQCE": 12, "DHCEN": 12, "CLKDIV": 4, "CLKDIV2": 8}
# hard-block rows: (report key, label, hint, always shown)
HARD_ROWS = [("BSRAM", "Block RAM", "18 kbit blocks (72 kbit in total): Memory page", True),
             ("RAM16SDP4", "LUT RAM", "16 words x 4 bits each (shadow SRAM): Memory page", True),
             ("rPLL", "PLL", "clock multiplier: Blocks page", True),
             ("OSCZ", "Internal oscillator", "250 MHz / 2..128: Blocks page", True),
             ("FLASH64KZ", "User flash", "64 kbit non-volatile, for your data: Blocks page", True),
             ("IOLOGICO", "Output gearboxes / DDR", "OSER, ODDR: Blocks page", True),
             ("IOLOGICI", "Input gearboxes / DDR", "IDES, IDDR, IODELAY: Blocks page", True),
             ("DCS", "Clock selectors (DCS)", "Blocks page", False), ("DQCE", "Clock enables (DQCE)", "Blocks page", False),
             ("DHCEN", "Clock enables (DHCEN)", "Blocks page", False), ("CLKDIV", "Clock dividers (CLKDIV)", "Blocks page", False),
             ("CLKDIV2", "Clock dividers (CLKDIV2)", "Blocks page", False)]

def hard_usage(p: Project) -> dict:
    """{report key: used} of the hard blocks in the last build (report, else synthesis)."""
    from .flow import read_report
    util, _, _ = read_report(p.build_dir / "report.json")
    if util:
        return {k: u for k, (u, _a) in util.items()}
    synth = p.build_dir / "synth.json"
    return synth_counts(p, synth)["hard"] if synth.exists() else {}


# warning / alarm levels in % (carry chains need runs of consecutive tiles: they fail around 65-70 %)
LEVELS = {"logic": (70, 90), "dff": (70, 90), "alu": (50, 65), "bsram": (75, 100), "ram16sdp4": (75, 100)}


def resources(p: Project, grid: dict, used: dict) -> dict:
    """Used / available per resource, with the timing of the last build."""
    from .flow import read_report
    util, fmax, _ = read_report(p.build_dir / "report.json")
    tiles = sum(row.count("logic") for row in grid["kinds"])
    rows = [
        dict(key="logic", label="Logic (LUT positions)", used=used["logic"], total=tiles * 8,
             hint="LUT4 and adder cells share the 8 positions of each logic tile"),
        dict(key="alu", label="Adder cells (ALU)", used=used["alu"], total=tiles * 6,
             hint="+, -, counters, comparators: carry chains need runs of consecutive tiles, so they fail long before 100 %"),
        dict(key="dff", label="Flip-flops", used=used["dff"], total=tiles * 6, hint="registers"),
    ]
    if used["tiles"] is not None:
        rows.append(dict(key="tiles", label="Logic tiles occupied", used=used["tiles"], total=tiles,
                         hint="tiles with at least one cell: how spread out the design is (information)"))
    rows.append(dict(key="io", label="I/O pins (board)", used=used["io"], total=len(Board().pins), hint="user pins of this board"))
    hard_used = {k: v[0] for k, v in util.items()} if used["source"] == "placement" else used.get("hard", {})
    for key, label, hint, always in HARD_ROWS:
        total = util.get(key, (0, 0))[1] or GW1NZ1_AVAILABLE.get(key, 0)
        n = hard_used.get(key, 0)
        if total and (always or n):
            rows.append(dict(key=key.lower(), label=label, used=n, total=total, hint=hint, hard=True))
    for r in rows:
        r["levels"] = LEVELS.get(r["key"])
    leaves = [k.split(".")[-1] for k in fmax]
    timing = [dict(clock=k.split(".")[-1] if leaves.count(k.split(".")[-1]) == 1 else k,   # u_rx.clk -> clk
                   achieved=round(a, 1), target=round(t, 3),
                   margin=round(100.0 * (a - t) / t, 0) if t else None) for k, (a, t) in fmax.items()]
    return dict(rows=rows, timing=timing, source=used["source"],
                mux=sum(v[0] for k, v in util.items() if k.startswith("MUX2")))


# ---------------------------------------------------------------------------------------------
# waveforms (VCD)

# The reader streams the file and keeps the changes in compact arrays: 9 bytes per change of a 1-bit
# signal, 17 per change of a vector (see _Bits, _Words).  Measured: 40 MB file (3.5 million changes) 1.4 s and
# 130 MB of RAM in all (the reader before: 760 MB); 400 MB file 13 s and 470 MB.  Larger files than MAX_VCD
# go to GTKWave / Surfer.
MAX_VCD = 1024 * 1024 * 1024
_CHUNK = 4 * 1024 * 1024
_vcd_cache: dict = {}
_vcd_lock = threading.Lock()
_SCALAR = {c: ord(c.lower()) for c in "01xzXZ"}


class _Bits:
    """Values of a 1-bit signal: one byte each ("0", "1", "x", "z")."""
    __slots__ = ("b",)

    def __init__(self):
        self.b = bytearray()

    def __len__(self):
        return len(self.b)

    def __getitem__(self, k):
        return chr(self.b[k])

    def __iter__(self):
        return (chr(c) for c in self.b)


class _Words:
    """Values of a vector, as written in the file ("0101"): 64-bit numbers with their number of digits;
    the rare others (x / z bits, more than 64 bits, real numbers) are kept as text."""
    __slots__ = ("a", "n", "other")

    def __init__(self):
        self.a = array("Q")
        self.n = bytearray()
        self.other = {}

    def add(self, text: str) -> None:
        if len(text) <= 64:
            try:
                self.a.append(int(text, 2))
                self.n.append(len(text))
                return
            except ValueError:
                pass
        self.other[len(self.a)] = text
        self.a.append(0)
        self.n.append(0)

    def __len__(self):
        return len(self.a)

    def __getitem__(self, k):
        if k < 0:
            k += len(self.a)
        return self.other[k] if k in self.other else format(self.a[k], "0%db" % self.n[k])

    def __iter__(self):
        return (self[k] for k in range(len(self.a)))


class Vcd:
    def __init__(self, path: Path):
        self.signals = []                # [{id, name, scope, width}]
        self.changes = {}                # id -> (times: array of integers, values: _Bits or _Words)
        self.timescale = "1ns"
        self.end = 0
        self._parse(path)

    def _header(self, head: str) -> dict:
        """Declarations ($scope, $var...): fills self.signals; returns {VCD id code: [signal ids]}."""
        scope, ids = [], {}
        for kw, content in re.findall(r"\$(\w+)\s(.*?)\$end", head, re.S):
            w = content.split()
            if kw == "timescale":
                self.timescale = "".join(w)
            elif kw == "scope" and len(w) >= 2:
                scope.append(w[1])
            elif kw == "upscope" and scope:
                scope.pop()
            elif kw == "var" and len(w) >= 4:
                width, code, name = int(w[1]), w[2], w[3]
                if len(w) > 4 and w[4].startswith("["):
                    name += w[4]
                self.signals.append(dict(id=len(self.signals), code=code, name=name, scope=".".join(scope),
                                         width=width, kind=w[0]))
                ids.setdefault(code, []).append(len(self.signals) - 1)
        return ids

    def _parse(self, path: Path) -> None:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            # the declarations (small), up to "$enddefinitions $end"
            head = ""
            while "$enddefinitions" not in head:
                chunk = f.read(_CHUNK)
                if not chunk:
                    raise FlowError("%s is not a VCD file" % path.name)
                head += chunk
            head, _, rest = head.partition("$enddefinitions")
            ids = self._header(head)
            width = {}
            for code, sig_ids in ids.items():
                width[code] = max(self.signals[i]["width"] for i in sig_ids)
            times = {code: array("q") for code in ids}
            bits = {code: _Bits() for code in ids if width[code] == 1}
            words = {code: _Words() for code in ids if width[code] != 1}
            # the value changes, a piece of the file at a time: memory stays that of the arrays
            t, vector = 0, None                      # vector: a "b0101" still waiting for its id code
            scalar = _SCALAR
            while True:
                chunk = f.read(_CHUNK)
                text = rest + chunk
                if chunk:                            # keep the last, maybe cut, word for the next piece
                    cut = max(text.rfind(" "), text.rfind("\n"), text.rfind("\t"))
                    text, rest = text[:cut + 1], text[cut + 1:]
                else:
                    rest = ""
                for tok in text.split():
                    if vector is not None:
                        if tok in words:
                            times[tok].append(t)
                            words[tok].add(vector)
                        elif tok in bits:            # a vector value on a 1-bit signal: its last digit
                            times[tok].append(t)
                            bits[tok].b.append(scalar.get(vector[-1:], 120))
                        vector = None
                        continue
                    c0 = tok[0]
                    if c0 == "#":
                        try:
                            t = int(tok[1:])
                        except ValueError:
                            pass
                    elif c0 in scalar:
                        code = tok[1:]
                        if code in bits:
                            times[code].append(t)
                            bits[code].b.append(scalar[c0])
                        elif code in words:          # one digit for a whole vector (e.g. "x")
                            times[code].append(t)
                            words[code].add(c0.lower())
                    elif c0 in "bB":
                        vector = tok[1:].lower()
                    elif c0 in "rR":
                        vector = tok[1:]
                    # $dumpvars / $end / $comment... keywords are ignored
                if not chunk:
                    break
        self.end = t
        for code, sig_ids in ids.items():
            store = (times[code], bits[code] if code in bits else words[code])
            for sid in sig_ids:
                self.changes[sid] = store

    def window(self, sid: int, t0: int, t1: int, px: int) -> dict:
        """Changes of a signal in [t0, t1]; buckets (one per pixel) with several changes become "dense"
        spans, with the last value of the bucket.  Each bucket is found by bisection, so a view of the
        whole of a long simulation costs the number of pixels, not the number of changes."""
        import bisect
        ts, vs = self.changes.get(sid, ([], []))
        points, dense = [], []
        if not len(ts):
            return dict(points=points, dense=dense)
        lo = max(bisect.bisect_right(ts, t0) - 1, 0)
        hi = bisect.bisect_right(ts, t1)
        bucket = max(t1 - t0, 1) / max(px, 1)
        k = lo
        if k < hi and ts[k] < t0:                        # the value the view starts with
            points.append([ts[k], vs[k]])
            k += 1
        while k < hi:
            b = int((ts[k] - t0) // bucket)
            k2 = bisect.bisect_left(ts, t0 + (b + 1) * bucket, k, hi)      # first change after this bucket
            if k2 <= k:
                k2 = k + 1
            while k2 < hi and int((ts[k2] - t0) // bucket) == b:           # (rounding of the bucket edge)
                k2 += 1
            while k2 - 1 > k and int((ts[k2 - 1] - t0) // bucket) != b:
                k2 -= 1
            if k2 - k == 1:
                points.append([ts[k], vs[k]])
            else:
                # several changes in one pixel: a "dense" span, and the value it ends with
                start, last = ts[k], ts[k2 - 1]
                if dense and dense[-1][1] >= start - 2 * bucket:           # merge with the previous span
                    dense[-1][1] = last
                else:
                    dense.append([start, last])
                points.append([last, vs[k2 - 1]])
            k = k2
        return dict(points=points, dense=dense)


def vcd(path: Path) -> Vcd:
    if path.stat().st_size > MAX_VCD:
        raise FlowError("%s is too large for the built-in viewer (%d MB, limit %d MB): open it in GTKWave or Surfer, "
                        "or dump fewer signals / a shorter time in the testbench"
                        % (path.name, path.stat().st_size >> 20, MAX_VCD >> 20))
    key = (str(path), path.stat().st_mtime_ns)
    with _vcd_lock:                              # the page asks several times: a large file is read once
        if key not in _vcd_cache:
            _vcd_cache.clear()
            _vcd_cache[key] = Vcd(path)
        return _vcd_cache[key]
