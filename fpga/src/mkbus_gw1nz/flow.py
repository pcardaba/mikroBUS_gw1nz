"""Design flow: synthesis -> pin check -> place and route -> bitstream, simulation, programming.

Every step writes its log into <project>/build/ and passes each output line to a `log` callback, so
the same functions serve the command line and the cockpit GUI.
"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import constraints, sv, timing
from .board import Board
from .project import Project
from .toolchain import Toolchain, ToolError


# The GW1NZ-1 has no DSP block: without -nodsp, Yosys maps multipliers to MULT9X9 cells that cannot be placed.
SYNTH = "synth_gowin -nodsp"

# Cells every design has (constant drivers, global set/reset, bandgap): not worth reporting.
INFRASTRUCTURE = {"GND", "VCC", "GSR", "BANDGAP"}


class FlowError(Exception):
    pass


@dataclass
class BuildResult:
    ok: bool = False
    bitstream: Path | None = None
    utilization: dict = field(default_factory=dict)   # resource -> (used, available)
    fmax: dict = field(default_factory=dict)          # clock -> (achieved MHz, constraint MHz; 0: no constraint)
    unconstrained: list = field(default_factory=list) # clocks no constraint reached (nextpnr net names)
    timing_ok: bool = True                            # every constrained clock reaches its frequency
    seed: int | None = None                           # placement seed (None: nextpnr's default)
    clocks: list = field(default_factory=list)        # the clocks of the constraints (timing.Clock)
    warnings: list = field(default_factory=list)
    seconds: float = 0.0


# The cockpit runs each job in a thread and may stop it: the tools started by that thread are
# recorded in the list the thread registered with track().
_local = threading.local()


def track(procs: list | None) -> None:
    """Record in `procs` the tools started by this thread from now on (None: stop recording)."""
    _local.procs = procs


def run(cmd: list[str], cwd: Path, logfile: Path, env: dict | None = None, log=print) -> int:
    """Run a tool, stream its output to `log` and to `logfile`; return the exit code."""
    logfile.parent.mkdir(parents=True, exist_ok=True)
    with open(logfile, "w", encoding="utf-8") as f:
        f.write("$ " + " ".join(cmd) + "\n")
        try:
            proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, encoding="utf-8", errors="replace", bufsize=1)
        except OSError as e:
            raise FlowError("cannot start %s: %s" % (cmd[0], e))
        procs = getattr(_local, "procs", None)
        if procs is not None:
            procs.append(proc)
        with proc:
            for line in proc.stdout:
                f.write(line)
                line = line.rstrip("\n")
                if line.startswith("Preparing to run"):          # YoWASP: first-run WebAssembly compile
                    log("  (first run: compiling the WebAssembly tool, this takes a minute once)")
                    continue
                log(line)
            return proc.wait()


def _quiet(log, errors: list | None = None):
    """Keep tool chatter out of the main log: only warnings / errors pass (errors also kept in `errors`)."""
    def f(line):
        low = line.lower()
        if "error" in low or "warning" in low or line.startswith("  (first run"):
            log(line)
        if errors is not None and "ERROR" in line:
            errors.append(line.strip())
    return f


def _keep(log, errors: list):
    """Pass every line, and keep the error lines."""
    def f(line):
        log(line)
        if "ERROR" in line:
            errors.append(line.strip())
    return f


RESULT_FILE = "build.json"                 # summary of the last build, whichever flow made it


def clean_results(p: Project) -> None:
    """Remove the results of an older build (of either flow), so no page shows them as the new ones."""
    for stale in (RESULT_FILE, "synth.json", "pnr.json", "report.json", "clocks.json", p.name + ".sdc", p.name + ".cst"):
        (p.build_dir / stale).unlink(missing_ok=True)
    if p.bitstream.exists():
        p.bitstream.unlink()


def save_result(p: Project, res: BuildResult, flow_name: str, **extra) -> None:
    (p.build_dir / RESULT_FILE).write_text(json.dumps(dict(
        flow=flow_name, ok=res.ok, timing_ok=res.timing_ok, time=time.time(), seed=res.seed, seconds=round(res.seconds, 1),
        utilization=res.utilization, fmax=res.fmax, warnings=res.warnings, **extra), indent=1), encoding="utf-8")


def last_result(p: Project) -> dict:
    """The summary of the last successful build ({}: none).  Builds made before this file existed: the open-source flow."""
    try:
        return json.loads((p.build_dir / RESULT_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    try:
        old = json.loads((p.build_dir / "clocks.json").read_text(encoding="utf-8"))
        return dict(flow=timing.FLOW_OSS, timing_ok=old.get("timing_ok"), time=old.get("time"), seed=old.get("seed"))
    except (OSError, ValueError):
        return {}


def _synth_command(p: Project, extra: list[str] = ()) -> str:
    """The synth_gowin command of the build's Yosys script (extra: [oss] synth_gowin options)."""
    return " ".join([SYNTH] + list(extra) + ["-top", p.top, "-json", p.rel(p.build_dir / "synth.json")])


def synth(p: Project, tc: Toolchain, log=print, verbose=False, trim: list[str] | None = None,
          extra: list[str] = ()) -> Path:
    """Yosys synthesis -> build/synth.json.  trim: commands that change the top level first (ports
    without a pin removed, inputs tied: constraints.yosys_trim).  extra: options added to synth_gowin."""
    out = p.build_dir / "synth.json"
    pre = "hierarchy -top %s; proc; %s; " % (p.top, "; ".join(trim)) if trim else ""
    script = "%s; %s%s" % (sv.read_script(p, tc, top=p.top), pre, _synth_command(p, extra))
    log("[1/4] synthesis (Yosys%s): top module %s, %d source file(s)" % (", SystemVerilog reader slang" if sv.reader(p) == "slang" else "",
                                                                       p.top, len(p.sources)))
    _log_extra(log, "synth_gowin", extra)
    errors = []
    rc = run(tc.yosys() + ["-q" if not verbose else "-v1", "-l", p.rel(p.build_dir / "yosys.log"), "-p", script],
             p.root, p.build_dir / "yosys.out", tc.env(), _quiet(log, errors) if not verbose else _keep(log, errors))
    if rc or not out.exists():
        raise FlowError("synthesis failed: %s" % (errors[0] if errors else "see build/yosys.log"))
    if trim:
        net = json.loads(out.read_text())
        if constraints.fix_split_ports(net, p.top):
            out.write_text(json.dumps(net))
    return out


