"""Hard blocks of the GW1NZ-1 and memory generator, for the cockpit's "Blocks" and "Memory" pages.

Memories are generated as plain, documented Verilog that Yosys maps onto the FPGA's RAM by itself
(block RAM, LUT RAM or flip-flops): the code simulates as it is (no vendor model needed), Yosys
picks the block configuration and cascades blocks for large memories, and the cost is measured by
synthesizing the generated module alone.

The other hard blocks (PLL, oscillator, user flash, I/O gearboxes, clock control) are offered as
ready-to-use wrapper modules or as instantiation templates read from Yosys' own Gowin cell
definitions.  Wrappers include a simulation model (between `ifndef SYNTHESIS / `endif) when the
primitive has none, so a testbench still sees a clock.
"""
from __future__ import annotations

import json
import math
import re
import tempfile
from pathlib import Path

from .flow import SYNTH, FlowError, run
from .toolchain import Toolchain

HEADER = "// mkbus_gw1nz:%s %s\n"          # first line of generated files: kind + parameters (to edit them again)


def _ident(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name or ""):
        raise FlowError("%r is not a valid Verilog module name (letters, digits, _; not starting with a digit)" % name)
    return name


def parse_header(text: str) -> tuple[str, dict] | None:
    m = re.match(r"// mkbus_gw1nz:(\w+) (\{.*\})\s*$", text.splitlines()[0] if text else "")
    if not m:
        return None
    try:
        return m[1], json.loads(m[2])
    except ValueError:
        return None


# ---------------------------------------------------------------------------------------------
# memories

MEM_KINDS = {
    "sp": "single-port RAM (one address for read and write)",
    "sdp": "simple dual-port RAM (one write port, one read port)",
    "tdp": "true dual-port RAM (two read/write ports)",
    "rom": "ROM (contents from a file)",
}
MEM_IMPL = {"auto": None, "block": "block", "lut": "distributed", "logic": "logic"}


