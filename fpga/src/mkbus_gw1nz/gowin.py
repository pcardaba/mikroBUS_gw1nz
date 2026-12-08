"""Gowin EDA (the vendor's own tools) as a second build flow, next to the open-source one.

The user installs Gowin EDA himself (it is not downloaded nor redistributed here) and tells where it
is: a setup script to source (it puts gw_sh on the PATH) or the installation folder.  The build then
runs Gowin's command-line shell:

    gw_sh build.tcl      GowinSynthesis -> place and route -> timing analysis -> bitstream (.fs)

in <project>/build/gowin/, with a pin constraint file (.cst) written from [pins] exactly as for the
open-source flow, and the project's SDC file rewritten the way Gowin's reader wants it.  Unlike the
open-source tools, Gowin applies the whole SDC file (I/O delays, false paths, multicycle paths, clock
groups), checks hold times, reads VHDL, and takes the extra files of [gowin] in project.toml (more
constraints, IP cores, netlists).  The bitstream is copied to build/<name>.fs, so programming with
openFPGALoader is the same for both flows.

Gowin's timing analysis does not judge clock domain crossings (it times the paths it can, and warns
about unrelated clocks), and its netlist cannot be read (below).  So after a Gowin build the open-source
synthesis (Yosys) is run on the same sources, only to give the Timing page the structural check of the
crossings that the open-source flow has: 2-flip-flop synchronizer or not, logic in between, buses.

Checked with Gowin EDA V1.9.11.03 Education on Linux.  Facts found by testing:
* gw_sh is a Qt program: without a display it stops, unless QT_QPA_PLATFORM=offscreen (and then it must
  not see DISPLAY).
* Its SDC reader is not a Tcl interpreter: names must be in braces ([get_ports {clk}]), no variables,
  and a command it does not know (set_load...) is a syntax error.
* The synthesized netlist (.vg) is encrypted in the Education edition: the ports of the design cannot
  be read from it.  They are read with Yosys (Verilog) or from the entity (VHDL) before the build,
  and checked against Gowin's pin report afterwards.
* It exits with 0 when timing fails (the bitstream is written), and 1 on an error.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from . import constraints, settings, sv, timing, vhdl
from .board import Board
from .project import Project
from .toolchain import IS_WINDOWS, ToolError

FLOW_OSS, FLOW_GOWIN = timing.FLOW_OSS, timing.FLOW_GOWIN
FLOWS = {FLOW_OSS: "open-source tools (Yosys, nextpnr, Apicula)", FLOW_GOWIN: "Gowin EDA (vendor tools)"}
SETUP_ENV = "MKBUS_GOWIN_SETUP"            # overrides the setup script of the user settings
FLOW_ENV = "MKBUS_FLOW"                    # overrides the flow of the user settings
MODELS_ENV = "MKBUS_SIM_MODELS"            # overrides the simulation models of the user settings
# Models of the FPGA primitives for the simulation (Icarus Verilog)
SIM_MODELS = {"auto": "as the build flow (Gowin's library with the Gowin flow)",
              "yosys": "open-source models (Yosys): PLL, oscillator and clock blocks are empty boxes",
              "gowin": "Gowin's simulation library: every primitive has a model"}
SIMLIB = ("simlib", "gw1n", "prim_sim.v")  # in <Gowin>/IDE: functional models of the GW1N family (GW1NZ included)
RESERVED_OPTIONS = {"output_base_name", "top_module"}      # the build relies on them


# ---------------------------------------------------------------------------------------------
# settings

def configured_setup(s: dict | None = None) -> str:
    """The setup script (or installation folder) to use: environment variable, else user settings."""
    env = os.environ.get(SETUP_ENV, "").strip()
    if env:
        return env
    s = settings.load() if s is None else s
    gw = s.get("gowin")
    return str(gw.get("setup", "")).strip() if isinstance(gw, dict) else ""


def configured_flow(s: dict | None = None) -> str:
    env = os.environ.get(FLOW_ENV, "").strip().lower()
    if env:
        if env not in FLOWS:
            raise ToolError("%s=%s: unknown flow (oss or gowin)" % (FLOW_ENV, env))
        return env
    s = settings.load() if s is None else s
    return s.get("flow") if s.get("flow") in FLOWS else FLOW_OSS


def configured_sim_models(s: dict | None = None) -> str:
    env = os.environ.get(MODELS_ENV, "").strip().lower()
    if env:
        if env not in SIM_MODELS:
            raise ToolError("%s=%s: unknown choice (auto, yosys or gowin)" % (MODELS_ENV, env))
        return env
    s = settings.load() if s is None else s
    return s.get("sim_models") if s.get("sim_models") in SIM_MODELS else "auto"


# ---------------------------------------------------------------------------------------------
# locating the tools

@dataclass
class Gowin:
    setup: str                 # as configured
    gw_sh: str                 # the command-line shell
    env: dict                  # environment after the setup script


_env_cache: dict = {}
_check_cache: dict = {}
_DUMP = "import json, os, sys; sys.stdout.write('\\n@@mkbus-env@@' + json.dumps(dict(os.environ)))"


def _sourced_env(script: Path) -> dict:
    """The environment after sourcing a setup script (the script is run by the shell it is written for)."""
    if IS_WINDOWS and script.suffix.lower() in (".bat", ".cmd"):
        # one string: /s makes cmd.exe take what is between the outer quotes as it is (not tested on Windows)
        cmd = 'cmd /d /s /c "call "%s" && "%s" -c "%s""' % (script, sys.executable, _DUMP)
    else:
        shell = shutil.which("bash") or shutil.which("sh")
        if not shell:
            raise ToolError("no shell (bash or sh) found to read the setup script %s: give the Gowin installation "
                            "folder instead" % script)
        cmd = [shell, "-c", '. "$1" >&2 && exec "$2" -c "$3"', "mkbus_gw1nz", str(script), sys.executable, _DUMP]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ToolError("cannot run the setup script %s: %s" % (script, e))
    mark = r.stdout.rfind("@@mkbus-env@@")
    if r.returncode or mark < 0:
        tail = " ".join((r.stderr or r.stdout).strip().splitlines()[-3:])
        raise ToolError("the setup script %s failed (exit %d)%s" % (script, r.returncode, ": " + tail if tail else ""))
    try:
        return json.loads(r.stdout[mark + len("@@mkbus-env@@"):])
    except ValueError as e:
        raise ToolError("cannot read the environment set by %s: %s" % (script, e))


def environment(setup: str) -> dict:
    """Environment giving access to Gowin EDA: the setup script sourced, or the folder put on the PATH."""
    path = Path(setup).expanduser()
    if not path.exists():
        raise ToolError("Gowin setup: %s does not exist" % path)
    key = (str(path), path.stat().st_mtime_ns)
    if key not in _env_cache:
        if path.is_dir():
            env = dict(os.environ)
            dirs = [str(d) for d in (path / "IDE" / "bin", path / "bin", path) if d.is_dir()]
            env["PATH"] = os.pathsep.join(dirs + [env.get("PATH", "")])
        else:
            env = _sourced_env(path)
        _env_cache.clear()
        _env_cache[key] = env
    return _env_cache[key]


def locate(setup: str | None = None) -> Gowin:
    """The Gowin tools, or a ToolError saying what to do."""
    setup = configured_setup() if setup is None else setup
    if not setup:
        raise ToolError("Gowin EDA is not set up: give its setup script (or installation folder) on the Setup page "
                        "of the cockpit, or with `mkbus_gw1nz gowin --setup <script>`")
    env = environment(setup)
    exe = shutil.which("gw_sh", path=env.get("PATH", ""))
    if not exe:
        for var in ("GOWIN_HOME", "GOWINHOME"):
            cand = Path(env.get(var, "")) / "IDE" / "bin" / ("gw_sh" + (".exe" if IS_WINDOWS else ""))
            if env.get(var) and cand.exists():
                exe = str(cand)
    if not exe:
        raise ToolError("gw_sh (the Gowin command-line shell) is not on the PATH after %s: the script must add the folder of "
                        "gw_sh (<Gowin>/IDE/bin) to the PATH, or give the Gowin installation folder instead" % setup)
    return Gowin(setup, exe, env)


def run_env(gw: Gowin) -> dict:
    env = dict(gw.env)
    if not IS_WINDOWS:
        # gw_sh is a Qt program: no window is needed, and it must work without a display (ssh, CI)
        env["QT_QPA_PLATFORM"] = "offscreen"
        env.pop("DISPLAY", None)
        env.pop("WAYLAND_DISPLAY", None)
    return env


def check(gw: Gowin, device: str) -> dict:
    """Start gw_sh and select the device (proves that the tools run and know this FPGA).
    Returns {device: its answer, exe: the program that really runs (gw_sh may be a launcher script)}."""
    key = (gw.gw_sh, device, gw.setup)
    if key in _check_cache:
        return _check_cache[key]
    import tempfile
    with tempfile.TemporaryDirectory(prefix="mkbus_gowin_") as d:
        (Path(d) / "check.tcl").write_text("set_device %s\nputs mkbus-exe=[info nameofexecutable]\nputs mkbus-gowin-ok\n" % device)
        try:
            r = subprocess.run([gw.gw_sh, "check.tcl"], cwd=d, env=run_env(gw), capture_output=True, text=True,
                               timeout=120, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise ToolError("gw_sh does not start: %s" % e)
    out = r.stdout + r.stderr
    if "mkbus-gowin-ok" not in out:
        err = next((l.strip() for l in out.splitlines() if "ERROR" in l or "rror" in l), "") or \
            " ".join(out.strip().splitlines()[-2:])
        raise ToolError("gw_sh does not run a script, or does not know the device %s: %s" % (device, err or "no output"))
    m = re.search(r"current device:\s*(.+)", out)
    exe = re.search(r"^mkbus-exe=(.+)$", out, re.M)
    _check_cache[key] = dict(device=m[1].strip() if m else device, exe=exe[1].strip() if exe else "")
    return _check_cache[key]


def ide_dirs(gw: Gowin, device: str) -> list[Path]:
    """Candidates for <Gowin>/IDE, the folder that holds bin/, simlib/ and ipcore/ (best guess first):
    from where gw_sh really is (the one on the PATH may be a launcher script), then other hints."""
    out = []
    try:
        exe = check(gw, device)["exe"]
        if exe:
            out.append(Path(exe).resolve().parent.parent)            # <Gowin>/IDE/bin/gw_sh
    except (ToolError, OSError):
        pass
    out.append(Path(gw.gw_sh).resolve().parent.parent)
    for var in ("GOWIN_HOME", "GOWINHOME"):
        if gw.env.get(var):
            out.append(Path(gw.env[var]) / "IDE")
    if Path(gw.setup).expanduser().is_dir():
        out.append(Path(gw.setup).expanduser() / "IDE")
    return out


def simlib(gw: Gowin, device: str) -> Path | None:
    """Gowin's functional simulation library (prim_sim.v); None: not found.  The file is used where it is,
    never copied."""
    for d in ide_dirs(gw, device):
        f = d.joinpath(*SIMLIB)
        if f.is_file():
            return f
    return None


def ipcore_dir(gw: Gowin, device: str) -> Path | None:
    """The IP catalogue of the installation (<Gowin>/IDE/ipcore); None: not found."""
    for d in ide_dirs(gw, device):
        if (d / "ipcore").is_dir():
            return d / "ipcore"
    return None


def status(setup: str | None, device: str) -> dict:
    """For the Setup page and `doctor`: {setup, ok, error, gw_sh, device, simlib}."""
    setup = configured_setup() if setup is None else setup
    out = dict(setup=setup, ok=False, error="", gw_sh="", device="", simlib="",
               from_env=bool(os.environ.get(SETUP_ENV, "").strip()))
    if not setup:
        return out
    try:
        gw = locate(setup)
        out["gw_sh"] = gw.gw_sh
        out["device"] = check(gw, device)["device"]
        lib = simlib(gw, device)
        out["simlib"] = str(lib) if lib else ""
        out["ok"] = True
    except ToolError as e:
        out["error"] = str(e)
    return out


# ---------------------------------------------------------------------------------------------
# reports (text files written by Gowin's place and route)

def _section(text: str, title: str) -> list[str]:
    """Lines of a numbered section of a report ("2.3 Max Frequency Summary"), up to the next heading."""
    m = re.search(r"^[ \t]*%s[ \t]*$" % re.escape(title), text, re.M)
    if not m:
        return []
    out = []
    for line in text[m.end():].splitlines()[1:]:
        if re.match(r"\d+(\.\d+)*\.? +[A-Z]", line):
            break
        out.append(line)
    return out


def _core(text: str) -> str:
    """The timing report without its table of contents (which repeats every title)."""
    i = text.find("Note:Core Timing Report")
    return text[i:] if i >= 0 else text


def ruled_table(lines: list[str]) -> list[dict]:
    """A table of the timing report: a header line, a rule of ===== groups giving the columns, rows."""
    for i, line in enumerate(lines):
        if re.fullmatch(r"\s*=+(\s+=+)*\s*", line) and "=" in line and i > 0:
            spans = [(m.start(), m.end()) for m in re.finditer(r"=+", line)]
            cuts = [s for s, _ in spans] + [None]
            names = [lines[i - 1][cuts[k]:cuts[k + 1]].strip() for k in range(len(spans))]
            rows = []
            for row in lines[i + 1:]:
                if not row.strip():
                    break
                rows.append({names[k]: row[cuts[k]:cuts[k + 1]].strip() for k in range(len(spans))})
            return rows
    return []


def _num(s: str) -> float | None:
    m = re.search(r"-?\d+(?:\.\d+)?", s or "")
    return float(m[0]) if m else None


def _report(path: Path) -> str:
    """A Gowin report, names as in the user's design (without the generated top level's instance path)."""
    return constraints.unwrap(path.read_text(encoding="utf-8", errors="replace"))


def parse_pnr_report(text: str) -> dict:
    """<name>.rpt.txt: {version, utilization: {resource: (used, total)}, detail: {...}, ports: [...]}."""
    out = dict(version="", utilization={}, detail={}, ports=[])
    m = re.search(r"<Tool Version>:\s*(.+)", text)
    if m:
        out["version"] = m[1].strip()
    for line in _section(text, "3. Resource Usage Summary"):
        cells = [c.strip() for c in line.split("|")]
        if len(cells) < 2:
            continue
        name, usage = cells[0], cells[1]
        m = re.fullmatch(r"(\d+)\s*/\s*(\d+)", usage)
        if m and not name.startswith("--"):
            out["utilization"][name] = (int(m[1]), int(m[2]))
        elif name.startswith("--LUT"):
            for n, what in re.findall(r"(\d+)\s+(LUT|ALU|ROM16)", usage):
                out["detail"][what] = int(n)
        elif name.startswith("--SSRAM") and usage.isdigit():
            out["detail"]["RAM16"] = int(usage)
    head = None
    for line in text.splitlines():
        cells = [c.strip() for c in line.split("|")]
        if cells[0] == "Port Name" and len(cells) > 5:
            head = cells
        elif head and len(cells) == len(head):
            row = dict(zip(head, cells))
            out["ports"].append(dict(port=row["Port Name"].lstrip("\\").strip(), loc=row.get("Loc./Bank", ""), constrained=row.get("Constraint") == "Y",
                                     direction={"in": "input", "out": "output", "io": "inout"}.get(row.get("Dir.", ""), row.get("Dir.", "")),
                                     site=row.get("Site", "")))
        elif head and line.startswith("==="):
            break
    return out


_STEP = {"tC2Q": "clk-to-q", "tINS": "logic", "tNET": "routing", "tIn": "io", "tOut": "io", "tSu": "setup", "tHld": "hold"}


def _path(block: list[str]) -> dict | None:
    """One "PathN" block of the setup analysis: summary, data arrival path, data required path."""
    summary = {}
    for line in block:
        m = re.match(r"([A-Za-z ]+?)\s*:\s*(.*)$", line)
        if m and m[1].strip() not in summary:
            summary[m[1].strip()] = m[2].strip()
    slack = _num(summary.get("Slack", ""))
    if slack is None:
        return None

    def table(title):
        for i, line in enumerate(block):
            if line.strip() == title:
                return ruled_table(block[i + 1:])
        return []
    arrival, required = table("Data Arrival Path:"), table("Data Required Path:")
    # the data path starts at the launching register (tC2Q) or at the input delay of a port (tIn)
    first = next((i for i, r in enumerate(arrival) if r.get("TYPE") in ("tC2Q", "tIn")), None)
    if first is None:
        first = next((i for i, r in enumerate(arrival) if r.get("TYPE")), len(arrival))
    steps, total, logic, routing = [], 0.0, 0.0, 0.0
    for r in arrival[first:]:
        d = _num(r.get("DELAY", "")) or 0.0
        kind = _STEP.get(r.get("TYPE", ""), r.get("TYPE", "").lower() or "other")
        total += d
        if kind == "routing":
            routing += d
        else:
            logic += d
        steps.append(dict(type=kind, delay=d, total=total, where=r.get("NODE", ""), loc=r.get("LOC", ""),
                          note="input delay (constraint)" if r.get("TYPE") == "tIn" else ""))
    for r in required:
        if r.get("TYPE") in ("tSu", "tOut"):
            d = -(_num(r.get("DELAY", "")) or 0.0)
            total += d
            steps.append(dict(type=_STEP[r["TYPE"]], delay=d, total=total, where=r.get("NODE", ""), loc=r.get("LOC", ""),
                              note="output delay (constraint)" if r["TYPE"] == "tOut" else "setup time"))

    def clock(s):
        return s.split(":[")[0].strip()
    return dict(from_clock=clock(summary.get("Launch Clk", "")), to_clock=clock(summary.get("Latch Clk", "")),
                delay=total, budget=total + slack, budget_label="time available", slack=slack, logic=logic, routing=routing,
                levels=int(_num(summary.get("Logic Level", "")) or 0),
                start=dict(cell=summary.get("From", ""), name=summary.get("From", ""), type="", src=[]),
                end=dict(cell=summary.get("To", ""), name=summary.get("To", ""), type="", src=[]),
                steps=steps, lines=[], advice=[])


def parse_timing_report(text: str) -> dict:
    """<name>.tr: {model, setup_violated, hold_violated, clocks: [...], fmax: {clock: (MHz, constraint MHz)},
    tns: {...}, paths: [...], hold_worst}."""
    text = _core(text)

    def count(label):
        m = re.search(r"<%s>:\s*(-?\d+)" % re.escape(label), text)
        return int(m[1]) if m else 0
    m = re.search(r"<Setup Delay Model>:\s*(.+)", text)
    out = dict(model=m[1].strip() if m else "", setup_violated=count("Numbers of Setup Violated Endpoints"),
               hold_violated=count("Numbers of Hold Violated Endpoints"), endpoints=count("Numbers of Endpoints Analyzed"),
               clocks=[], fmax={}, paths=[], hold_worst=None)
    for r in ruled_table(_section(text, "2.2 Clock Summary")):
        period = _num(r.get("Period", ""))
        if r.get("Clock Name") and period:
            out["clocks"].append(dict(name=r["Clock Name"], type=r.get("Type", ""), period=period, mhz=1000.0 / period,
                                      objects=r.get("Objects", ""), master=r.get("Master", "")))
    for r in ruled_table(_section(text, "2.3 Max Frequency Summary")):
        got, want = _num(r.get("Actual Fmax", "")), _num(r.get("Constraint", ""))
        if r.get("Clock Name") and got is not None:
            out["fmax"][r["Clock Name"]] = (got, want or 0.0)
    rows = ruled_table(_section(text, "3.1.2 Hold Paths Table"))
    if rows:
        out["hold_worst"] = _num(rows[0].get("Path Slack", ""))
    blocks, cur = [], None
    for line in _section(text, "3.3.1 Setup Analysis Report"):
        if re.fullmatch(r"\s*Path\d+\s*", line):
            cur = []
            blocks.append(cur)
        elif cur is not None:
            cur.append(line)
    for b in blocks:
        p = _path(b)
        if p:
            out["paths"].append(p)
    return out


# ---------------------------------------------------------------------------------------------
# the build

_MSG = re.compile(r"^(ERROR|WARN|NOTE)\s*\((\w+)\)\s*:\s*(.*)$")


def _tcl(value) -> str:
    s = str(value)
    if "{" in s or "}" in s or ("\\" in s and not IS_WINDOWS):
        raise ToolError("%r cannot be given to Gowin EDA (braces or backslashes in a name)" % s)
    return "{%s}" % s.replace("\\", "/")


def design_ports(p: Project, tc, work: Path, log=print) -> tuple[dict | None, dict | None]:
    """(port bits, elaborated netlist) of the design before the build, when they can be read: from the
    entity for a VHDL top level, else with Yosys (Verilog).  (None, None): Gowin's pin report is the check."""
    from . import flow
    src = vhdl.find_entity(p.vhdl, p.top)
    if src is not None:
        bits = vhdl.ports(src.read_text(encoding="utf-8", errors="replace"), p.top)
        if bits is None:
            log("  note: the ports of the VHDL entity %s have ranges that depend on generics: pins checked after "
                "place and route" % p.top)
        return bits, None
    if not p.sources:
        return None, None
    out = work / "elab.json"
    out.unlink(missing_ok=True)
    lines: list[str] = []
    try:
        rc = flow.run(tc.yosys() + ["-q", "-p", "%s; hierarchy -top %s; proc; %s; write_json %s"
                                    % (sv.read_script(p, tc, top=p.top), p.top, sv.flat(p), p.rel(out))], p.root, work / "elab.log",
                      tc.env(), lines.append)
    except (flow.FlowError, ToolError):
        rc = 1
    if rc or not out.exists():
        log("  note: Yosys cannot read this design (build/gowin/elab.log): ports and constraint names are checked by "
            "Gowin only")
        return None, None
    net = json.loads(out.read_text())
    return (constraints.port_bits(net, p.top) if p.top in net.get("modules", {}) else None), net