def ports(p: Project, tc: Toolchain, log=print) -> dict:
    """{port bit: direction} of the top module, read without synthesis (fast; for the pin editor)."""
    p.require_sources()
    from . import vhdl
    src = vhdl.find_entity(p.vhdl, p.top)
    if src is not None:                         # VHDL top level (Gowin flow): the entity declaration
        bits = vhdl.ports(src.read_text(encoding="utf-8", errors="replace"), p.top)
        if bits is None:
            raise FlowError("the ports of the VHDL entity %s (%s) cannot be listed: their ranges depend on generics. "
                            "Type the port names by hand (e.g. data[0])" % (p.top, p.rel(src)))
        return bits
    return constraints.port_bits(elaborate(p, tc, log), p.top)


def elaborate(p: Project, tc: Toolchain, log=print) -> dict:
    """The design read and elaborated by Yosys, not synthesized (JSON netlist): its top-level ports."""
    p.require_verilog("Yosys")
    p.build_dir.mkdir(parents=True, exist_ok=True)
    out = p.build_dir / "ports.json"
    if out.exists():
        out.unlink()
    script = "%s; hierarchy -top %s; proc; write_json %s" % (sv.read_script(p, tc, top=p.top), p.top, p.rel(out))
    lines = []
    rc = run(tc.yosys() + ["-q", "-p", script], p.root, p.build_dir / "ports.log", tc.env(), lines.append)
    if rc or not out.exists():
        for l in lines:
            if "error" in l.lower():
                log(l)
        raise FlowError("cannot read the ports of %s: %s" % (p.top, next((l for l in lines if "ERROR" in l), "see build/ports.log")))
    net = json.loads(out.read_text())
    if p.top not in net.get("modules", {}):
        raise FlowError("cannot read the ports of %s: no such module after elaboration (see build/ports.log)" % p.top)
    return net


def check_pins(p: Project, board: Board, bits: dict, log=print) -> constraints.Result:
    """The [pins] table checked against the ports of the design; FlowError on errors."""
    res = constraints.check(board, p.pins, bits)
    if res.errors:
        log("  pin map (%d entries):" % len(p.pins))
        for w in res.warnings:
            log("  warning: " + w)
        for e in res.errors:
            log("  error: " + e)
        raise FlowError("pin check failed (fix [pins] in project.toml)")
    return res


def log_pin_map(res: constraints.Result, log=print) -> None:
    for a in res.assignments:
        log("  %-12s %-6s -> %-8s %-8s %s" % (a.bit, a.direction, a.pin.name, a.pin.where,
                                             " ".join("%s=%s" % kv for kv in a.options.items())))
    for t in res.ties:
        log("  %-12s %-6s -> tied to %d" % (t.bit, t.direction, t.value))
    for b in res.unconnected:
        log("  %-12s %-6s -> not connected (removed)" % (b, ""))


def pins(p: Project, board: Board, netlist: Path, res: constraints.Result, log=print) -> Path:
    """Constraints step: res (check_pins, on the elaborated design) checked against the synthesized
    netlist for the I/O logic, the .cst file written."""
    log("[2/4] constraints: %d board pin entries" % len(p.pins))
    net = json.loads(netlist.read_text())
    constraints.check_iologic(board, res, net, p.top)
    for w in res.warnings:
        log("  warning: " + w)
    if res.errors:
        for e in res.errors:
            log("  error: " + e)
        raise FlowError("pin check failed (fix [pins] in project.toml)")
    cst = p.build_dir / (p.name + ".cst")
    cst.write_text(constraints.cst_text(board, res, p.name))
    log_pin_map(res, log)
    return cst


def board_clock_port(board: Board, pins: dict) -> str | None:
    """The top-level port placed on the oscillator pin (CLK), if any."""
    for a in constraints.parse(board, pins).assignments:
        if a.pin.name == timing.BOARD_CLOCK_PIN:
            return a.bit
    return None


def timing_constraints(p: Project, board: Board, netlist: Path | dict | None, log=print,
                       flow: str = timing.FLOW_OSS, prefix: str = "") -> timing.Analysis:
    """Check the project's SDC file against a netlist (synthesized or elaborated); no file: the board clock only."""
    text = p.sdc.read_text(encoding="utf-8", errors="replace") if p.sdc.exists() else ""
    design = None
    if netlist is not None:
        net = json.loads(Path(netlist).read_text()) if not isinstance(netlist, dict) else netlist
        design = timing.Design(net, p.top)
    port = board_clock_port(board, p.pins)
    return timing.analyse(text, design, (port, board.clock_mhz) if port else None, flow, prefix)


def sdc(p: Project, board: Board, netlist: Path, log=print) -> tuple[Path, timing.Analysis]:
    """Timing constraints step: check the SDC file, write the clocks for nextpnr."""
    an = timing_constraints(p, board, netlist, log)
    src = p.sdc_name if p.sdc.exists() else "no %s: board clock only" % p.sdc_name
    log("  timing constraints (%s): %d clock(s)" % (src, len([c for c in an.clocks if c.source != "virtual"])))
    for n in an.notes:
        if n.kind in ("error", "warning"):
            log("  %s: %s%s" % (n.kind, "%s:%d: " % (p.sdc_name, n.line) if n.line else "", n.text))
    if an.errors:
        raise FlowError("timing constraints: %d error(s) in %s (Constraints page)" % (len(an.errors), p.sdc_name))
    for c in an.clocks:
        log("  clock %-14s %10.6g MHz  %s" % (c.name, c.mhz, c.how))
    io = len(an.io_delays)
    kept = len([n for n in an.notes if n.kind == "kept"])
    if io or kept:
        log("  not checked by the open-source tools: %s" % ", ".join(x for x in (
            "%d I/O delay(s)" % io if io else "", "%d other command(s)" % kept if kept else "") if x))
    out = p.build_dir / (p.name + ".sdc")
    out.write_text(an.nextpnr_sdc(p.name), encoding="utf-8")
    return out, an