def memory(params: dict) -> dict:
    """Verilog for a memory: {module, instance, files: {path: text}, summary}."""
    p = dict(params)
    name = _ident(p.get("name", "ram"))
    kind = p.get("kind", "sp")
    if kind not in MEM_KINDS:
        raise FlowError("unknown memory kind %r" % kind)
    depth, width = int(p.get("depth", 1024)), int(p.get("width", 8))
    if not (2 <= depth <= 65536) or not (1 <= width <= 256):
        raise FlowError("depth must be 2..65536 words and width 1..256 bits")
    impl = p.get("impl", "auto")
    if impl not in MEM_IMPL:
        raise FlowError("unknown implementation %r" % impl)
    async_read = bool(p.get("async_read")) and impl in ("lut", "logic") and kind in ("sp", "sdp", "rom")
    out_reg = bool(p.get("out_reg")) and not async_read
    mode = p.get("write_mode", "write_first" if kind == "tdp" else "read_first")
    if kind == "tdp" and mode == "read_first":
        raise FlowError("true dual-port block RAM cannot return the old data during a write on this FPGA: "
                        "choose write-first or no-change")
    # reading an address while it is written (same clock, other port): defined result costs logic
    rw_check = bool(p.get("rw_check")) and kind in ("sdp", "tdp")
    two_clocks = bool(p.get("two_clocks")) and kind in ("sdp", "tdp")
    enable = bool(p.get("enable"))
    init = bool(p.get("init")) or kind == "rom"
    aw = max(1, math.ceil(math.log2(depth)))
    hexfile = "mem/%s.hex" % name
    latency = 0 if async_read else (2 if out_reg else 1)
    p.update(name=name, kind=kind, depth=depth, width=width, impl=impl, async_read=async_read, out_reg=out_reg,
             write_mode=mode, two_clocks=two_clocks, enable=enable, init=init, rw_check=rw_check)

    style = MEM_IMPL[impl]
    attrs = []
    if style:
        attrs.append('%s = "%s"' % ("rom_style" if kind == "rom" else "ram_style", style))
    if kind in ("sdp", "tdp") and not rw_check:
        attrs.append("no_rw_check")        # read and write of one address in the same cycle: result undefined
    attr = "(* %s *) " % ", ".join(attrs) if attrs else ""
    ports: list[tuple] = []            # (direction, width, name, comment)
    body: list[str] = []
    dout_names: list[str] = []
    q = "_q" if out_reg else ""        # with an output register the memory reads into <dout>_q

    def clocked(clock, lines, enable_sig=None):
        out = ["    always @(posedge %s) begin" % clock]
        if enable_sig:
            out += ["        if (%s) begin" % enable_sig] + ["    " + l for l in lines] + ["        end"]
        else:
            out += lines
        return out + ["    end"]

    def read_write(clock, we, addr, din, dout, enable_sig):
        if mode == "write_first":
            lines = ["        if (%s) begin" % we, "            mem[%s] <= %s;" % (addr, din),
                     "            %s <= %s;   // write-first: new data on the output" % (dout, din),
                     "        end else begin", "            %s <= mem[%s];" % (dout, addr), "        end"]
        elif mode == "no_change":
            lines = ["        if (%s) mem[%s] <= %s;" % (we, addr, din),
                     "        else %s <= mem[%s];   // no-change: output kept while writing" % (dout, addr)]
        else:
            lines = ["        if (%s) mem[%s] <= %s;" % (we, addr, din),
                     "        %s <= mem[%s];   // read-first: old data during a write" % (dout, addr)]
        return clocked(clock, lines, enable_sig)

    lat = "combinational" if async_read else "%d clock%s after the address" % (latency, "s" if latency > 1 else "")
    if kind in ("sp", "rom"):
        if not (async_read and kind == "rom"):
            ports.append(("input", 1, "clk", "clock"))
        if enable:
            ports.append(("input", 1, "en", "clock enable"))
        if kind == "sp":
            ports += [("input", 1, "we", "write enable"), ("input", aw, "addr", "word address"), ("input", width, "din", "data to write")]
        else:
            ports.append(("input", aw, "addr", "word address"))
        ports.append(("output", width, "dout", "read data, " + lat))
        dout_names = ["dout"]
        en = "en" if enable else None
        if kind == "sp" and async_read:
            body += clocked("clk", ["        if (we) mem[addr] <= din;"], en) + ["    assign dout = mem[addr];"]
        elif kind == "sp":
            body += read_write("clk", "we", "addr", "din", "dout" + q, en)
        elif async_read:
            body += ["    assign dout = mem[addr];"]
        else:
            body += clocked("clk", ["        dout%s <= mem[addr];" % q], en)
    elif kind == "sdp":
        wclk, rclk = ("clk_w", "clk_r") if two_clocks else ("clk", "clk")
        ports.append(("input", 1, wclk, "write clock" if two_clocks else "clock"))
        if two_clocks and not async_read:
            ports.append(("input", 1, rclk, "read clock"))
        if enable:
            ports.append(("input", 1, "en", "clock enable"))
        ports += [("input", 1, "we", "write enable"), ("input", aw, "waddr", "write address"), ("input", width, "din", "data to write"),
                  ("input", aw, "raddr", "read address"), ("output", width, "dout", "read data, " + lat.replace("address", "read address"))]
        dout_names = ["dout"]
        en = "en" if enable else None
        body += clocked(wclk, ["        if (we) mem[waddr] <= din;"], en)
        body += ["    assign dout = mem[raddr];"] if async_read else clocked(rclk, ["        dout%s <= mem[raddr];" % q], en)
    else:  # tdp
        for s_ in ("a", "b"):
            clock = "clk_" + s_ if two_clocks else "clk"
            if two_clocks or s_ == "a":
                ports.append(("input", 1, clock, "port %s clock" % s_.upper() if two_clocks else "clock"))
            if enable:
                ports.append(("input", 1, "en_" + s_, "port %s clock enable" % s_.upper()))
            ports += [("input", 1, "we_" + s_, "port %s write enable" % s_.upper()), ("input", aw, "addr_" + s_, "port %s address" % s_.upper()),
                      ("input", width, "din_" + s_, "port %s data to write" % s_.upper()),
                      ("output", width, "dout_" + s_, "port %s read data, %s" % (s_.upper(), lat))]
            dout_names.append("dout_" + s_)
            body += read_write(clock, "we_" + s_, "addr_" + s_, "din_" + s_, "dout_%s%s" % (s_, q), ("en_" + s_) if enable else None)
    if out_reg:
        regs = []
        for dn in dout_names:
            clock = ("clk_r" if kind == "sdp" else "clk_" + dn[-1]) if two_clocks else "clk"
            regs.append("    reg [%d:0] %s_q;" % (width - 1, dn) if width > 1 else "    reg %s_q;" % dn)
            body += ["    always @(posedge %s) %s <= %s_q;   // output register: one more clock, better timing" % (clock, dn, dn)]
        body = regs + body
    port_lines = []
    for i, (d, w, n, c) in enumerate(ports):
        typ = "wire" if d == "input" or async_read else "reg"
        decl = "%s %s %s%s" % (d, typ, "[%d:0] " % (w - 1) if w > 1 else "", n)
        port_lines.append("    %-34s// %s" % (decl + ("," if i < len(ports) - 1 else ""), c))
    head = HEADER % ("memory", json.dumps(p, sort_keys=True))
    doc = ["// %s: %s, %d words x %d bits (%d bits)" % (name, MEM_KINDS[kind], depth, width, depth * width),
           "// Generated by the mkbus_gw1nz cockpit (Memory page).  Plain Verilog: Yosys maps it onto the FPGA's",
           "// %s; it simulates as it is.  Read latency: %s." % (
               {"auto": "RAM (block RAM or LUT RAM, its choice)", "block": "block RAM", "lut": "LUT RAM (shadow SRAM)",
                "logic": "flip-flops"}[impl],
               "combinational" if async_read else "%d clock cycle%s" % (latency, "s" if latency > 1 else ""))]
    if init:
        doc.append("// Initial contents: INIT_FILE, one hexadecimal word per line (%s by default)." % hexfile)
    if kind in ("sdp", "tdp") and not rw_check:
        doc.append("// Reading an address in the cycle it is written (from the other port) returns undefined data.")
    lines = [head.rstrip("\n")] + doc + ["module %s #(" % name,
             "    parameter INIT_FILE = \"%s\"" % (hexfile if init else ""),
             ") ("] + port_lines + [");", "    %sreg [%d:0] mem [0:%d];" % (attr, width - 1, depth - 1)]
    if init:
        lines += ["    initial if (INIT_FILE != \"\") $readmemh(INIT_FILE, mem);"]
    lines += body + ["endmodule", ""]
    module = "\n".join(lines)
    # instance
    names = [n for _, _, n, _ in ports]
    inst = ["%s u_%s (" % (name, name)] + ["    .%-8s(%s)%s" % (n, n, "," if i < len(names) - 1 else "")
                                           for i, n in enumerate(names)] + [");"]
    files = {"rtl/%s.v" % name: module}
    if init:
        files[hexfile] = "\n".join(["%0*x" % (math.ceil(width / 4), 0)] * depth) + "\n"
    return dict(module=module, instance="\n".join(inst), files=files, latency=latency,
                summary="%s, %d x %d bits" % (MEM_KINDS[kind], depth, width))