CROSSING_NETLIST = "synth.json"            # in build/gowin/: the design as Yosys synthesizes it, for the crossing check


def crossing_netlist(p: Project, tc, work: Path) -> str:
    """Synthesize the design with Yosys too (netlist in build/gowin/), for the structural check of the clock
    domain crossings on the Timing page.  Returns "" when done, else why it could not be (never an error
    of the build: the bitstream is Gowin's)."""
    from . import flow
    out = work / CROSSING_NETLIST
    out.unlink(missing_ok=True)
    if p.vhdl:
        return "the design has VHDL sources, which the open-source synthesis does not read"
    files = p.sources + [f for f in p.gowin_files if f.suffix.lower() in (".v", ".sv")]
    if not files:
        return "no Verilog source"
    try:
        rc = flow.run(tc.yosys() + ["-q", "-p", "%s; %s -top %s -json %s" % (sv.read_script(p, tc, files, top=p.top), flow.SYNTH,
                                                                             p.top, p.rel(out))],
                      p.root, work / "yosys_crossings.log", tc.env(), lambda line: None)
    except (flow.FlowError, ToolError) as e:
        return str(e)
    if rc or not out.exists():
        out.unlink(missing_ok=True)
        return "the open-source synthesis (Yosys) could not read this design: see build/gowin/yosys_crossings.log"
    return ""