def _pnr_args(p: Project, board: Board, netlist: Path, cst: Path, seed: int | None, sdc_file: Path | None) -> list[str]:
    """The options the build gives nextpnr (the [oss] nextpnr options come after them)."""
    args = ["--json", p.rel(netlist), "--write", p.rel(p.build_dir / "pnr.json"), "--device", board.device,
            "--vopt", "family=" + board.family, "--vopt", "cst=" + p.rel(cst),
            "--report", p.rel(p.build_dir / "report.json"),
            "--timing-allow-fail"]              # a design too slow still gets its timing report (Timing page)
    if sdc_file is not None:
        args += ["--sdc", p.rel(sdc_file)]
    if p.clock_mhz is not None:                 # old [clock] mhz: target of the clocks without constraint
        args += ["--freq", "%g" % p.clock_mhz]
    for v in board.nextpnr_vopt:
        args += ["--vopt", v]
    if seed is not None:
        args += ["--seed", str(seed)]
    return args


def pnr(p: Project, board: Board, tc: Toolchain, netlist: Path, cst: Path, log=print, verbose=False,
        seed: int | None = None, sdc_file: Path | None = None, extra: list[str] = ()) -> Path:
    out = p.build_dir / "pnr.json"
    log("[3/4] place and route (nextpnr): %s" % board.device)
    _log_extra(log, "nextpnr", extra)
    cmd = tc.nextpnr() + _pnr_args(p, board, netlist, cst, seed, sdc_file) + list(extra)
    errors = []                                 # (no -q: build/nextpnr.log keeps the timing reports)
    rc = run(cmd, p.root, p.build_dir / "nextpnr.log", tc.env(), _quiet(log, errors) if not verbose else _keep(log, errors))
    if rc or not out.exists():
        raise FlowError("place and route failed: %s" % (errors[0] if errors else "see build/nextpnr.log"))
    return out


def _pack_args(p: Project, board: Board, routed: Path, extra: list[str] = ()) -> list[str]:
    """The arguments of gowin_pack: the build's options, the [oss] gowin_pack options, the output, the netlist."""
    return ["-d", board.family] + board.pack_options + list(extra) + ["-o", p.rel(p.bitstream), p.rel(routed)]


def pack(p: Project, board: Board, tc: Toolchain, routed: Path, log=print, extra: list[str] = ()) -> Path:
    log("[4/4] bitstream (Apicula gowin_pack)")
    _log_extra(log, "gowin_pack", extra)
    cmd = tc.gowin_pack() + _pack_args(p, board, routed, extra)
    rc = run(cmd, p.root, p.build_dir / "pack.log", tc.env(), lambda l: "fastcrc" in l or log(l))
    if rc or not p.bitstream.exists():
        raise FlowError("bitstream generation failed, see build/pack.log")
    return p.bitstream


def read_report(path: Path, log_text: str | None = None, an: timing.Analysis | None = None,
                fallback: bool = False) -> tuple[dict, dict, list]:
    """(utilization, {clock: (achieved MHz, constraint MHz; 0 = none)}, clocks without constraint).
    nextpnr names a clock after its net: the lines "constraining clock net" of its log, in the order
    of the generated SDC, give back the names of the constraints.  fallback: --freq was given (old
    [clock] mhz), so every clock has a target.  Without log / analysis: the names saved by the build
    in build/clocks.json."""
    if not path.exists():
        return {}, {}, []
    r = json.loads(path.read_text())
    util = {k: (v.get("used", 0), v.get("available", 0)) for k, v in r.get("utilization", {}).items()}
    raw = {k: (v.get("achieved", 0.0), v.get("constraint", 0.0)) for k, v in r.get("fmax", {}).items()}
    saved = path.parent / "clocks.json"
    if an is None and log_text is None and saved.exists():
        try:
            m = json.loads(saved.read_text())
            names, free = m.get("names", {}), set(m.get("unconstrained", []))
        except ValueError:
            names, free = {}, set()
    else:
        nets = list(timing.constrained_nets(log_text or ""))
        names = {n: e[0].name for n, e in zip(nets, an.emit)} if an is not None and len(nets) == len(an.emit) else {}
        free = {k for k in raw if an is not None and k not in nets and not fallback}
    fmax = {}
    for k, (got, want) in raw.items():
        name = names.get(k, re.sub(r"_IBUF_I_O$", "", k))
        fmax[name] = (got, 0.0 if k in free else want)
    return util, fmax, sorted(free)