def estimate(text: str, top: str, tc: Toolchain, extra_files: dict | None = None) -> dict:
    """Synthesize one generated module alone: FPGA cells it needs (BSRAM, RAM16, LUT4, DFF, ...)."""
    with tempfile.TemporaryDirectory(prefix="mkbus_est_", dir=None) as d:
        d = Path(d)
        (d / "m.v").write_text(text)
        for rel, content in (extra_files or {}).items():
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            if rel.endswith(".hex"):          # an all-zero ROM would be optimized away: use varied contents
                words = content.split()
                digits = len(words[0]) if words else 1
                content = "\n".join("%0*x" % (digits, (i * 2654435761 >> 7) % (16 ** digits)) for i in range(len(words))) + "\n"
            (d / rel).write_text(content)
        lines: list[str] = []
        rc = run(tc.yosys() + ["-q", "-p", "read_verilog -sv m.v; %s -top %s -json out.json" % (SYNTH, top)],
                 d, d / "est.log", tc.env(), lines.append)
        if rc or not (d / "out.json").exists():
            raise FlowError("estimate failed: %s" % next((l for l in lines if "ERROR" in l), "see the log"))
        net = json.loads((d / "out.json").read_text())
    cells = {}
    for c in net["modules"][top]["cells"].values():
        cells[c["type"]] = cells.get(c["type"], 0) + 1
    bsram = sum(v for k, v in cells.items() if k in ("SP", "SPX9", "SDP", "SDPB", "SDPX9B", "DP", "DPB", "DPX9B", "pROM", "pROMX9"))
    lutram = sum(v for k, v in cells.items() if k.startswith("RAM16"))
    luts = sum(v for k, v in cells.items() if re.fullmatch(r"LUT[1-4]", k))
    dffs = sum(v for k, v in cells.items() if k.startswith("DFF"))
    return dict(cells=cells, bsram=bsram, lutram=lutram, luts=luts, dffs=dffs)


# ---------------------------------------------------------------------------------------------
# hard blocks

def _prim_sources(tc: Toolchain) -> list[Path]:
    share = tc.yosys_share()
    return [share / "gowin" / f for f in ("cells_sim.v", "cells_xtra_gw1n.v")] if share else []


def primitive(name: str, tc: Toolchain) -> dict:
    """Ports and parameters of a Gowin primitive, from Yosys' cell definitions."""
    for path in _prim_sources(tc):
        if not path.exists():
            continue
        text = re.sub(r"//[^\n]*", "", path.read_text(errors="replace"))
        m = re.search(r"\bmodule\s+%s\b(.*?)\bendmodule\b" % re.escape(name), text, re.S)
        if not m:
            continue
        body = m[1]
        ports = []
        for d, rng, names in re.findall(r"\b(input|output|inout)\b\s*(?:wire|reg)?\s*(\[[^\]]*\])?\s*([^;]*);", body):
            for n in names.split(","):
                n = n.strip().split("=")[0].strip()
                if re.fullmatch(r"\w+", n):
                    ports.append(dict(dir=d, range=rng.replace(" ", ""), name=n))
        params = [dict(name=k, default=v.strip()) for k, v in re.findall(r"\bparameter\s+(?:integer\s+|\[[^\]]*\]\s*)?(\w+)\s*=\s*([^;,\n)]+)", body)]
        return dict(name=name, ports=ports, params=params)
    raise FlowError("primitive %s not found in the Yosys Gowin library" % name)


# parameters of Yosys' simulation models that are internal (state encodings), not settings of the block
_INTERNAL_PARAMS = {"FLASH64KZ": None}       # None: all of them
# defaults of this board instead of the generic ones of the cell library
_BOARD_PARAMS = {"rPLL": {"FCLKIN": '"24.576"', "DEVICE": '"GW1NZ-1"'}}


