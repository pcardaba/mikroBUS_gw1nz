"""mkbus_gw1nz command line.  Run `mkbus_gw1nz -h` (or `python -m mkbus_gw1nz -h`)."""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import sys
import tempfile
from pathlib import Path

from . import __version__, cables, flow, gowin, project, settings, toolchain
from .board import Board
from .flow import FlowError
from .project import ProjectError
from .toolchain import ToolError, Toolchain

TEMPLATES = Path(__file__).with_name("templates")
EMPTY = "empty"                         # not a folder: a project.toml only, the user brings the sources
EMPTY_TITLE = "project.toml only: add your own sources (they may be anywhere)"

_EMPTY_TOML = """# mkbus_gw1nz project file.  Board pins: `mkbus_gw1nz pins`.
[project]
name = %(name)s
top = "top"                      # top-level module: change it to yours
sources = []                     # Verilog / SystemVerilog (and VHDL, Gowin flow) files or globs, relative to this
                                 # folder or absolute; files outside the folder are fine: ["rtl/*.v", "../common/uart.v"]
# testbench = ["sim/tb.v"]       # optional: without a testbench the simulation is skipped
# tb_top = "tb"                  # top module of the testbench
# exclude = ["rtl/old_*.v"]      # files left out of sources / testbench (globs or folders)
# reader = "auto"                # Yosys reader: auto (slang, full SystemVerilog, when a source is .sv), slang, yosys

[program]
cable = "auto"                    # JTAG adapter: auto-detect, or an openFPGALoader cable name (mkbus_gw1nz cables)

%(pins_help)s[pins]
"""


def templates() -> list[tuple[str, str]]:
    """(name, title) of the project templates, the empty project first."""
    out = [(EMPTY, EMPTY_TITLE)]
    for d in sorted(TEMPLATES.iterdir()):
        if (d / "project.toml").exists():
            rd = d / "README.md"
            out.append((d.name, rd.read_text(encoding="utf-8").splitlines()[0].lstrip("# ") if rd.exists() else ""))
    return out


def _tc(args) -> Toolchain:
    return Toolchain(getattr(args, "toolchain", None), getattr(args, "flow", None), sim_models=getattr(args, "models", None))


def _gowin_report(board: Board, flow_name: str) -> bool:
    """Print the state of the Gowin EDA setup; False when the Gowin flow is chosen but cannot run."""
    st = gowin.status(None, board.device)
    print("build flow: %s" % gowin.FLOWS[flow_name])
    if not st["setup"]:
        print("Gowin EDA: not set up (optional: `mkbus_gw1nz gowin --setup <script or folder>`)")
    elif st["ok"]:
        print("Gowin EDA: %s\n  gw_sh      %s\n  device     %s\n  sim models %s" % (
            st["setup"], st["gw_sh"], st["device"], st["simlib"] or "not found (simulation uses the open-source models)"))
    else:
        print("Gowin EDA: %s   <-- problem\n  %s" % (st["setup"], st["error"]))
    return st["ok"] or flow_name != gowin.FLOW_GOWIN