def script(p: Project, board: Board, cst: Path, sdc: Path, wrapper: Path | None = None) -> str:
    """The Tcl script for gw_sh.  wrapper: generated top level (ports without a pin, tied inputs)."""
    out = ["# generated by mkbus_gw1nz for %s - do not edit (project.toml, [gowin] options)" % p.name,
           "set_device %s" % board.device]
    for f in p.sources + p.vhdl + p.gowin_files + ([wrapper] if wrapper else []):
        if f.suffix.lower() == ".cst":
            continue                                   # merged into the generated constraint file
        out.append("add_file %s" % _tcl(f.resolve().as_posix()))
    out += ["add_file -type cst %s" % _tcl(cst.resolve().as_posix()), "add_file -type sdc %s" % _tcl(sdc.resolve().as_posix())]
    # Verilog 2001 unless a SystemVerilog file is there: in SystemVerilog mode Gowin warns about (and may not keep)
    # the initial value of "output reg q = 1'b1", which is plain Verilog 2001.  [gowin] options can say otherwise.
    std = "sysv2017" if any(f.suffix.lower() in (".sv", ".svh") for f in p.sources + p.gowin_files) else "v2001"
    opts = {"output_base_name": p.name, "top_module": constraints.WRAP_MODULE if wrapper else p.top, "verilog_std": std,
            "gen_text_timing_rpt": 1}
    for o in board.pack_options:                       # dual-purpose pins used as I/O, as for the open-source flow
        m = re.fullmatch(r"--(\w+)_as_gpio", o)
        if m:
            opts["use_%s_as_gpio" % m[1]] = 1
    for k, v in p.gowin_options.items():
        if k in RESERVED_OPTIONS:
            raise ToolError("[gowin] options: %s is set by the build (project name / top module)" % k)
        opts[k] = int(v) if isinstance(v, bool) else v
    out += ["set_option -%s %s" % (k, _tcl(v)) for k, v in opts.items()]
    out += ["run all", ""]
    return "\n".join(out)