def template(name: str, tc: Toolchain) -> str:
    """Instantiation template of a primitive, ready to copy, every port commented from blockdocs."""
    from .blockdocs import DOCS, pin_docs
    pr = primitive(name, tc)
    if name in _INTERNAL_PARAMS:
        skip = _INTERNAL_PARAMS[name]
        pr["params"] = [] if skip is None else [p for p in pr["params"] if p["name"] not in skip]
    doc = DOCS.get({"rPLL": "pll", "OSCZ": "osc", "FLASH64KZ": "flash"}.get(name, name), {})
    pins, sets = pin_docs(doc), {}
    for keys, values, _ in doc.get("settings", []):
        for k in keys.split(","):
            sets[k.strip()] = values
    out = ["// %s %s" % ("Wiring rules:" if i == 0 else "             ", r) for i, r in enumerate(doc.get("rules", []))]
    if pr["params"]:
        out.append("%s #(" % name)
        for i, p in enumerate(pr["params"]):
            value = _BOARD_PARAMS.get(name, {}).get(p["name"], p["default"])
            line = "    .%-16s(%s)%s" % (p["name"], value, "," if i < len(pr["params"]) - 1 else "")
            out.append(line.ljust(40) + ("  // " + sets[p["name"]] if sets.get(p["name"]) else ""))
        out.append(") u_%s (" % name.lower())
    else:
        out.append("%s u_%s (" % (name, name.lower()))
    for i, p in enumerate(pr["ports"]):
        line = "    .%-16s()%s" % (p["name"], "," if i < len(pr["ports"]) - 1 else " ")
        desc = pins.get(p["name"], "")
        out.append(line.ljust(40) + "  // %s%s%s" % (p["dir"], " " + p["range"] if p["range"] else "", ": " + desc if desc else ""))
    out.append(");")
    return "\n".join(out)


# rPLL: dynamic VCO divider codes (UG286 table 5-6) and the options of the generator
ODSEL_CODE = {2: "111111", 4: "111110", 8: "111100", 16: "111000", 32: "110000", 48: "101000", 64: "100000",
              80: "011000", 96: "010000", 112: "001000", 128: "000000"}
PLL_DEFAULTS = dict(name="pll", mhz=98.304, lock=True, outp=False, phase=0, duty=8, outd=False, sdiv=8, d_src="CLKOUT",
                    outd3=False, d3_src="CLKOUT", reset=False, power_down=False, dyn_phase=False, dyn_div=False)


def _pll_params(params: dict) -> dict:
    p = dict(PLL_DEFAULTS)
    p.update({k: v for k, v in params.items() if k in PLL_DEFAULTS})
    p["name"] = _ident(p["name"])
    try:
        p["mhz"] = float(p["mhz"])
        for k in ("phase", "duty", "sdiv"):
            p[k] = int(p[k])
    except (TypeError, ValueError):
        raise FlowError("the PLL frequency, phase, duty and divider must be numbers")
    for k in ("lock", "outp", "outd", "outd3", "reset", "power_down", "dyn_phase", "dyn_div"):
        p[k] = bool(p[k]) and str(p[k]).lower() not in ("0", "false", "off")
    if not 0 <= p["phase"] <= 15:
        raise FlowError("CLKOUTP phase: 0..15 steps of 22.5 degrees")
    if not 2 <= p["duty"] <= 14:
        raise FlowError("CLKOUTP duty cycle: 2/16 .. 14/16")
    if p["sdiv"] % 2 or not 2 <= p["sdiv"] <= 128:
        raise FlowError("CLKOUTD divider: an even number from 2 to 128")
    for k in ("d_src", "d3_src"):
        if p[k] not in ("CLKOUT", "CLKOUTP"):
            raise FlowError("%s must be CLKOUT or CLKOUTP" % k)
    if p["dyn_phase"] and not p["outp"]:
        raise FlowError("dynamic phase / duty acts on CLKOUTP: enable the CLKOUTP output")
    return p