# ---------------------------------------------------------------------------------------------
def cmd_doctor(args) -> int:
    ok = True
    print("mkbus_gw1nz %s, Python %s, %s %s" % (__version__, platform.python_version(), platform.system(), platform.machine()))
    board = Board()
    print("board: %s rev %s, FPGA %s, %d user pins" % (board.data["board"], board.data["rev"], board.device, len(board.pins)))
    try:
        tc = _tc(args)
    except ToolError as e:
        print("toolchain: ERROR %s" % e)
        return 1
    print("toolchain: %s%s" % (tc.provider, "  (OSS CAD Suite %s in %s)" % (toolchain.OSS_CAD_DATE, tc.oss) if tc.oss else ""))
    for tool, ver in tc.versions().items():
        bad = ver.startswith("error") or ver == "not installed"
        ok &= not bad
        print("  %-10s %s%s" % (tool, ver, "   <-- problem" if bad else ""))
    ok &= _gowin_report(board, tc.flow)
    print("optional programs:")
    for name, why in (("openFPGALoader", "programming"), ("iverilog", "simulation"), ("gtkwave", "waveforms"),
                      ("surfer", "waveforms")):
        exe = tc.find(name)
        print("  %-15s %s" % (name, exe or "missing (%s)" % why))
    exe = tc.find("openFPGALoader")
    if not exe:
        print("\nprogrammer: openFPGALoader is missing.")
        print("  All systems:   mkbus_gw1nz setup --full   (tested openFPGALoader, used before any system one)")
        print("  Linux, also:   sudo apt install openfpgaloader   (Debian 13's 0.13.1: slow flash writes with CH347)")
        return 0 if ok else 1
    version = flow.loader_version(tc)
    print("\nprogrammer: %s" % flow.loader_describe(tc, version))
    print("\nJTAG adapters:")
    try:
        found = cables.scan(tc)
        names = cables.list_cables(tc)
    except ToolError as e:
        print("  error: %s" % e)
        return 1
    for a in found:
        print("  %s  -> cable %s" % (a.describe(), a.cable(names)))
        if not a.accessible:
            print("    " + cables.access_hint(a))
        if flow.loader_too_old(a.cable(names), version):
            print("    openFPGALoader %s: flash writes with this adapter take a random 20 s to 1.5 min (CH347 "
                  "driver bug, fixed in 1.1.0).  Fix: mkbus_gw1nz setup --full" % ".".join(map(str, version)))
    if not found:
        print("  none found.  Plug the adapter in (Waveshare CH347: JTAG mode, USB ID 1a86:55dd).")
        print("  Any adapter supported by openFPGALoader works: `mkbus_gw1nz cables --all`.")
        print("  Seen by the system but not here?  " + cables.access_hint())
    return 0 if ok else 1


def _capture(cmd, env) -> str:
    import subprocess
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60)
        return r.stdout + r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return "error: %s" % e


def cmd_setup(args) -> int:
    if not toolchain.web_libs_ok() or args.force:
        toolchain.install_web_libs(force=args.force)
    if args.full:
        toolchain.install_oss_cad(force=args.force)
    else:
        print("The core tools (Yosys, nextpnr, Apicula) come with the Python package: nothing to do.")
        print("Add --full for the OSS CAD Suite (programmer, simulator, waveform viewer, native tools; "
              "download about 0.6-0.75 GB, 2.5 GB on disk).")
    return cmd_doctor(args)


def cmd_gowin(args) -> int:
    """Show or change the Gowin EDA setup (saved for the user, shared with the cockpit)."""
    s = settings.load()
    changed = False
    if args.clear:
        s.pop("gowin", None)
        s["flow"] = gowin.FLOW_OSS
        changed = True
    if args.setup:
        path = Path(args.setup).expanduser()
        if not path.exists():
            raise ToolError("%s does not exist" % path)
        s["gowin"] = dict(setup=str(path.resolve()))
        changed = True
    if args.use:
        s["flow"] = args.use
        changed = True
    if args.sim_models:
        s["sim_models"] = args.sim_models
        changed = True
    if changed:
        settings.save(s)
    if os.environ.get(gowin.SETUP_ENV):
        print("(%s is set: it replaces the saved setup script)" % gowin.SETUP_ENV)
    ok = _gowin_report(Board(), gowin.configured_flow(s))
    print("simulation models: %s" % gowin.SIM_MODELS[gowin.configured_sim_models(s)])
    return 0 if ok else 1


def cmd_udev(args) -> int:
    ids = list(args.usb_id)
    if not ids:
        try:
            ids = [a.usb_id for a in cables.scan(_tc(args))]
        except ToolError:
            ids = []
    if not ids:
        print("No adapter detected: plug it in, or give its USB ID (lsusb shows it), e.g.\n"
              "  mkbus_gw1nz udev 1a86:55dd      (WCH CH347, e.g. Waveshare USB to JTAG)")
        return 1
    path = "/etc/udev/rules.d/60-mkbus-gw1nz-jtag.rules"
    print("udev rule for %s (Linux). Install it with:\n" % ", ".join(ids))
    print("  sudo tee %s >/dev/null <<'EOF'\n%sEOF" % (path, cables.udev_rules(ids)))
    print("  sudo udevadm control --reload-rules && sudo udevadm trigger")
    print("\nthen unplug / replug the adapter (your user should be in the plugdev group, or logged in locally).")
    return 0


