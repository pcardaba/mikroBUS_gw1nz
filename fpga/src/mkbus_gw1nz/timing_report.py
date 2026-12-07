"""Timing results of the last build, for the Timing page: per-clock verdict, critical paths with their
source lines, slack histogram, clock domain crossings and what was not checked.

Sources: build/report.json (nextpnr --report: fmax and one critical path per clock), build/nextpnr.log
(slack histogram), build/clocks.json (clock names, written by the build), build/synth.json (register
names, crossings) and build/pnr.json (cell types)."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import timing
from .board import Board
from .project import Project

_SRC = re.compile(r"^(?P<file>[^:|]+):(?P<line>\d+)(?:\.\d+)?(?:-\d+(?:\.\d+)?)?$")
_HIST = re.compile(r"\[\s*(-?\d+),\s*(-?\d+)\)\s*\|([*+ ]*)")
_EDGE = re.compile(r"^(posedge|negedge)\s+(.+)$")


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def sources(p: Project, attr) -> list[dict]:
    """[{file, line}] of the project files in a Yosys src attribute ("a.v:3.5-3.9|b.v:7.1-7.4") or list."""
    items = attr if isinstance(attr, list) else str(attr or "").split("|")
    out = []
    for it in items:
        m = _SRC.match(it.strip())
        if not m:
            continue
        f = m["file"]
        target = (p.root / f).resolve()
        if p.root.resolve() not in target.parents or not target.is_file():
            continue                                    # Yosys / Gowin library files
        d = dict(file=Path(f).as_posix(), line=int(m["line"]))
        if d not in out:
            out.append(d)
    return out


def histogram(log_text: str) -> list[dict]:
    """Bins (ns) of the last slack histogram of the nextpnr log (after routing)."""
    i = log_text.rfind("Slack histogram:")
    if i < 0:
        return []
    out = []
    for line in log_text[i:].splitlines()[1:]:
        m = _HIST.search(line)
        if m:
            out.append(dict(lo=int(m[1]) / 1000.0, hi=int(m[2]) / 1000.0, count=m[3].count("*") + m[3].count("+")))
        elif out and "legend" not in line and "represents" not in line:
            break
    return out


def stale(p: Project) -> bool:
    """True when a source, the SDC file or project.toml changed after the last build."""
    rep = next((f for f in (p.build_dir / "build.json", p.build_dir / "report.json") if f.exists()), None)
    if rep is None:
        return False
    t = rep.stat().st_mtime
    files = list(p.sources) + list(p.vhdl) + list(p.gowin_files) + [p.sdc, p.root / "project.toml"]
    return any(f.exists() and f.stat().st_mtime > t for f in files)


def crossing_list(p: Project, board: Board, design: timing.Design, flow_name: str = timing.FLOW_OSS) -> tuple[list, timing.Analysis]:
    """Clock domain crossings of a synthesized netlist (timing.crossings), with the clocks of the project's
    SDC file and the source lines of the project; also returns the analysis of the SDC file."""
    from .flow import board_clock_port
    port = board_clock_port(board, p.pins)
    text = p.sdc.read_text(encoding="utf-8", errors="replace") if p.sdc.exists() else ""
    an = timing.analyse(text, design, (port, board.clock_mhz) if port else None, flow_name)
    out = []
    for g in timing.crossings(design, an.clock_of):
        g["src_lines"] = sources(p, g.pop("src_attr", ""))
        out.append(g)
    return out, an


def load(p: Project, board: Board) -> dict:
    from . import flow, gowin
    last = flow.last_result(p)
    if last.get("flow") == timing.FLOW_GOWIN:               # the last build was made by Gowin EDA: its own report
        return gowin.timing_view(p, last, board)
    rep_path = p.build_dir / "report.json"
    rep = _json(rep_path)
    if rep is None:
        log = p.build_dir / "nextpnr.log"
        err = ""
        if log.exists():
            err = next((l.strip() for l in log.read_text(encoding="utf-8", errors="replace").splitlines() if "ERROR" in l), "")
        return dict(built=False, error=err, flow=timing.FLOW_OSS)
    saved = _json(p.build_dir / "clocks.json") or {}
    names = saved.get("names", {})
    free = set(saved.get("unconstrained", []))
    info = {c["name"]: c for c in saved.get("clocks", [])}
    log_text = (p.build_dir / "nextpnr.log").read_text(encoding="utf-8", errors="replace") if (p.build_dir / "nextpnr.log").exists() else ""

    def cname(net: str) -> str:
        return names.get(net, re.sub(r"_IBUF_I_O$", "", net))

    # clocks
    clocks = []
    for net, v in rep.get("fmax", {}).items():
        name = cname(net)
        got = float(v.get("achieved", 0.0))
        want = 0.0 if net in free else float(v.get("constraint", 0.0))
        c = info.get(name, {})
        if want and c.get("mhz") and abs(c["mhz"] - want) < want * 1e-3:
            want = float(c["mhz"])                     # exact value (nextpnr rounds the period to the ps)
        period = 1000.0 / want if want else None
        crit = 1000.0 / got if got else None
        clocks.append(dict(name=name, net=net, need_mhz=want or None, fmax=got, period=period, crit=crit,
                           slack=(period - crit) if period and crit else None, ok=(got >= want) if want else None,
                           how=c.get("how", ""), source=c.get("source", ""), line=c.get("line")))
    untimed = [n for n in saved.get("unconstrained", []) if n not in rep.get("fmax", {})]
    clocks.sort(key=lambda c: (c["ok"] is not False, c["ok"] is None, c["name"]))
    by_name = {c["name"]: c for c in clocks}

    # cell types / register names
    synth = _json(p.build_dir / "synth.json")
    pnr = _json(p.build_dir / "pnr.json")
    design = None
    if synth and p.top in synth.get("modules", {}):
        design = timing.Design(synth, p.top)
    pcells = (pnr or {}).get("modules", {}).get(p.top, {}).get("cells", {}) if pnr else {}

    def ctype(cell: str) -> str:
        if cell in pcells:
            return pcells[cell].get("type", "")
        if design and cell in design.cells:
            return design.cells[cell]["type"]
        return ""

    def reg(cell: str) -> dict:
        name, src = cell, []
        if design and cell in design.cells:
            c = design.cells[cell]
            q = timing._first(c.get("connections", {}), "Q")
            if q is not None:
                name = design.name_of(q)
            src = sources(p, c.get("attributes", {}).get("src", ""))
        elif cell in pcells:
            src = sources(p, pcells[cell].get("attributes", {}).get("src", ""))
        return dict(cell=cell, name=name, type=ctype(cell), src=src)

    # critical paths
    paths = []
    for cp in rep.get("critical_paths", []):
        fe, te = _EDGE.match(cp.get("from", "")), _EDGE.match(cp.get("to", ""))
        fclk = cname(fe[2]) if fe else cp.get("from", "")
        tclk = cname(te[2]) if te else cp.get("to", "")
        steps, total, logic, routing, levels, lines = [], 0.0, 0.0, 0.0, 0, []
        for st in cp.get("path", []):
            dly = float(st.get("delay", 0.0))
            total += dly
            kind = st.get("type", "")
            frm, to = st.get("from", {}), st.get("to", {})
            row = dict(type=kind, delay=dly, total=total)
            if kind == "routing":
                routing += dly
                row.update(net=st.get("net", ""), src=sources(p, st.get("sources", [])),
                           frm="%s.%s" % (ctype(frm.get("cell", "")) or "?", frm.get("port", "")),
                           to="%s.%s" % (ctype(to.get("cell", "")) or "?", to.get("port", "")))
            else:
                logic += dly
                if kind == "logic":
                    levels += 1
                cell = frm.get("cell", "")
                row.update(cell=ctype(cell) or cell, port="%s -> %s" % (frm.get("port", ""), to.get("port", "")) if kind == "logic" else frm.get("port", ""),
                           src=sources(p, (pcells.get(cell, {}).get("attributes", {}) or {}).get("src", "")))
            for s in row.get("src", []):
                if s not in lines:
                    lines.append(s)
            steps.append(row)
        if not steps:
            continue
        start = reg(cp["path"][0].get("from", {}).get("cell", ""))
        end = reg(cp["path"][-1].get("to", {}).get("cell", ""))
        clk = by_name.get(tclk)
        budget = clk["period"] if clk and clk["period"] and fclk == tclk else None
        alus = sum(1 for s in steps if s["type"] == "logic" and s.get("cell") == "ALU")
        advice = []
        if budget is not None and total > budget:
            if routing > 0.55 * total:
                advice.append("%.0f %% of the delay is routing: try another placement seed, or reduce the fan-out of "
                              "the signals on this path" % (100 * routing / total))
            if alus >= 8:
                advice.append("a carry chain of %d adder cells (counter, adder or comparator): make it narrower, or split it "
                              "over two clock cycles" % alus)
            if levels - alus >= 4:
                advice.append("%d logic levels: add a register in the middle (pipeline) so each clock cycle does part of it"
                              % levels)
            advice.append("or lower the clock frequency (Constraints page)")
        paths.append(dict(from_clock=fclk, to_clock=tclk, delay=total, budget=budget,
                          slack=(budget - total) if budget is not None else None, logic=logic, routing=routing,
                          levels=levels, start=start, end=end, steps=steps, lines=lines, advice=advice))
    paths.sort(key=lambda x: (x["slack"] if x["slack"] is not None else 1e9))

    # crossings and what is not checked
    crossings, notes, io = [], {}, 0
    if design is not None:
        crossings, an = crossing_list(p, board, design)
        io = len(an.io_delays)
        notes = dict(io=io, kept=sum(n.kind == "kept" for n in an.notes))
    failed = [c for c in clocks if c["ok"] is False]
    return dict(built=True, flow=timing.FLOW_OSS, stale=stale(p), seed=saved.get("seed"), time=saved.get("time"),
                timing_ok=not failed, clocks=clocks, untimed=untimed, paths=paths, histogram=histogram(log_text),
                crossings=crossings, not_checked=notes, sdc=p.sdc_name)