def pll(params: dict, tc: Toolchain, fin: float) -> dict:
    """rPLL wrapper: dividers from Apicula's calculator, the outputs and control inputs asked for
    (every port of the rPLL except the external feedback), and a simulation model."""
    from .flow import pll as calc
    p = _pll_params(params)
    name, fout = p["name"], p["mhz"]
    with tempfile.TemporaryDirectory(prefix="mkbus_pll_") as d:
        out = Path(d) / "pll.v"
        from .board import Board
        calc(Board(), tc, fout, out, "pll", fin, log=lambda _l: None)
        text = out.read_text()
    vals = {k: int(v) for k, v in re.findall(r"\.(IDIV_SEL|FBDIV_SEL|ODIV_SEL)\((\d+)\)", text)}
    got = re.search(r"Achieved output frequency:\s*([\d.]+)", text)
    if len(vals) < 3 or not got:
        raise FlowError("the PLL calculator found no setting for %g MHz" % fout)
    achieved = float(got[1])
    idiv, fbdiv, odiv = vals["IDIV_SEL"], vals["FBDIV_SEL"], vals["ODIV_SEL"]
    vco = achieved * odiv
    usep = p["outp"] or (p["outd"] and p["d_src"] == "CLKOUTP") or (p["outd3"] and p["d3_src"] == "CLKOUTP")
    f_d, f_d3 = achieved / p["sdiv"], achieved / 3
    deg = p["phase"] * 22.5

    # ports of the wrapper: (direction, range, name, comment, instance connection)
    ports = [("input", "", "clock_in", "%g MHz (the board oscillator: pin CLK)" % fin, "clk")]
    if p["reset"]:
        ports.append(("input", "", "reset", "1: restart the PLL (asynchronous: any source; needed after changing the input clock or the dividers)", "1'b0"))
    if p["power_down"]:
        ports.append(("input", "", "power_down", "1: PLL stopped, all outputs 0 (asynchronous level)", "1'b0"))
    if p["dyn_div"]:
        ports += [("input", "[5:0] ", "idiv_sel", "input divider - 1 (0..63): clock_out = %g MHz x (fbdiv_sel+1) / (idiv_sel+1); change from one register, then reset" % fin,
                   "6'd%d" % idiv),
                  ("input", "[5:0] ", "fbdiv_sel", "feedback divider - 1 (0..63), the multiplier", "6'd%d" % fbdiv),
                  ("input", "[5:0] ", "odsel", "VCO divider code: VCO = clock_out x ODIV must stay in 400..800 MHz (codes below)",
                   "6'b%s" % ODSEL_CODE[odiv])]
    if p["dyn_phase"]:
        ports += [("input", "[3:0] ", "phase", "clock_phase rising edge: n x 22.5 degrees; change phase/duty/fine_delay together, from one register", "4'd%d" % p["phase"]),
                  ("input", "[3:0] ", "duty", "clock_phase falling edge, in 16ths: duty = ((duty - phase) mod 16) / 16",
                   "4'd%d" % ((p["phase"] + p["duty"]) % 16)),
                  ("input", "[3:0] ", "fine_delay", "clock_phase extra delay, about 0.125 ns per step", "4'd0")]
    ports.append(("output", "", "clock_out", "%g MHz" % achieved, "clk_fast"))
    if p["outp"]:
        ports.append(("output", "", "clock_phase", "%g MHz, %s" % (achieved, "phase and duty from the inputs" if p["dyn_phase"] else
                      "shifted %g degrees, duty %d/16" % (deg, p["duty"])), "clk_phase"))
    if p["outd"]:
        ports.append(("output", "", "clock_div", "%.6g MHz (%s / %d)" % (f_d, p["d_src"], p["sdiv"]), "clk_div"))
    if p["outd3"]:
        ports.append(("output", "", "clock_div3", "%.6g MHz (%s / 3)" % (f_d3, p["d3_src"]), "clk_div3"))
    if p["lock"]:
        ports.append(("output", "", "locked", "1 when locked; asynchronous and may glitch: synchronize it (2 flip-flops) before use", "locked"))
    has = {x[2] for x in ports}
    decl = []
    for i, (d, rng, n, c, _) in enumerate(ports):
        decl.append(("    %-6s wire %s%s%s" % (d, rng, n, "," if i < len(ports) - 1 else "")).ljust(36) + " // " + c)

    prm = ['.FCLKIN("%g"), .DEVICE("GW1NZ-1")' % fin, ".IDIV_SEL(%d), .FBDIV_SEL(%d), .ODIV_SEL(%d)" % (idiv, fbdiv, odiv)]
    if usep:
        prm.append('.PSDA_SEL("%s"), .DUTYDA_SEL("%s")' % (format(p["phase"], "04b"), format(p["duty"], "04b")))
    if p["outd"]:
        prm.append('.DYN_SDIV_SEL(%d), .CLKOUTD_SRC("%s")' % (p["sdiv"], p["d_src"]))
    if p["outd3"]:
        prm.append('.CLKOUTD3_SRC("%s")' % p["d3_src"])
    if p["dyn_div"]:
        prm.append('.DYN_IDIV_SEL("true"), .DYN_FBDIV_SEL("true"), .DYN_ODIV_SEL("true")')
    if p["dyn_phase"]:
        prm.append('.DYN_DA_EN("true")')
    con = lambda port, default: port if port in has else default
    conn = [".CLKIN(clock_in), .CLKFB(1'b0), .RESET(%s), .RESET_P(%s)," % (con("reset", "1'b0"), con("power_down", "1'b0")),
            ".IDSEL(%s), .FBDSEL(%s), .ODSEL(%s)," % (("~idiv_sel", "~fbdiv_sel", "odsel") if p["dyn_div"] else ("6'b0",) * 3),
            ".PSDA(%s), .DUTYDA(%s), .FDLY(%s)," % (("phase", "duty", "fine_delay") if p["dyn_phase"] else ("4'b0",) * 3),
            ".CLKOUT(clock_out), .CLKOUTP(%s), .CLKOUTD(%s), .CLKOUTD3(%s), .LOCK(%s)" % (
                con("clock_phase", ""), con("clock_div", ""), con("clock_div3", ""), con("locked", ""))]

    # simulation model
    stop = " | ".join(x for x in ("reset", "power_down") if x in has) or "1'b0"
    sim = ["    // simulation model (the rPLL has none): ideal clocks, locked 100 input clocks after start / reset" +
           (" / divider change" if p["dyn_div"] else ""),
           "    wire stop = %s;" % stop,
           "    reg lock = 1'b0;",
           "    integer n = 0;"]
    if p["dyn_div"]:
        sim += ["    reg [17:0] dividers = 18'h0;",
                "    always @(posedge clock_in or posedge stop)",
                "        if (stop) begin n <= 0; lock <= 1'b0; end",
                "        else if ({idiv_sel, fbdiv_sel, odsel} != dividers) begin dividers <= {idiv_sel, fbdiv_sel, odsel}; n <= 0; lock <= 1'b0; end",
                "        else if (n < 100) n <= n + 1;",
                "        else lock <= 1'b1;",
                "    real half = %.6f;   // half period of clock_out in ns (timescale 1ns)" % (500.0 / achieved),
                "    always @* half = 500.0 * (idiv_sel + 1.0) / (%g * (fbdiv_sel + 1.0));" % fin]
    else:
        sim += ["    always @(posedge clock_in or posedge stop)",
                "        if (stop) begin n <= 0; lock <= 1'b0; end",
                "        else if (n < 100) n <= n + 1;",
                "        else lock <= 1'b1;",
                "    real half = %.6f;   // half period of clock_out in ns (timescale 1ns)" % (500.0 / achieved)]
    sim += ["    reg clk = 1'b0;",
            "    always #(half) clk = ~clk;",
            "    assign clock_out = clk & lock;"]
    if usep:
        if p["dyn_phase"]:
            sim += ["    wire [3:0] high = duty - phase;   // duty in 16ths (mod 16)",
                    "    reg clkp = 1'b0;",
                    "    always @(posedge clk) begin",
                    "        clkp <= #(2.0 * half * phase / 16.0 + 0.125 * fine_delay) 1'b1;",
                    "        clkp <= #(2.0 * half * (phase + high) / 16.0 + 0.125 * fine_delay) 1'b0;",
                    "    end"]
        else:
            sim += ["    reg clkp = 1'b0;   // CLKOUTP: rising edge %g degrees after clock_out, high %d/16 of a period" % (deg, p["duty"]),
                    "    always @(posedge clk) begin",
                    "        clkp <= #(2.0 * half * %d / 16.0) 1'b1;" % p["phase"],
                    "        clkp <= #(2.0 * half * %d / 16.0) 1'b0;" % (p["phase"] + p["duty"]),
                    "    end"]
        if p["outp"]:
            sim.append("    assign clock_phase = clkp & lock;")
    if p["outd"]:
        src = "clkp" if p["d_src"] == "CLKOUTP" else "clk"
        sim += ["    reg clkd = 1'b0;   // CLKOUTD: %s / %d" % (p["d_src"], p["sdiv"]),
                "    integer kd = 0;",
                "    always @(posedge %s)" % src,
                "        if (!lock) begin kd <= 0; clkd <= 1'b0; end",
                "        else if (kd == %d) begin kd <= 0; clkd <= ~clkd; end" % (p["sdiv"] // 2 - 1),
                "        else kd <= kd + 1;",
                "    assign clock_div = clkd & lock;"]
    if p["outd3"]:
        src = "clkp" if p["d3_src"] == "CLKOUTP" else "clk"
        sim += ["    reg clkd3 = 1'b0;   // CLKOUTD3: %s / 3 (toggles every 3 edges)" % p["d3_src"],
                "    integer k3 = 0;",
                "    always @(posedge %s or negedge %s)" % (src, src),
                "        if (!lock) begin k3 <= 0; clkd3 <= 1'b0; end",
                "        else if (k3 == 2) begin k3 <= 0; clkd3 <= ~clkd3; end",
                "        else k3 <= k3 + 1;",
                "    assign clock_div3 = clkd3 & lock;"]
    if p["lock"]:
        sim.append("    assign locked = lock;")

    summary = ["// %s: rPLL, %g MHz in -> %g MHz out (asked %g MHz), VCO %g MHz." % (name, fin, achieved, fout, vco),
               "// CLKOUT = FCLKIN x (FBDIV_SEL+1) / (IDIV_SEL+1); VCO = CLKOUT x ODIV_SEL (400..800 MHz)."]
    if p["dyn_div"]:
        summary += ["// Dynamic dividers: start with idiv_sel = %d, fbdiv_sel = %d, odsel = 6'b%s (the values above); pulse" % (
                        idiv, fbdiv, ODSEL_CODE[odiv]),
                    "// reset after a change.  odsel codes (ODIV): " + ", ".join("%s=%d" % (c, v) for v, c in ODSEL_CODE.items()) + "."]
    summary += ["// Dividers from Apicula's gowin_pll.  The GW1NZ-1 PLL is listed as untested upstream: experimental.",
                "// Generated by the mkbus_gw1nz cockpit (Blocks page)."]
    module = "\n".join([(HEADER % ("pll", json.dumps(p, sort_keys=True))).rstrip(), "`timescale 1ns / 1ps"] + summary + [
        "module %s (" % name] + decl + [
        ");",
        "`ifdef SYNTHESIS",
        "    rPLL #(",
        "        " + ",\n        ".join(prm),
        "    ) u_pll (",
        "        " + "\n        ".join(conn),
        "    );",
        "`else"] + sim + ["`endif", "endmodule", ""])
    inst = ["%s u_%s (" % (name, name)]
    for i, (d, rng, n, c, sig) in enumerate(ports):
        inst.append(("    .%-12s(%s)%s" % (n, sig, "," if i < len(ports) - 1 else "")).ljust(36) + " // " + c)
    inst.append(");")
    info = ["%g MHz achieved (asked %g MHz), VCO %g MHz, dividers IDIV %d / FBDIV %d / ODIV %d." % (
        achieved, fout, vco, idiv + 1, fbdiv + 1, odiv)]
    if p["outp"]:
        info.append("clock_phase: %s." % ("phase / duty from the inputs" if p["dyn_phase"] else "%g degrees, duty %d/16" % (deg, p["duty"])))
    if p["outd"]:
        info.append("clock_div: %.6g MHz." % f_d)
    if p["outd3"]:
        info.append("clock_div3: %.6g MHz." % f_d3)
    info.append("Timing: the build works out the frequency of every PLL output from these settings (Constraints page): no SDC line needed.")
    return dict(module=module, instance="\n".join(inst), files={"rtl/%s.v" % name: module}, info=" ".join(info),
                primitive=template("rPLL", tc), freqs=dict(clock_out=achieved, clock_div=f_d, clock_div3=f_d3, vco=vco))


OSC_BASE = 250.0     # MHz; fout = 250 MHz / FREQ_DIV, FREQ_DIV even 2..128 (GW1NZ datasheet 2.14), +-5 %


def osc_options() -> list[float]:
    return [round(OSC_BASE / d, 4) for d in range(2, 129, 2)]


def oscillator(params: dict, tc: Toolchain | None = None) -> dict:
    name = _ident(params.get("name", "osc"))
    want = float(params.get("mhz", 25))
    div = min(range(2, 129, 2), key=lambda d: abs(OSC_BASE / d - want))
    f = OSC_BASE / div
    enable = bool(params.get("enable"))
    p = dict(name=name, mhz=want, enable=enable)
    module = "\n".join([
        (HEADER % ("osc", json.dumps(p, sort_keys=True))).rstrip(),
        "`timescale 1ns / 1ps",
        "// %s: internal oscillator OSCZ, %.4g MHz (250 MHz / %d), accuracy +-5 %%: fine for timers, LEDs," % (name, f, div),
        "// low-power designs; use the 24.576 MHz crystal (pin CLK) when the frequency matters (UART, audio).",
        "// Generated by the mkbus_gw1nz cockpit (Blocks page).",
        "module %s (" % name,
        ("    input  wire enable,       // 1: running, 0: stopped (saves power)\n" if enable else "") +
        "    output wire clk           // %.4g MHz" % f,
        ");",
        "`ifdef SYNTHESIS",
        "    OSCZ #(.FREQ_DIV(%d)) u_osc (.OSCEN(%s), .OSCOUT(clk));" % (div, "enable" if enable else "1'b1"),
        "`else",
        "    // simulation model (OSCZ has none): ideal clock",
        "    reg c = 1'b0;",
        "    always #(%.6f) c = %s;   // half period in ns (timescale 1ns)" % (500.0 / f, "enable ? ~c : 1'b0" if enable else "~c"),
        "    assign clk = c;",
        "`endif",
        "endmodule", ""])
    instance = "%s u_%s (\n%s    .clk(clk_osc)\n);" % (name, name, "    .enable(1'b1),\n" if enable else "")
    return dict(module=module, instance=instance, files={"rtl/%s.v" % name: module}, primitive=tc and template("OSCZ", tc),
                info="%.4g MHz (250 MHz / %d), +-5 %%. Timing: the build constrains this clock from FREQ_DIV (Constraints page)." % (f, div))


# The catalogue shown on the Blocks page.  usage: key in nextpnr's report; available: GW1NZ-1 count.
CATALOGUE = [
    dict(id="pll", short="Multiplies or divides the 24.576 MHz clock.", group="Clocks", title="PLL (rPLL)", usage="rPLL", available=1, kind="generator",
         text="Multiplies / divides the 24.576 MHz oscillator: e.g. 49.152 or 98.304 MHz for fast logic. "
              "Wrapper with a simulation model; the dividers are computed for the frequency you ask."),
    dict(id="osc", short="On-chip clock, 125 MHz down to 1.95 MHz, no pin needed.", group="Clocks", title="Internal oscillator (OSCZ)", usage="OSCZ", available=1, kind="generator",
         text="On-chip clock, 250 MHz / 2..128 (125 MHz down to 1.95 MHz), +-5 %: no pin needed; can be stopped to save power."),
    dict(id="flash", short="64 kbit non-volatile memory for your data.", group="Storage", title="User flash (FLASH64KZ)", usage="FLASH64KZ", available=1, kind="template", prim="FLASH64KZ",
         text="64 kbit of non-volatile memory for your data (settings, calibration, logs), kept without power. "
              "It is separate from the configuration flash that holds the bitstream, which designs cannot access. "
              "NOR flash: 32-bit words, 2048-byte page erase, about 10 000 write cycles, clock up to 40 MHz; the erase / "
              "program sequences and their timing are in the GW1NZ datasheet (DS841, 2.7 and table 3-23).",
         warn="Writing a bitstream to the configuration flash (Program > Write flash) very likely erases the user flash too "
              "(openFPGALoader erases the whole embedded flash first); loading into SRAM does not touch it. Let the design "
              "write its own initial data. Experimental: not tested on hardware."),
    dict(id="memory", short="72 kbit block RAM + 72 small LUT RAMs: Memory page.", group="Storage", title="Block RAM and LUT RAM", usage="BSRAM", available=4, kind="link",
         text="4 blocks of 18 kbit (72 kbit) and 72 small LUT RAMs (16 words x 4 bits): configure them on the Memory page."),
    dict(id="ODDR", short="Two bits per clock out of one pin.", group="I/O", title="DDR output (ODDR)", usage="IOLOGICO", available=38, kind="template", prim="ODDR",
         text="Sends two bits per clock on one pin (both edges)."),
    dict(id="IDDR", short="Two bits per clock into one pin.", group="I/O", title="DDR input (IDDR)", usage="IOLOGICI", available=38, kind="template", prim="IDDR",
         text="Captures two bits per clock from one pin."),
    dict(id="OSER4", short="Parallel to serial, 4 bits.", group="I/O", title="Serializer 4:1 (OSER4)", usage="IOLOGICO", available=38, kind="template", prim="OSER4",
         text="Parallel to serial with a fast clock (FCLK) and a slow one (PCLK). OSER8 / OSER10 also exist."),
    dict(id="OSER8", short="Parallel to serial, 8 bits.", group="I/O", title="Serializer 8:1 (OSER8)", usage="IOLOGICO", available=38, kind="template", prim="OSER8",
         text="Parallel to serial, 8 bits."),
    dict(id="OSER10", short="Parallel to serial, 10 bits.", group="I/O", title="Serializer 10:1 (OSER10)", usage="IOLOGICO", available=38, kind="template", prim="OSER10",
         text="Parallel to serial, 10 bits (e.g. TMDS-style links)."),
    dict(id="IDES4", short="Serial to parallel, 4 bits.", group="I/O", title="Deserializer 1:4 (IDES4)", usage="IOLOGICI", available=38, kind="template", prim="IDES4",
         text="Serial to parallel. IDES8 / IDES10 also exist."),
    dict(id="IDES8", short="Serial to parallel, 8 bits.", group="I/O", title="Deserializer 1:8 (IDES8)", usage="IOLOGICI", available=38, kind="template", prim="IDES8",
         text="Serial to parallel, 8 bits."),
    dict(id="IODELAY", short="Adjustable input delay.", group="I/O", title="Input delay (IODELAY)", usage="IOLOGICI", available=38, kind="template", prim="IODELAY",
         text="Adjustable delay on an input, to align data with a clock."),
    dict(id="CLKDIV", short="Low-skew clock divider.", group="Clock control", title="Clock divider (CLKDIV)", usage="CLKDIV", available=4, kind="template", prim="CLKDIV",
         text="Divides a fast clock by 2, 3.5, 4 or 5 with low skew (the slow clock of the serializers)."),
    dict(id="DCS", short="Glitch-free clock switch.", group="Clock control", title="Clock selector (DCS)", usage="DCS", available=4, kind="template", prim="DCS",
         text="Glitch-free switch between clocks."),
    dict(id="DQCE", short="Glitch-free clock stop.", group="Clock control", title="Clock enable (DQCE)", usage="DQCE", available=12, kind="template", prim="DQCE",
         text="Stops a global clock without glitches."),
    dict(id="DHCEN", short="Stops a high-speed I/O clock.", group="Clock control", title="HCLK enable (DHCEN)", usage="DHCEN", available=12, kind="template", prim="DHCEN",
         text="Stops a high-speed I/O clock (FCLK of the serializers, input of a CLKDIV); runs when CE is 0."),
]


def doc(block_id: str, board=None) -> dict:
    """Documentation of a block (blockdocs), with the board pins that can take it for I/O blocks."""
    from . import constraints
    from .blockdocs import DOCS
    d = dict(DOCS.get(block_id, {}))
    kind = d.pop("pinsets", None)
    if kind and board is not None:
        ok = constraints.serializer_ok if kind == "serializer" else constraints.has_iologic
        entry = next((b for b in CATALOGUE if b["id"] == block_id), {})
        output = entry.get("usage") == "IOLOGICO"                     # input-only board pins (CLK, RESET) cannot take it
        d["board_pins"] = ["%s (%s)" % (p.name, ", ".join([p.io] + ([p.where] if p.connector else []) + (["input only"] if p.direction == "in" else [])))
                           for p in board.pins if ok(p) and not (output and p.direction == "in")]
        d["board_pins_not"] = ["%s (%s)" % (p.name, p.io) for p in board.pins if not ok(p) and not (output and p.direction == "in")]
        n_ok = len(d["board_pins"])
        why = []
        no_iol = [p.name for p in board.pins if not constraints.has_iologic(p) and not (output and p.direction == "in")]
        if no_iol:
            why.append("not on %s (no I/O logic on the IOR6 pins)" % ", ".join(no_iol))
        if kind == "serializer":
            why.append("not on IOT10A / IOT10B (the serializer clock does not route there)")
        d["board_count"] = n_ok
        d["feature"] = "ser" if kind == "serializer" else "ddr_out" if output else "ddr_in"     # Pins page highlight
        d["board_summary"] = "On this board: %d pins can take it; %s. The build checks it." % (n_ok, "; ".join(why))
    return d


def generate(block_id: str, params: dict, tc: Toolchain, fin: float) -> dict:
    entry = next((b for b in CATALOGUE if b["id"] == block_id), None)
    if not entry:
        raise FlowError("unknown block %r" % block_id)
    if block_id == "pll":
        return pll(params, tc, fin)
    if block_id == "osc":
        return oscillator(params, tc)
    if entry["kind"] == "template":
        return dict(module=None, instance=template(entry["prim"], tc), files={}, info="")
    raise FlowError("%s is configured on its own page" % entry["title"])