def cmd_cables(args) -> int:
    tc = _tc(args)
    names = cables.list_cables(tc)
    found = cables.scan(tc)
    print("adapters plugged in:")
    for a in found:
        print("  %s  -> cable %s" % (a.describe(), a.cable(names)))
    if not found:
        print("  none")
    if args.all:
        print("\ncables supported by openFPGALoader (name, USB ID):")
        for n, (v, p) in sorted(names.items(), key=lambda kv: kv[0].lower()):
            print("  %-24s %04x:%04x" % (n, v, p))
    else:
        print("\ncommon cables: %s   (all: --all)" % ", ".join(c for c in cables.COMMON if c in names))
    print("\nUse one with  program -c <cable>  or  [program] cable = \"<cable>\"  (default \"auto\": detect).")
    return 0


def cmd_templates(args) -> int:
    for name, desc in templates():
        print("  %-12s %s" % (name, desc))
    return 0


def new_project(dest: Path, template: str | None, name: str | None = None) -> Path:
    """Create a project: from a template (into a new or empty folder), or empty (template None / "empty":
    project.toml only, also in a folder that already holds the design files)."""
    dest = Path(dest).expanduser()
    if template in (None, "", EMPTY):
        if (dest / project.PROJECT_FILE).exists():
            raise ProjectError("%s already has a %s: open it instead" % (dest, project.PROJECT_FILE))
        if dest.exists() and not dest.is_dir():
            raise ProjectError("%s is a file, not a folder" % dest)
        dest.mkdir(parents=True, exist_ok=True)
        text = _EMPTY_TOML % dict(name=json.dumps(name or dest.resolve().name, ensure_ascii=False),
                                  pins_help=project._PINS_HELP)
        (dest / project.PROJECT_FILE).write_text(text, encoding="utf-8")
        return dest
    src = TEMPLATES / template
    if not (src / "project.toml").exists():
        raise ProjectError("unknown template %r (see `mkbus_gw1nz templates`)" % template)
    if dest.exists() and any(dest.iterdir()):
        raise ProjectError("%s exists and is not empty (a template needs a new folder; the empty project "
                           "can go into a folder that has files)" % dest)
    shutil.copytree(src, dest, dirs_exist_ok=True, ignore=shutil.ignore_patterns("build", "__pycache__"))
    name = name or dest.resolve().name
    toml = dest / "project.toml"
    line = "name = %s" % json.dumps(name, ensure_ascii=False)       # a function: no \1 / backslash surprises
    toml.write_text(re.sub(r'(?m)^name = ".*"$', lambda _m: line, toml.read_text(encoding="utf-8"), count=1),
                    encoding="utf-8")
    return dest


def cmd_new(args) -> int:
    dest = new_project(Path(args.dir), args.template, args.name)
    if args.template == EMPTY:
        print("created the empty project %s. Next: list your sources and the top module in %s, then\n"
              "  cd %s\n  mkbus_gw1nz build" % (dest, dest / project.PROJECT_FILE, dest))
    else:
        print("created %s from template %s. Next:\n  cd %s\n  mkbus_gw1nz build" % (dest, args.template, dest))
    return 0


def cmd_pins(args) -> int:
    board = Board()
    used = {}
    if args.project:
        p = project.load(args.project)
        from . import constraints
        for a in constraints.parse(board, p.pins).assignments:
            used[a.pin.name] = a.bit
    print("%-7s %-7s %-4s %-14s %-11s %-6s %s" % ("pin", "Gowin", "pkg", "where", "silkscreen", "pull", "notes"))
    for p in board.pins:
        if args.free and p.name in used:
            continue
        notes = "; ".join(p.notes)
        if p.name in used:
            notes = "USED by %s. %s" % (used[p.name], notes)
        print("%-7s %-7s %-4d %-14s %-11s %-6s %s" % (p.name, p.io, p.fpga_pin, p.where, p.silk or "", p.default_pull, notes))
    print("\nUse any of: board name (SCK), Gowin name (IOR7A), connector pin (J1.4), package pin (27).")
    return 0