def _relative(p: Project, text: str) -> str:
    """Gowin's messages give absolute paths: ("/abs/rtl/top.v":12) -> (rtl/top.v:12)."""
    root = p.root.resolve().as_posix() + "/"
    work = (p.build_dir / "gowin").resolve().as_posix() + "/"

    def fix(m):
        path = os.path.normpath(m[1]).replace("\\", "/")
        if path.startswith(work) and path.endswith(".sdc"):
            path = p.sdc_name                           # the generated SDC keeps the line numbers of the project's file
        elif path.startswith(root):
            path = path[len(root):]
        elif os.path.isabs(path) and p.owns(path):
            path = p.rel(path)                          # a source outside the project folder: as the cockpit names it
        return "%s:%s" % (path, m[2])
    m = re.match(r'"([^"]+)":(\d+)\s*\|\s*(.*)$', text)          # "file":12 | message
    if m:
        return "%s: %s" % (fix(m), m[3])
    return re.sub(r'\s*\("([^"]+)":(\d+)\)', lambda m: " (%s)" % fix(m), text)      # message("file":12)


def build(p: Project, board: Board, tc, log=print, verbose=False, seed=None):
    """Gowin flow: constraints -> GowinSynthesis -> place and route, timing analysis -> bitstream."""
    from . import flow
    p.require_sources()
    t0 = time.time()
    res = flow.BuildResult(seed=None)
    gw = tc.gowin()
    work = p.build_dir / "gowin"
    if (work / "impl").exists():
        shutil.rmtree(work / "impl", ignore_errors=True)
    work.mkdir(parents=True, exist_ok=True)
    flow.clean_results(p)
    (p.build_dir / "nextpnr.log").unlink(missing_ok=True)
    (work / CROSSING_NETLIST).unlink(missing_ok=True)
    if seed is not None:
        log("note: Gowin's place and route has no seed; try [gowin] options = { place_option = 1..4 } in project.toml")
    for f in p.gowin_files:
        if f.suffix.lower() == ".sdc":
            raise flow.FlowError("[gowin] files: %s: the timing constraints come from the project's SDC file (%s, Constraints "
                                 "page), which Gowin gets whole" % (p.rel(f), p.sdc_name))

    # 1. constraints
    log("[1/4] constraints (pins, timing): %d board pin entries" % len(p.pins))
    bits, net = design_ports(p, tc, work, log)
    pres = constraints.check(board, p.pins, bits) if bits is not None else constraints.parse(board, p.pins)
    for w in pres.warnings:
        log("  warning: " + w)
    if pres.errors:
        for e in pres.errors:
            log("  error: " + e)
        raise flow.FlowError("pin check failed (fix [pins] in project.toml)")
    wrapper = work / (constraints.WRAP_MODULE + ".v")
    wrapper.unlink(missing_ok=True)
    if pres.ties and bits is None:
        raise flow.FlowError("tie = 0/1 in [pins] needs the port list of %s, which cannot be read before the build "
                             "(see above): give those inputs a pin" % p.top)
    if pres.trimmed:
        ranges = constraints.port_ranges(net, p.top) if net is not None else \
            vhdl.port_ranges(vhdl.find_entity(p.vhdl, p.top).read_text(encoding="utf-8", errors="replace"), p.top)
        try:
            wrapper.write_text(constraints.wrapper_verilog(pres, ranges, p.top), encoding="utf-8")
        except ValueError as e:
            raise flow.FlowError(str(e))
        log("  top level %s: generated (%s) around %s, for the ports without a pin / tied" % (
            constraints.WRAP_MODULE, p.rel(wrapper), p.top))
    cst = work / (p.name + ".cst")
    text = constraints.cst_text(board, pres, p.name)
    for f in p.gowin_files:
        if f.suffix.lower() == ".cst":
            text += "\n// ---- %s ([gowin] files)\n%s\n" % (p.rel(f), f.read_text(encoding="utf-8", errors="replace").rstrip("\n"))
    cst.write_text(text, encoding="utf-8")
    flow.log_pin_map(pres, log)
    an = flow.timing_constraints(p, board, net, flow=FLOW_GOWIN, prefix=constraints.WRAP_INST + "/" if pres.trimmed else "")
    auto = sum(c.source == "board" for c in an.clocks)
    log("  timing constraints (%s): %d command(s) for Gowin's timing analysis%s" % (
        p.sdc_name if p.sdc.exists() else "no %s" % p.sdc_name, len(an.gowin),
        " + the clock of the board oscillator" if auto else ""))
    for n in an.notes:
        if n.kind in ("error", "warning"):
            log("  %s: %s%s" % (n.kind, "%s:%d: " % (p.sdc_name, n.line) if n.line else "", n.text))
    if an.errors:
        raise flow.FlowError("timing constraints: %d error(s) in %s (Constraints page)" % (len(an.errors), p.sdc_name))
    sdc = work / (p.name + ".sdc")
    sdc.write_text(an.gowin_sdc(p.name), encoding="utf-8")
    (work / "build.tcl").write_text(script(p, board, cst, sdc, wrapper if pres.trimmed else None), encoding="utf-8")

    # 2-4. gw_sh
    stage = {"n": 1}
    errors, warnings = [], []

    def out(line):
        if "GowinSynthesis start" in line:
            stage["n"] = 2
            log("[2/4] synthesis (GowinSynthesis): top module %s, %d source file(s)" % (p.top, len(p.sources + p.vhdl)))
        elif line.startswith("Reading netlist file") and stage["n"] < 3:
            stage["n"] = 3
            log("[3/4] place and route, timing analysis (Gowin): %s" % board.device)
        elif line.startswith("Bitstream generation in progress"):
            stage["n"] = 4
            log("[4/4] bitstream (Gowin)")
        m = _MSG.match(line.strip())
        if m:
            text = "(%s) %s" % (m[2], _relative(p, constraints.unwrap(m[3])))
            if m[1] == "ERROR":
                errors.append(text)
                log("  error: " + text)
                return
            if m[1] == "WARN":
                warnings.append(text)
                log("  warning: " + text)
                return
        if verbose:
            log(line)
    rc = flow.run([gw.gw_sh, "build.tcl"], work, work / "gowin.log", run_env(gw), out)
    name = {1: "the Gowin tools did not start", 2: "synthesis failed", 3: "place and route failed", 4: "bitstream generation failed"}
    fs = work / "impl" / "pnr" / (p.name + ".fs")
    if rc or not fs.exists():
        raise flow.FlowError("%s: %s" % (name[stage["n"]], errors[0] if errors else "see build/gowin/gowin.log"))

    # results
    rpt_file, tr_file = fs.with_suffix(".rpt.txt"), fs.with_suffix(".tr")
    rpt = parse_pnr_report(_report(rpt_file)) if rpt_file.exists() else dict(utilization={}, ports=[], version="", detail={})
    tr = parse_timing_report(_report(tr_file)) if tr_file.exists() else None
    loose = [x["port"] for x in rpt["ports"] if not x["constrained"]]
    if loose:
        raise flow.FlowError("port(s) without a pin in [pins]: %s. Gowin placed them on pins of its own choice, so the bitstream "
                             "is not kept: give every port a board pin (Pins page)" % ", ".join(loose))
    by_port = {a.bit: a for a in pres.assignments}
    for x in rpt["ports"]:
        a = by_port.get(x["port"])
        if a and a.pin.direction == "in" and x["direction"] != "input":
            raise flow.FlowError("%s is an %s but board pin %s (%s) is input only: the bitstream is not kept"
                                 % (x["port"], x["direction"], a.pin.name, a.pin.where))
    shutil.copyfile(fs, p.bitstream)
    res.bitstream = p.bitstream
    res.utilization = dict(rpt["utilization"])
    res.clocks = an.clocks
    res.warnings = list(warnings)
    if tr:
        res.fmax = dict(tr["fmax"])
        res.timing_ok = not tr["setup_violated"] and not tr["hold_violated"]
        for clk, (got, want) in res.fmax.items():
            if want and got < want:
                res.warnings.append("clock %s misses timing (%.1f < %.3f MHz): the bitstream may not work; see the Timing page" % (clk, got, want))
        if tr["setup_violated"]:
            res.warnings.append("%d endpoint(s) fail the setup check (too slow for the clock, or an I/O delay not met): Timing page"
                                % tr["setup_violated"])
        if tr["hold_violated"]:
            res.warnings.append("%d endpoint(s) fail the hold check: see %s" % (tr["hold_violated"], p.rel(tr_file)))
    else:
        res.warnings.append("no timing report from Gowin (%s missing)" % p.rel(tr_file))
    # clock domain crossings: Gowin does not judge them; the open-source synthesis gives the netlist for the check
    why = crossing_netlist(p, tc, work)
    crossing_line = "not checked: " + why
    if not why:
        try:
            from .timing_report import crossing_list
            found, _ = crossing_list(p, board, timing.Design(json.loads((work / CROSSING_NETLIST).read_text()), p.top), FLOW_GOWIN)
            risky = sum(g["level"] == "bad" for g in found)
            crossing_line = "%d found, %s (structural check with the open-source synthesis): Timing page" % (
                len(found), "%d RISKY" % risky if risky else "none risky")
        except (ValueError, KeyError) as e:
            why = "the netlist of the open-source synthesis could not be read (%s)" % e
            crossing_line = "not checked: " + why
    res.seconds = time.time() - t0
    res.ok = True
    log("")
    log("resources used (Gowin report):")
    for k, (used, avail) in res.utilization.items():
        log("  %-12s %5d / %-5d (%d %%)" % (k, used, avail, 100 * used // avail if avail else 0))
    for clk, (got, want) in res.fmax.items():
        log("timing: clock %s  max %.1f MHz, needed %.3f MHz  %s" % (clk, got, want, "OK" if got >= want else "FAILED: too slow (Timing page)"))
    if tr:
        log("timing: setup %s, hold %s  (%d endpoints, %s)" % (
            "OK" if not tr["setup_violated"] else "FAILED on %d endpoint(s)" % tr["setup_violated"],
            "OK" if not tr["hold_violated"] else "FAILED on %d endpoint(s)" % tr["hold_violated"], tr["endpoints"], tr["model"]))
    log("clock domain crossings: " + crossing_line)
    flow.save_result(p, res, FLOW_GOWIN, tool=rpt.get("version", ""), reports=dict(
        timing=p.rel(tr_file), timing_html=p.rel(fs.with_suffix(".tr.html")), pnr=p.rel(rpt_file),
        pnr_html=p.rel(fs.with_suffix(".rpt.html")), pins_html=p.rel(fs.with_suffix(".pin.html")),
        power_html=p.rel(fs.with_suffix(".power.html")), synthesis_html=p.rel(work / "impl" / "gwsynthesis" / (p.name + "_syn.rpt.html"))),
        detail=rpt.get("detail", {}), ports={x["port"]: x["direction"] for x in rpt["ports"]}, crossings_note=why)
    if not res.timing_ok:
        log("TIMING FAILED: the bitstream is written, but the design may not work (Timing page)")
    log("bitstream: %s  (%.1f s, Gowin EDA %s)" % (p.rel(res.bitstream), res.seconds, rpt.get("version", "")))
    return res


# ---------------------------------------------------------------------------------------------
# views of a Gowin build (Timing page, Chip map page)

def timing_view(p: Project, saved: dict, board: Board | None = None) -> dict:
    """Timing page data from Gowin's timing report, in the shape timing_report.load() gives for nextpnr.
    The clock domain crossings come from the netlist that the build made with the open-source synthesis."""
    tr_file = p.build_dir / "gowin" / "impl" / "pnr" / (p.name + ".tr")
    if not tr_file.exists():
        return dict(built=False, error="", flow=FLOW_GOWIN)
    tr = parse_timing_report(_report(tr_file))
    info = {c["name"]: c for c in tr["clocks"]}
    clocks = []
    for name, (got, want) in tr["fmax"].items():
        c = info.get(name, {})
        period = c.get("period") or (1000.0 / want if want else None)
        crit = 1000.0 / got if got else None
        clocks.append(dict(name=name, net=c.get("objects", ""), need_mhz=want or None, fmax=got, period=period, crit=crit,
                           slack=(period - crit) if period and crit else None, ok=(got >= want) if want else None,
                           how="%s clock on %s%s" % (c.get("type", "").lower() or "a", c.get("objects", "?"),
                                                     ", from %s" % c["master"] if c.get("master") else ""),
                           source="gowin", line=None))
    listed = {c["name"] for c in clocks}
    idle = [c["name"] for c in tr["clocks"] if c["name"] not in listed]     # clocks that time no path (unused PLL outputs)
    clocks.sort(key=lambda c: (c["ok"] is not False, c["ok"] is None, c["name"]))
    paths = sorted(tr["paths"], key=lambda x: x["slack"])
    worst = {}
    for x in paths:                                     # the slowest path of each pair of clocks
        worst.setdefault((x["from_clock"], x["to_clock"]), x)
    shown = [x for x in paths if x["slack"] < 0][:10]
    shown += [x for x in worst.values() if x not in shown]
    for x in shown:
        if x["slack"] < 0:
            io = [s for s in x["steps"] if s["type"] == "io"]
            if io:
                x["advice"].append("this path goes through a pin: %.2f ns of it is the %s of the SDC file. Check that value, "
                                   "and keep a register right at the pin" % (sum(s["delay"] for s in io), io[0]["note"].split(" (")[0]))
            if x["routing"] > 0.55 * x["delay"]:
                x["advice"].append("%.0f %% of the delay is routing: reduce the fan-out of the signals on this path, or try "
                                   "another place option ([gowin] options = { place_option = 1..4 })" % (100 * x["routing"] / x["delay"]))
            if x["levels"] >= 4:
                x["advice"].append("%d logic levels: add a register in the middle (pipeline), or lower the clock frequency "
                                   "(Constraints page)" % x["levels"])
    from .timing_report import crossing_list, stale
    crossings, note = None, saved.get("crossings_note", "")
    netlist = p.build_dir / "gowin" / CROSSING_NETLIST
    if netlist.exists():
        try:
            crossings, _ = crossing_list(p, board or Board(), timing.Design(json.loads(netlist.read_text()), p.top), FLOW_GOWIN)
        except (ValueError, KeyError) as e:
            note = "the netlist of the open-source synthesis could not be read (%s)" % e
    return dict(built=True, flow=FLOW_GOWIN, stale=stale(p), seed=None, time=saved.get("time"), crossings_note=note,
                timing_ok=not tr["setup_violated"] and not tr["hold_violated"], clocks=clocks, untimed=[], idle=idle,
                paths=shown, histogram=[], crossings=crossings, not_checked={}, sdc=p.sdc_name,
                hold=dict(violated=tr["hold_violated"], worst=tr["hold_worst"]), setup_violated=tr["setup_violated"],
                model=tr["model"], endpoints=tr["endpoints"], reports=saved.get("reports", {}), tool=saved.get("tool", ""))


def resources_view(p: Project, board: Board, saved: dict) -> dict:
    """Resources card of the Chip map page from Gowin's report (Gowin gives no placement to draw)."""
    util, detail = saved.get("utilization", {}), saved.get("detail", {})
    rows = []
    for key, label, name, hint in (("logic", "Logic (LUT, ALU, ROM16)", "Logic", "LUT and adder cells"),
                                   ("dff", "Registers", "Register", "flip-flops, including those in the I/O cells"),
                                   ("cls", "Logic slices (CLS)", "CLS", "slices with at least one cell: how spread out the design is")):
        if name in util:
            used, total = util[name]
            rows.append(dict(key=key, label=label, used=used, total=total, hint=hint, levels=(70, 90) if key != "cls" else None))
    if "ALU" in detail:
        rows.insert(1, dict(key="alu_info", label="of which adder cells (ALU)", used=detail["ALU"], total=util.get("Logic", (0, 0))[1],
                            hint="+, -, counters, comparators", levels=None))
    if "I/O Port" in util:
        rows.append(dict(key="io", label="I/O pins (board)", used=util["I/O Port"][0], total=len(board.pins), hint="user pins of this board",
                         levels=None))
    for name, (used, total) in util.items():
        if name not in ("Logic", "Register", "CLS", "I/O Port"):
            rows.append(dict(key=name.lower(), label=name, used=used, total=total, hint="from Gowin's report", levels=(75, 100), hard=True))
    timing_rows = [dict(clock=k, achieved=round(a, 1), target=round(t, 3), margin=round(100.0 * (a - t) / t, 0) if t else None)
                   for k, (a, t) in saved.get("fmax", {}).items()]
    return dict(rows=rows, timing=timing_rows, source="gowin", mux=0)