def build(p: Project, board: Board, tc: Toolchain, log=print, verbose=False, seed=None) -> BuildResult:
    """Build with the flow of the toolchain: open-source (below) or Gowin EDA (gowin.build)."""
    p.require_sources()
    p.build_dir.mkdir(parents=True, exist_ok=True)
    if tc.flow == timing.FLOW_GOWIN:
        from . import gowin
        return gowin.build(p, board, tc, log, verbose, seed)
    if p.vhdl or p.gowin_files:
        names = ", ".join(p.rel(f) for f in (p.vhdl + p.gowin_files)[:4])
        if p.vhdl:
            raise FlowError("VHDL source(s) %s: the open-source tools read Verilog / SystemVerilog only. Build this project "
                            "with the Gowin flow (Setup page, or --flow gowin), or exclude the file(s)" % names)
        log("note: %s ([gowin] files) is for the Gowin flow only: not used by this build" % names)
    t0 = time.time()
    extra = tool_options(p.oss_options)        # [oss]: checked before anything runs
    res = BuildResult(seed=seed)
    clean_results(p)
    elab = elaborate(p, tc, log)               # the ports first: the pin map decides how the top level is synthesized
    pres = check_pins(p, board, constraints.port_bits(elab, p.top), log)
    netlist = synth(p, tc, log, verbose, constraints.yosys_trim(pres, elab, p.top), extra.get("synth_gowin", []))
    cst = pins(p, board, netlist, pres, log)
    sdc_file, an = sdc(p, board, netlist, log)
    if p.clock_mhz is not None:
        log("  warning: [clock] mhz = %g in project.toml is an old setting: it is the target of the clocks without "
            "constraint (remove it on the Constraints page)" % p.clock_mhz)
    routed = pnr(p, board, tc, netlist, cst, log, verbose, seed, sdc_file, extra.get("nextpnr", []))
    res.bitstream = pack(p, board, tc, routed, log, extra.get("gowin_pack", []))
    nlog = p.build_dir / "nextpnr.log"
    log_text = nlog.read_text(encoding="utf-8", errors="replace") if nlog.exists() else ""
    res.utilization, res.fmax, res.unconstrained = read_report(p.build_dir / "report.json", log_text, an,
                                                               fallback=p.clock_mhz is not None)
    res.clocks = an.clocks
    for net, k in an.unclocked:                  # nextpnr does not even report these domains
        if p.clock_mhz is None and net not in res.unconstrained:
            res.unconstrained.append(net)
            res.warnings.append("clock %s (%d clock pin(s)) has no timing constraint: nextpnr does not time it; add a "
                                "create_clock for it, or use a clock enable (Constraints page)" % (net, k))
    nets = list(timing.constrained_nets(log_text))
    if len(nets) != len(an.emit):
        res.warnings.append("nextpnr took %d of the %d clock constraints: see build/nextpnr.log" % (len(nets), len(an.emit)))
    res.seconds = time.time() - t0
    res.ok = True
    log("")
    log("resources used:")
    for k, (used, avail) in sorted(res.utilization.items()):
        if used and k not in INFRASTRUCTURE:
            log("  %-12s %5d / %-5d (%d %%)" % (k, used, avail, 100 * used // avail if avail else 0))
    for clk, (got, want) in res.fmax.items():
        if not want:
            log("timing: clock %s  max %.1f MHz, NO CONSTRAINT: add a create_clock for it (Constraints page)" % (clk, got))
            if not any(w.startswith("clock %s " % clk) for w in res.warnings):
                res.warnings.append("clock %s has no timing constraint: nextpnr checked it against its %g MHz default only; "
                                    "add a create_clock for it (Constraints page)" % (clk, timing.NEXTPNR_DEFAULT_MHZ))
            continue
        status = "OK" if got >= want else "FAILED: too slow (Timing page: critical path)"
        log("timing: clock %s  max %.1f MHz, needed %.3f MHz  %s" % (clk, got, want, status))
        if got < want:
            res.timing_ok = False
            res.warnings.append("clock %s misses timing (%.1f < %.3f MHz): the bitstream may not work; see the Timing page" % (clk, got, want))
    for net in res.unconstrained:
        if net not in res.fmax:
            log("timing: clock %s  NOT TIMED: no constraint (Constraints page)" % net)
    (p.build_dir / "clocks.json").write_text(json.dumps(dict(
        names={n: e[0].name for n, e in zip(nets, an.emit)} if len(nets) == len(an.emit) else {},
        unconstrained=res.unconstrained, timing_ok=res.timing_ok, seed=seed, time=time.time(),
        clocks=[dict(name=c.name, mhz=c.mhz, source=c.source, target=c.target, how=c.how, line=c.line) for c in an.clocks]),
        indent=1), encoding="utf-8")
    save_result(p, res, timing.FLOW_OSS, options=p.oss_options)
    if not res.timing_ok:
        log("TIMING FAILED: the bitstream is written, but the design may not work at this clock frequency")
    log("bitstream: %s  (%.1f s)" % (p.rel(res.bitstream), res.seconds))
    return res


# ---------------------------------------------------------------------------------------------
# extra options of the open-source tools ([oss] in project.toml, Tool options on the Build page)
#
# They are added to the options the build gives each tool.  The options that the build sets itself, that
# another setting owns, or that would leave no bitstream / disable a function the board is wired for, are
# refused with the reason (the rest is passed as written: the user knows the tool).

_BUILD = "set by the build"
_HELP = "not a build option (the Options button shows the help of the tool)"
_ROUTED = "the build needs a placed and routed design to make the bitstream"

TOOLS = {
    "synth_gowin": dict(
        label="Yosys synth_gowin", step="synthesis", example="-noalu -nowidelut -nolutram",
        doc="options of the synth_gowin command (yosys -p \"help synth_gowin\")",
        reserved={"-top": "the top module is set in the Project tab", "-json": _BUILD + " (build/synth.json)",
                  "-family": _BUILD + " (gw1n for the GW1NZ-1)", "-run": "the build needs the whole synthesis script"}),
    "nextpnr": dict(
        label="nextpnr-himbaechel (gowin)", step="place and route", example="--placer-heap-alpha 0.2 --tmg-ripup",
        doc="command-line options of nextpnr-himbaechel, and --vopt options of its Gowin architecture",
        reserved={"--json": _BUILD, "--write": _BUILD, "--report": _BUILD + " (Timing page)", "--top": _BUILD,
                  "--device": _BUILD + " (the FPGA of the board)", "--chipdb": _BUILD + " (the FPGA of the board)",
                  "--sdc": "clocks are set on the Constraints page (SDC file)",
                  "--freq": "clocks are set on the Constraints page (SDC file)",
                  "--seed": "type the seed in the seed field next to the Build button",
                  "--timing-allow-fail": "already given by the build (a design too slow still gets its timing report)",
                  "--quiet": "the build reads the messages of nextpnr (clock names, timing)",
                  "--pack-only": _ROUTED, "--no-pack": _ROUTED, "--no-place": _ROUTED, "--no-route": _ROUTED,
                  "--help": _HELP, "--version": _HELP, "--test": _HELP, "--list-uarch": _HELP},
        short={"q": "--quiet", "h": "--help", "V": "--version"}, valued="lo",
        vopt={"family": _BUILD + " (the FPGA of the board)", "cst": _BUILD + " (pins: Pins page)", "help": _HELP}),
    "gowin_pack": dict(
        label="Apicula gowin_pack", step="bitstream", example="--compress",
        doc="options of Apicula's gowin_pack",
        reserved={"--device": _BUILD + " (the FPGA of the board)", "--output": _BUILD + " (build/<name>.fs)", "--help": _HELP,
                  "--jtag_as_gpio": "the JTAG pins of this board are dedicated to programming (J5): as I/O, the FPGA "
                                    "could only be reached again through the JTAGSEL_N jumper (J6)",
                  "--done_as_gpio": "DONE drives the DONE / RLD LEDs of the board",
                  "--ready_as_gpio": "READY is a configuration pin of the board, not a user pin",
                  "--reconfign_as_gpio": "RECONFIG_N is wired to the RELOAD button of the board"},
        short={"h": "--help", "d": "--device", "o": "--output"}, valued="dos"),
}


def _log_extra(log, tool: str, extra) -> None:
    if extra:
        log("  extra %s options ([oss] in project.toml): %s" % (tool, " ".join(shlex.quote(x) for x in extra)))


def _split(tool: str, text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError as e:                          # "No closing quotation"
        raise FlowError("[oss] %s: %s in %r" % (tool, str(e).lower(), text))


def _refused(tool: str, args: list[str]) -> list[str]:
    """The problems of the extra options of one tool (empty: fine)."""
    t = TOOLS[tool]
    reserved, short, valued, vopt = t["reserved"], t.get("short", {}), t.get("valued", ""), t.get("vopt", {})
    errors = []

    def bad(opt, why):
        errors.append("[oss] %s: %s: %s" % (tool, opt, why))

    def check_vopt(value):
        if value is None:
            return
        name = value.split("=", 1)[0]
        if name in vopt:
            bad("--vopt " + value, vopt[name])

    if tool == "synth_gowin":                        # one command of a Yosys script: no separators, no quoting
        for a in args:
            if re.search(r"""[\s;#"'\\]""", a) or a.startswith("!"):
                bad(a, "a synth_gowin option cannot hold spaces, quotes, ; or # (they would end the command)")
            elif a in reserved:
                bad(a, reserved[a])
        return errors
    for i, a in enumerate(args):
        nxt = args[i + 1] if i + 1 < len(args) else None
        if a.startswith("--") and len(a) > 2:
            name = a.split("=", 1)[0]
            # both tools accept an unambiguous beginning of a long option (--out for --output)
            hit = next((r for r in reserved if r == name or (len(name) >= 4 and r.startswith(name))), None)
            if hit:
                bad(a, reserved[hit])
            elif vopt and "--vopt".startswith(name) and len(name) >= 4:
                check_vopt(a.split("=", 1)[1] if "=" in a else nxt)
        elif a.startswith("-") and len(a) > 1 and not re.fullmatch(r"-[\d.]+", a):   # (not a negative number)
            for k, c in enumerate(a[1:]):            # short options, possibly grouped (-cv)
                if c in short:
                    bad(a, reserved[short[c]])
                    break
                if c in valued:                      # the rest (or the next argument) is its value
                    if c == "o" and vopt:
                        check_vopt(a[k + 2:] or nxt)
                    break
    return errors


def tool_options(opts: dict) -> dict[str, list[str]]:
    """{tool: [arguments]} of the [oss] options ({tool: string}); FlowError listing every refused option."""
    out, errors = {}, []
    for tool, text in opts.items():
        if tool not in TOOLS:
            raise FlowError("[oss]: unknown tool %r (known: %s)" % (tool, ", ".join(TOOLS)))
        args = _split(tool, text) if isinstance(text, str) else list(text)
        errors += _refused(tool, args)
        if args:
            out[tool] = args
    if errors:
        raise FlowError("; ".join(errors))
    return out


def tool_commands(p: Project, board: Board, seed: int | None = None) -> dict[str, str]:
    """{tool: the arguments the build gives it}, as the build runs them (for the Build page)."""
    cst, sdc_file, netlist = p.build_dir / (p.name + ".cst"), p.build_dir / (p.name + ".sdc"), p.build_dir / "synth.json"
    q = lambda args: " ".join(shlex.quote(a) for a in args)
    return {"synth_gowin": _synth_command(p),
            "nextpnr": "nextpnr-himbaechel " + q(_pnr_args(p, board, netlist, cst, seed, sdc_file)),
            "gowin_pack": "gowin_pack " + q(_pack_args(p, board, p.build_dir / "pnr.json"))}


def tool_help(tc: Toolchain, board: Board, tool: str, log=print) -> None:
    """Print the options a tool accepts (Options button of the Build page)."""
    if tool == "synth_gowin":
        cmds = [tc.yosys() + ["-Q", "-p", "help synth_gowin"]]
    elif tool == "nextpnr":
        cmds = [tc.nextpnr() + ["--help"],
                tc.nextpnr() + ["--device", board.device, "--vopt", "family=" + board.family, "--vopt", "help"]]
    elif tool == "gowin_pack":
        cmds = [tc.gowin_pack() + ["--help"]]
    else:
        raise FlowError("unknown tool %r (known: %s)" % (tool, ", ".join(TOOLS)))
    log("%s: %s" % (TOOLS[tool]["label"], TOOLS[tool]["doc"]))
    for cmd in cmds:
        run(cmd, Path.cwd(), Path(_tmp_log("toolhelp.log")), tc.env(), log)   # (help may exit non-zero: not an error)
    refused = sorted(TOOLS[tool]["reserved"]) + ["--vopt " + v for v in TOOLS[tool].get("vopt", {})]
    log("refused in [oss] %s (set by the build, owned by another setting, or unsafe for the board): %s"
        % (tool, ", ".join(refused)))


# ---------------------------------------------------------------------------------------------
# simulation

# Gowin's models read the global set / reset as GSR.GSRO: Gowin's guides ask every testbench for an instance
# "GSR GSR(.GSRI(1'b1));".  Here the module GSR of the library is made a root of the simulation and this
# second root holds its input inactive, so a testbench needs nothing (one that has its own GSR still works:
# the nearest one is used).  Tested with Icarus Verilog 13: without it, "Unable to bind GSR.GSRO".
GSR_HELPER = """// written by mkbus_gw1nz for simulations with Gowin's library - do not edit
// global set / reset of the FPGA, inactive (the FPGA releases it when it has loaded its configuration)
module mkbus_gsr;
    assign GSR.GSRI = 1'b1;
endmodule
"""


def sim_library(tc: Toolchain, build_dir: Path | None = None) -> dict:
    """Models of the FPGA primitives for Icarus Verilog: {kind, label, files, roots}.

    "yosys": the cell models of Yosys (LUT4, DFF, block RAM...; the rPLL, the oscillator and the clock
    blocks are empty boxes there, so their outputs stay undefined).
    "gowin": Gowin's own functional library (prim_sim.v of the Gowin EDA installation, used where it is):
    every primitive has a model.  `roots` are the extra top-level modules of the simulation (GSR, above;
    its helper file is written into build_dir).
    The choice (tc.sim_models): "auto" follows the build flow."""
    from . import gowin
    want = tc.sim_models
    lib = None
    if want == "gowin" or (want == "auto" and tc.flow == timing.FLOW_GOWIN):
        try:
            lib = gowin.simlib(tc.gowin(), Board().device)
            if lib is None and want == "gowin":
                raise ToolError("simlib/gw1n/prim_sim.v was not found in the Gowin EDA installation")
        except ToolError as e:
            if want == "gowin":
                raise FlowError("Gowin's simulation library was asked for, but: %s" % e)
    if lib is not None:
        files, roots = [lib.as_posix()], ["GSR"]
        if build_dir is not None:
            build_dir.mkdir(parents=True, exist_ok=True)
            helper = build_dir / "gowin_gsr.v"
            if not helper.exists() or helper.read_text() != GSR_HELPER:
                helper.write_text(GSR_HELPER)
            files.append(helper.resolve().as_posix())
            roots.append("mkbus_gsr")
        return dict(kind="gowin", label="Gowin's simulation library (%s)" % lib, files=files, roots=roots)
    files = []
    share = tc.yosys_share()
    for name in ("cells_sim.v", "cells_xtra_gw1n.v"):   # models of the Gowin primitives (LUT4, DFF, rPLL, FLASH64KZ...)
        cells = share / "gowin" / name if share else None
        if cells and cells.exists():
            files.append(cells.as_posix())
    return dict(kind="yosys", label="open-source models (Yosys)", files=files, roots=[])


def sim_extra(p: Project, lib: dict) -> list[str]:
    """Simulation netlists of the generated Gowin IP cores (ip/<name>/<name>.vo).  They are made of FPGA
    primitives: Gowin's simulation library models them all, the open-source one only some."""
    from . import ipcores
    return [p.rel(f) for f in ipcores.sim_netlists(p)]


def simulate(p: Project, tc: Toolchain, log=print) -> Path | None:
    """Icarus Verilog run of the project testbench; returns the waveform file if one was written.
    A project without a testbench is not an error: the simulation is skipped (None)."""
    p.require_sources()
    if not p.testbench:
        why = "; ".join(p.warnings) if p.warnings else "the project has no testbench (to simulate, list one in the " \
            "Project tab or as testbench = [\"sim/tb.v\"] in [project] of project.toml)"
        log("simulation SKIPPED: %s" % why)
        return None
    if p.vhdl:
        raise FlowError("this project has VHDL sources (%s): Icarus Verilog simulates Verilog only" % ", ".join(p.rel(f) for f in p.vhdl[:3]))
    iverilog, vvp = tc.find("iverilog"), tc.find("vvp")
    if not iverilog or not vvp:
        raise FlowError("Icarus Verilog not found: run `mkbus_gw1nz setup --full` (or install iverilog)")
    p.build_dir.mkdir(parents=True, exist_ok=True)
    lib = sim_library(tc, p.build_dir)
    files = [p.rel(f) for f in sv.package_order(p.testbench + p.sources)] + sim_extra(p, lib) + lib["files"]
    simbin = p.build_dir / "sim.vvp"
    started = time.time()
    log("simulation (Icarus Verilog): %s, primitives: %s" % (p.tb_top, lib["label"]))
    if lib["kind"] != "gowin" and sim_extra(p, lib):
        log("warning: this project has Gowin IP cores (ip/): they only simulate with Gowin's simulation library "
            "(Simulate page, or sim --models gowin); with the open-source models their outputs stay undefined")
    rc = run([iverilog, "-g2012", "-s", p.tb_top] + [x for r in lib["roots"] for x in ("-s", r)] + ["-o", p.rel(simbin)] + files,
             p.root, p.build_dir / "iverilog.log", tc.env(), log)
    if rc:
        raise FlowError("testbench compilation failed, see build/iverilog.log")
    rc = run([vvp, "-n", p.rel(simbin)], p.root, p.build_dir / "sim.log", tc.env(), log)
    if rc:
        raise FlowError("simulation failed, see build/sim.log")
    # the waveform file of this run (not one left by an older testbench)
    waves = sorted((f for f in p.build_dir.glob("*.vcd") if f.stat().st_mtime >= started - 2), key=lambda f: f.stat().st_mtime)
    return waves[-1] if waves else None


def view_waves(tc: Toolchain, vcd: Path) -> None:
    for viewer in ("gtkwave", "surfer"):
        exe = tc.find(viewer)
        if exe:
            subprocess.Popen([exe, str(vcd)], env=tc.env())
            return
    raise FlowError("no waveform viewer found (GTKWave or Surfer): run `mkbus_gw1nz setup --full`")


# ---------------------------------------------------------------------------------------------
# programming

def loader(tc: Toolchain) -> str:
    exe = tc.find("openFPGALoader")
    if not exe:
        raise ToolError("openFPGALoader not found: run `mkbus_gw1nz setup --full` (tested version; on Linux "
                        "`sudo apt install openfpgaloader` also works, but Debian 13's 0.13.1 writes the flash "
                        "slowly with the CH347 adapter)")
    return exe


def program(p: Project, tc: Toolchain, flash=False, cable=None, log=print) -> None:
    if not p.bitstream.exists():
        raise FlowError("no bitstream: run `mkbus_gw1nz build` first")
    from .cables import resolve
    cable = resolve(tc, cable or p.cable)
    cmd = [loader(tc), "-c", cable]
    if flash:
        cmd.append("-f")
    cmd.append(p.rel(p.bitstream))
    log("programming %s (%s, cable %s)" % (p.rel(p.bitstream), "internal flash, kept after power-off" if flash
                                           else "SRAM, lost at power-off", cable))
    version = loader_version(tc)
    log("programmer: %s" % loader_describe(tc, version))
    if flash:
        log(flash_note(cable, version))
    lines = []

    def keep(line):
        lines.append(line)
        log(line)
    rc = run(cmd, p.root, p.build_dir / "program.log", tc.env(), keep)
    if rc:
        if any("no device found" in l.lower() for l in lines):
            raise FlowError("the adapter works (cable %s) but no FPGA answered on JTAG: check that the board is "
                            "powered (3.3 V) and the wiring to J5 (TCK 1, TDI 3, TDO 5, TMS 9, GND 2)" % cable)
        raise FlowError("programming failed, see build/program.log (check the adapter with `mkbus_gw1nz cables`)")


# openFPGALoader 1.1.0 fixed the CH347 driver (it never stored the TCK frequency, so the delays it makes
# with TCK pulses, such as the wait of the GW1NZ flash erase, lasted a random time: 20 s to 1.5 min seen).
LOADER_MIN = (1, 1, 0)


def loader_version(tc: Toolchain) -> tuple[int, ...] | None:
    """openFPGALoader version, e.g. (0, 13, 1); None when it cannot be read."""
    try:
        r = subprocess.run([loader(tc), "-V"], capture_output=True, text=True, env=tc.env(), timeout=20)
    except (OSError, subprocess.TimeoutExpired, ToolError):
        return None
    got = re.search(r"v(\d+)\.(\d+)(?:\.(\d+))?", r.stdout + r.stderr)
    return tuple(int(x or 0) for x in got.groups()) if got else None


def loader_describe(tc: Toolchain, version: tuple[int, ...] | None) -> str:
    """'openFPGALoader 1.2.0 (OSS CAD Suite 2026-12-05)' or '... (system: /usr/bin/openFPGALoader)'."""
    from .toolchain import OSS_CAD_DATE
    exe = tc.find("openFPGALoader")
    if not exe:
        return "openFPGALoader missing"
    where = ("OSS CAD Suite %s" % OSS_CAD_DATE if tc.oss and Path(exe).is_relative_to(tc.oss)
             else "system: %s" % exe)
    return "openFPGALoader %s (%s)" % (".".join(map(str, version)) if version else "version unknown", where)


def loader_too_old(cable: str, version: tuple[int, ...] | None) -> bool:
    return cable.startswith("ch347") and version is not None and version < LOADER_MIN


def flash_note(cable: str, version: tuple[int, ...] | None) -> str:
    """What to expect while the internal flash is written (the erase step is the long one)."""
    note = "writing the internal flash: erase, write, then CRC check. Do not unplug the board before the end."
    if loader_too_old(cable, version):
        note += (" With openFPGALoader %s and a CH347 adapter the erase step waits a random time, 20 s to "
                 "1.5 min (CH347 driver bug, fixed in openFPGALoader 1.1.0): this is not a fault. "
                 "`mkbus_gw1nz setup --full` installs a fixed openFPGALoader, used instead of the system one. "
                 "Loading into SRAM is not affected (under 1 s)." % ".".join(map(str, version)))
    return note


# Erase of the SRAM and the embedded flash, as an SVF file played by openFPGALoader (its --bulk-erase only
# supports the GW5A / GW2A families).  The steps are those of openFPGALoader's own Gowin driver before each
# flash write (eraseSRAM + eraseFLASH, from Gowin TN653), with fixed waits instead of status polling, and
# checks of the status register: a check that fails stops the file and openFPGALoader exits with an error.
# The waits are explicit TCK counts + sleeps, so they do not depend on the cable driver (the CH347 bug of
# openFPGALoader < 1.1.0 does not apply).  Tested on the board 2026-12-12: about 2 s.
GW1NZ1_IDCODE = 0x0100681B
_STATUS = "SIR 8 TDI (41);\nSDR 32 TDI (FFFFFFFF) TDO (%08X) MASK (%08X);"   # status register: expected bits


def _cmd(op: int) -> str:
    """One instruction followed by 6 TCK in Run-Test/Idle (openFPGALoader's Gowin send_command)."""
    return "SIR 8 TDI (%02X);\nRUNTEST 6 TCK;" % op


ERASE_STEPS = [   # (SVF statements, what a failure of the check in it means)
    ("FREQUENCY 2.5E6 HZ;\nTRST ABSENT;\nENDIR IDLE;\nENDDR IDLE;\nSTATE RESET;\nSTATE IDLE;", None),
    ("SIR 8 TDI (11);\nSDR 32 TDI (FFFFFFFF) TDO (%08X) MASK (FFFFFFFF);" % GW1NZ1_IDCODE,
     "the FPGA answering on JTAG is not a GW1NZ-1 (ID code), nothing was erased"),
    ("! SRAM erase: ConfigEnable, ERASE_SRAM, NOOP, wait, XFER_DONE, NOOP, ConfigDisable, NOOP", None),
    (_cmd(0x15) + "\nRUNTEST IDLE 1000 TCK 1.0E-03 SEC;\n" + _STATUS % (0x80, 0x80),
     "the FPGA did not enter configuration mode (SRAM erase), nothing was erased"),
    (_cmd(0x05) + "\n" + _cmd(0x02) + "\nRUNTEST IDLE 20000 TCK 1.0E-02 SEC;\n" + _STATUS % (0x20, 0x20),
     "the SRAM erase did not complete"),
    (_cmd(0x09) + "\n" + _cmd(0x02) + "\n" + _cmd(0x3A) + "\n" + _cmd(0x02) + "\nRUNTEST IDLE 1000 TCK 1.0E-03 SEC;\n"
     + _STATUS % (0, 0x2080), "the FPGA still reports a design after the SRAM erase"),
    ("! flash erase: ConfigEnable, EFLASH_ERASE, 32 dummy bits, wait >= 160 ms with TCK, ConfigDisable, NOOP", None),
    (_cmd(0x15) + "\nRUNTEST IDLE 1000 TCK 1.0E-03 SEC;\n" + _STATUS % (0x80, 0x80),
     "the FPGA did not enter configuration mode (flash erase): the SRAM is erased, the flash is not"),
    (_cmd(0x75) + "\nSDR 32 TDI (00000000);\nRUNTEST IDLE 600000 TCK 2.0E-01 SEC;\n" + _cmd(0x3A) + "\n" + _cmd(0x02)
     + "\nRUNTEST IDLE 1000 TCK 5.0E-01 SEC;\n" + _STATUS % (0, 0x2080), "the flash erase did not complete"),
]


def erase_svf() -> tuple[str, dict[int, str]]:
    """SVF text, and SVF line number -> meaning of the check that a failure at that line reports.
    Line numbers count the non-empty lines, as openFPGALoader's SVF reader does."""
    lines = ["! mkbus_gw1nz: erase the SRAM and the embedded flash of the GW1NZ-1 (written by `mkbus_gw1nz erase`)"]
    where = {}
    for text, meaning in ERASE_STEPS:
        start = len(lines) + 1
        lines += text.split("\n")
        if meaning:
            for n in range(start, len(lines) + 1):
                where[n] = meaning
    return "\n".join(lines) + "\n", where


def erase(tc: Toolchain, cable: str | None = None, log=print) -> None:
    """Erase the SRAM and the embedded flash: the FPGA is blank now and after power-up (back to SRAM-only work)."""
    from .cables import resolve
    cable = resolve(tc, cable)
    text, where = erase_svf()
    svf = Path(_tmp_log("erase.svf"))           # openFPGALoader recognises the .svf extension
    svf.write_text(text)
    log("erasing the FPGA: SRAM and internal flash (cable %s)" % cable)
    log("programmer: %s" % loader_describe(tc, loader_version(tc)))
    lines = []

    def keep(line):
        lines.append(line)
        log(line)
    rc = run([loader(tc), "-c", cable, str(svf)], Path.cwd(), Path(_tmp_log("erase.log")), tc.env(), keep)
    if rc:
        if any("no device found" in l.lower() for l in lines):
            raise FlowError("the adapter works (cable %s) but no FPGA answered on JTAG: check that the board is "
                            "powered (3.3 V) and the wiring to J5 (TCK 1, TDI 3, TDO 5, TMS 9, GND 2)" % cable)
        at = next((int(m.group(1)) for l in lines for m in [re.search(r"error\(s\) at line (\d+)", l)] if m), None)
        raise FlowError("erase failed: %s (see %s)" % (where.get(at, "openFPGALoader error"), _tmp_log("erase.log")))
    log("erased: the FPGA is blank now and after power-up (DONE LED off).  Program SRAM to work without the flash; "
        "with an empty flash the RELOAD button (or a power cycle) also clears a design loaded into SRAM.")


def detect(tc: Toolchain, cable: str | None = None, log=print) -> int:
    from .cables import resolve
    cable = resolve(tc, cable)
    log("cable %s: reading the FPGA ID over JTAG" % cable)
    lines = []

    def keep(line):
        lines.append(line)
        log(line)
    rc = run([loader(tc), "-c", cable, "--detect"], Path.cwd(), Path(_tmp_log("detect.log")), tc.env(), keep)
    # openFPGALoader exits 0 even when nothing answers on the JTAG chain: require an ID
    if rc or not any("idcode" in l.lower() for l in lines):
        raise FlowError("the adapter works (cable %s) but no FPGA answered on JTAG: check that the board is "
                        "powered (3.3 V) and the wiring to J5 (TCK 1, TDI 3, TDO 5, TMS 9, GND 2)" % cable)
    found = [l.strip() for l in lines if any(k in l.lower() for k in ("model", "family", "manufacturer"))]
    log("FPGA found: " + ", ".join(found))
    return 0


def _tmp_log(name: str) -> str:
    """A log file for commands without a project (one per user: the temporary folder is shared)."""
    import getpass
    import tempfile
    try:
        user = re.sub(r"\W", "_", getpass.getuser())
    except Exception:                         # no user name (containers): still a usable file name
        user = "user"
    return str(Path(tempfile.gettempdir()) / ("mkbus_gw1nz_%s_%s" % (user, name)))


# ---------------------------------------------------------------------------------------------
# PLL helper

def pll(board: Board, tc: Toolchain, mhz: float, out: Path, module: str = "pll", fin: float | None = None, log=print) -> None:
    cmd = tc.gowin_pll() + ["-d", board.device, "-i", "%g" % (fin or board.clock_mhz), "-o", "%g" % mhz,
                            "-f", str(out), "-m", module]
    rc = run(cmd, Path.cwd(), Path(_tmp_log("pll.log")), tc.env(), log)
    if rc or not out.exists():
        raise FlowError("PLL calculation failed")