def cmd_build(args) -> int:
    p = project.load(args.project)
    res = flow.build(p, Board(), _tc(args), verbose=args.verbose, seed=args.seed)
    return 0 if res.ok else 1


def cmd_sim(args) -> int:
    tc = _tc(args)
    p = project.load(args.project)
    vcd = flow.simulate(p, tc)
    if vcd:
        print("waveform: %s" % p.rel(vcd))
        if args.view:
            flow.view_waves(tc, vcd)
    return 0


def cmd_program(args) -> int:
    p = project.load(args.project)
    flow.program(p, _tc(args), flash=args.flash, cable=args.cable)
    return 0


def cmd_erase(args) -> int:
    if not args.yes:
        answer = input("Erase the FPGA's SRAM and internal flash (the design stored on the board is lost)? [y/N] ")
        if answer.strip().lower() not in ("y", "yes"):
            print("nothing erased")
            return 1
    flow.erase(_tc(args), args.cable)
    return 0


def cmd_detect(args) -> int:
    return flow.detect(_tc(args), args.cable)


def cmd_pll(args) -> int:
    out = Path(args.output or "pll_%s.v" % ("%g" % args.mhz).replace(".", "_"))
    flow.pll(Board(), _tc(args), args.mhz, out, args.module, args.fin)
    print("written %s (module %s). Experimental: the GW1NZ-1 PLL settings are not hardware-tested upstream." % (out, args.module))
    return 0


def cmd_check(args) -> int:
    from . import checks
    tc = _tc(args)
    p = project.load(args.project)
    r = checks.Checker().run(p, tc)
    msgs = r["problems"] + [m for f in r["files"] for m in f["messages"]] + r["elab"]["messages"]
    if args.lint and not r["problems"]:
        try:
            msgs += checks.lint(p, tc, log=lambda l: None)
        except FileNotFoundError as e:
            print("lint skipped: %s" % e)
    for m in msgs:
        where = "%s:%s: " % (m["file"], m["line"]) if m["file"] and m["line"] else ("%s: " % m["file"] if m["file"] else "")
        print("%s%s: %s" % (where, m["kind"], m["text"]))
    # timing constraints: against the elaborated design when it is OK, else syntax and values only
    elab = p.build_dir / "elab.json"
    an = flow.timing_constraints(p, Board(), elab if r["elab"]["ok"] and not r["elab"]["skipped"] and elab.exists() else None,
                                 flow=tc.flow)
    for n in an.notes:
        if n.kind in ("error", "warning"):
            msgs.append(dict(file=p.sdc_name, line=n.line, kind=n.kind, text=n.text))
            print("%s%s: %s" % ("%s:%s: " % (p.sdc_name, n.line) if n.line else p.sdc_name + ": ", n.kind, n.text))
    for c in an.clocks:
        print("clock %-14s %10.6g MHz  %s" % (c.name, c.mhz, c.how))
    unchecked = 0 if tc.flow == gowin.FLOW_GOWIN else len(an.io_delays) + sum(n.kind == "kept" for n in an.notes)
    if unchecked:
        print("%s: %d line(s) kept but not checked by the open-source tools (I/O delays, false paths, ...)" % (p.sdc_name, unchecked))
    errors = sum(m["kind"] == "error" for m in msgs)
    warnings = sum(m["kind"] == "warning" for m in msgs)
    design = ("skipped (fix the project problems first)" if r["problems"] else "skipped (fix the syntax errors first)") \
        if r["elab"]["skipped"] else (r["elab"].get("note") or "OK" if r["elab"]["ok"] else "errors")
    print("%d file(s) checked, design (top %s): %s.  %d error(s), %d warning(s)" % (len(r["files"]), p.top, design, errors, warnings))
    return 1 if errors else 0


def cmd_gui(args) -> int:
    from .gui import serve
    serve(args.project, port=args.port, open_browser=not args.no_browser, toolchain_name=args.toolchain, flow_name=args.flow)
    return 0


def cmd_selftest(args) -> int:
    """Build (and simulate, if Icarus Verilog is available) every template in a temporary folder."""
    tc = _tc(args)
    board = Board()
    failed = []
    with tempfile.TemporaryDirectory(prefix="mkbus_selftest_") as tmp:
        for t in sorted(d.name for d in TEMPLATES.iterdir() if (d / "project.toml").exists()):
            print("=== %s" % t)
            try:
                p = project.load(new_project(Path(tmp) / t, t))
                from . import checks
                chk = checks.Checker().run(p, tc)
                print("  check: %d error(s), %d warning(s)" % (chk["errors"], chk["warnings"]))
                if chk["errors"] or chk["warnings"]:
                    failed.append(t)
                res = flow.build(p, board, tc, log=lambda l: None)
                util = ", ".join("%s %d" % (k, u) for k, (u, a) in sorted(res.utilization.items()) if u and k in ("LUT4", "DFF", "IOB", "rPLL", "BSRAM", "Logic", "Register", "I/O Port"))
                fm = ", ".join("%.0f MHz" % g for g, w in res.fmax.values())
                print("  build OK (%.0f s): %s; fmax %s%s" % (res.seconds, util, fm, "; " + "; ".join(res.warnings) if res.warnings else ""))
                if res.warnings:
                    failed.append(t)
                if p.testbench and tc.find("iverilog"):
                    lines = []
                    flow.simulate(p, tc, log=lines.append)
                    verdict = [l for l in lines if "PASS" in l or "FAIL" in l or "SKIPPED" in l]     # (SKIPPED: not a failure)
                    print("  sim: %s" % (verdict[-1].strip() if verdict else "ran (no PASS/FAIL line)"))
                    if not verdict or "FAIL" in verdict[-1]:
                        failed.append(t)
            except (FlowError, ProjectError, ToolError) as e:
                print("  FAILED: %s" % e)
                failed.append(t)
    print("\nselftest: %s" % ("all OK" if not failed else "FAILED: " + ", ".join(sorted(set(failed)))))
    return 1 if failed else 0


# ---------------------------------------------------------------------------------------------
def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="mkbus_gw1nz", description="FPGA design flow for the mikroBUS_gw1nz board (GW1NZ-LV1 FPGA): "
                                 "open-source tools, or Gowin EDA when it is installed.")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("--toolchain", choices=("yowasp", "oss-cad-suite"),
                    help="open-source tools for synthesis / place and route / pack (default: OSS CAD Suite if installed, else YoWASP)")
    ap.add_argument("--flow", choices=tuple(gowin.FLOWS),
                    help="build with the open-source tools (oss) or with Gowin EDA (gowin); default: the saved choice "
                         "(`mkbus_gw1nz gowin --use ...`, or the Setup page of the cockpit), else oss")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="command")

    def add(name, func, help_):
        s = sub.add_parser(name, help=help_, description=help_)
        s.set_defaults(func=func)
        return s

    add("doctor", cmd_doctor, "check the tools and the JTAG adapter")
    s = add("setup", cmd_setup, "install optional tools")
    s.add_argument("--full", action="store_true", help="download the OSS CAD Suite %s (programmer, simulator, viewers)" % toolchain.OSS_CAD_DATE)
    s.add_argument("--force", action="store_true", help="download again")
    s = add("gowin", cmd_gowin, "show or set up the optional Gowin EDA (vendor) tools")
    s.add_argument("--setup", metavar="PATH", help="script to source that puts Gowin's gw_sh on the PATH, or the Gowin installation folder")
    s.add_argument("--use", choices=tuple(gowin.FLOWS), help="flow used by `build` from now on: oss or gowin")
    s.add_argument("--sim-models", choices=tuple(gowin.SIM_MODELS), help="models of the FPGA primitives for `sim`: Gowin's simulation "
                   "library, the open-source models of Yosys, or auto (default): as the build flow")
    s.add_argument("--clear", action="store_true", help="forget the Gowin setup and go back to the open-source flow")
    s = add("udev", cmd_udev, "print the Linux udev rule giving access to the JTAG adapter")
    s.add_argument("usb_id", nargs="*", help="vid:pid (default: the adapters detected)")
    s = add("cables", cmd_cables, "list the JTAG adapters plugged in and the supported cables")
    s.add_argument("--all", action="store_true", help="list every cable openFPGALoader supports")
    add("templates", cmd_templates, "list project templates")
    s = add("new", cmd_new, "create a project (from a template, or empty)")
    s.add_argument("dir")
    s.add_argument("-t", "--template", default="blinky",
                   help="template name (mkbus_gw1nz templates), or \"empty\": project.toml only (default: blinky)")
    s.add_argument("--name", help="project name (default: folder name)")
    s = add("pins", cmd_pins, "list the board pins usable in [pins]")
    s.add_argument("-p", "--project", help="mark the pins used by this project")
    s.add_argument("--free", action="store_true", help="only pins not used by --project")
    s = add("build", cmd_build, "synthesize, place and route, generate the bitstream")
    s.add_argument("project", nargs="?", default=".")
    s.add_argument("-v", "--verbose", action="store_true", help="show the full tool output")
    s.add_argument("--seed", type=int, help="placement seed (try another one if timing fails)")
    s = add("sim", cmd_sim, "run the testbench with Icarus Verilog")
    s.add_argument("project", nargs="?", default=".")
    s.add_argument("--view", action="store_true", help="open the waveform in GTKWave / Surfer")
    s.add_argument("--models", choices=tuple(gowin.SIM_MODELS), help="models of the FPGA primitives: gowin (simulation library of "
                   "Gowin EDA: PLL, oscillator, clock blocks really simulate), yosys (open-source), auto: as the build flow")
    s = add("program", cmd_program, "load the bitstream into the FPGA over JTAG")
    s.add_argument("project", nargs="?", default=".")
    s.add_argument("-f", "--flash", action="store_true", help="write the internal flash (kept after power-off)")
    s.add_argument("-c", "--cable", help="openFPGALoader cable (default: [program] cable of project.toml, \"auto\" = detect)")
    s = add("erase", cmd_erase, "erase the FPGA's SRAM and internal flash (blank at power-up: back to SRAM-only work)")
    s.add_argument("-c", "--cable", default=cables.AUTO, help="openFPGALoader cable (default: detect)")
    s.add_argument("-y", "--yes", action="store_true", help="do not ask for confirmation")
    s = add("detect", cmd_detect, "read the FPGA ID over JTAG")
    s.add_argument("-c", "--cable", default=cables.AUTO, help="openFPGALoader cable (default: detect)")
    s = add("pll", cmd_pll, "write a Verilog PLL module for an output frequency (experimental)")
    s.add_argument("mhz", type=float, help="output frequency in MHz")
    s.add_argument("-o", "--output", help="Verilog file (default pll_<mhz>.v)")
    s.add_argument("-m", "--module", default="pll")
    s.add_argument("--fin", type=float, help="input frequency (default: the 24.576 MHz oscillator)")
    s = add("check", cmd_check, "check the sources (syntax of each file, then the design) and the timing constraints (no synthesis)")
    s.add_argument("project", nargs="?", default=".")
    s.add_argument("--lint", action="store_true", help="also run the Verilator lint (more thorough)")
    s = add("gui", cmd_gui, "open the cockpit (graphical interface in the web browser)")
    s.add_argument("project", nargs="?", help="project folder to open (default: the last one)")
    s.add_argument("--port", type=int, default=0, help="local port (default: any free port)")
    s.add_argument("--no-browser", action="store_true", help="do not open the browser")
    add("selftest", cmd_selftest, "build every template (checks the installation)")
    return ap


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        return args.func(args)
    except (FlowError, ProjectError, ToolError) as e:
        sys.stdout.flush()
        print("error: %s" % e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
