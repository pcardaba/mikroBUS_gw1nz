"""Source checks while editing: syntax of each file, elaboration of the design, optional lint.

* syntax: Yosys reads each source file alone (fast, about 0.2 s per file); with the SystemVerilog reader
  slang (sv.py) the files are read together instead (a package used by a file lives in another one),
  every module elaborated, and the messages are sorted back to their files;
* testbenches (simulation code, which Yosys does not read): Icarus Verilog compiles them with the
  sources, when it is installed;
* elaboration: Yosys reads all sources and builds the hierarchy from the top module: missing top,
  missing sub-modules (Gowin primitives such as rPLL are known), port list for the pin editor;
* lint (optional, on demand): Verilator --lint-only, much more thorough (undeclared signals, width
  mismatches, ...), when Verilator is installed.
VHDL files and the [gowin] files are for the Gowin flow: they are listed, not checked here (Gowin
checks them when it builds); with the open-source flow a VHDL source is an error.
Messages: {"file", "line", "kind": "error" | "warning", "text"}.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from . import constraints, sv, timing, vhdl
from .flow import FlowError, run, sim_library
from .project import Project
from .toolchain import Toolchain

_LOC = re.compile(r"^(?P<file>[^:\s][^:]*):(?P<line>\d+):\s*(?P<kind>ERROR|Warning|warning|error):\s*(?P<text>.*)$")
_BARE = re.compile(r"^(?P<kind>ERROR|Warning):\s*(?P<text>.*)$")
_AT = re.compile(r"\bat (?P<file>[^\s:]+):(?P<line>\d+)")
_VERILATOR = re.compile(r"^%(?P<kind>Error|Warning)(?:-(?P<code>[A-Z0-9_]+))?:\s*(?P<file>[^:]+):(?P<line>\d+):(?:\d+:)?\s*(?P<text>.*)$")
_IVERILOG = re.compile(r"^(?P<file>[^:\s][^:]*):(?P<line>\d+):\s*(?:(?P<kind>error|warning|sorry):\s*)?(?P<text>.*)$")
_primitives: dict = {}


def parse_yosys(lines: list[str]) -> list[dict]:
    out = []
    for l in lines:
        l = l.strip()
        m = _LOC.match(l)
        if m:
            out.append(dict(file=m["file"], line=int(m["line"]), kind="error" if m["kind"].lower() == "error" else "warning",
                            text=m["text"].strip()))
            continue
        m = _BARE.match(l)
        if m:
            at = _AT.search(m["text"])
            out.append(dict(file=at["file"] if at else None, line=int(at["line"]) if at else None,
                            kind="error" if m["kind"] == "ERROR" else "warning", text=m["text"].strip()))
    for m in out:                                   # `\name' (Yosys escaped identifier) -> `name`
        if m["file"]:                               # (native Windows tools may write rtl\a.sv)
            m["file"] = m["file"].replace("\\", "/")
        m["text"] = re.sub(r"`\\?([^'`]*)'", r"`\1`", m["text"])
    # Yosys repeats the first error at the end of the log: keep each message once
    seen, uniq = set(), []
    for m in out:
        key = (m["file"], m["line"], m["kind"], m["text"])
        if key not in seen:
            seen.add(key)
            uniq.append(m)
    return uniq


def primitives(tc: Toolchain) -> set:
    """Names of the Gowin primitives known to Yosys (LUT4, DFF, rPLL, OSER4, ...)."""
    share = tc.yosys_share()
    key = str(share)
    if key not in _primitives:
        names = set()
        for f in ("cells_sim.v", "cells_xtra_gw1n.v"):
            path = share / "gowin" / f if share else None
            if path and path.exists():
                names |= set(re.findall(r"^\s*module\s+(\w+)", path.read_text(errors="replace"), re.M))
        _primitives[key] = names
    return _primitives[key]


def _yosys(p: Project, tc: Toolchain, script: str, logname: str) -> tuple[int, list[str]]:
    lines: list[str] = []
    p.build_dir.mkdir(parents=True, exist_ok=True)
    rc = run(tc.yosys() + ["-q", "-p", script], p.root, p.build_dir / logname, tc.env(), lines.append)
    return rc, [l for l in lines if not l.startswith("  (first run")]


def check_file(p: Project, tc: Toolchain, f: Path) -> list[dict]:
    rc, lines = _yosys(p, tc, 'read_verilog -sv "%s"' % p.rel(f), "check_file.log")
    msgs = parse_yosys(lines)
    if rc and not any(m["kind"] == "error" for m in msgs):
        msgs.append(dict(file=p.rel(f), line=None, kind="error", text="Yosys could not read this file (see build/check_file.log)"))
    for m in msgs:
        m["file"] = m["file"] or p.rel(f)
    return msgs


def slang_hints(msgs: list[dict], also_known: set) -> list[dict]:
    """slang reader: explain "unknown module" errors about modules defined outside the Verilog sources."""
    for m in msgs:
        u = re.match(r"unknown module '(\w+)'", m["text"])
        if u and u[1].lower() in also_known:
            m["text"] += (" (a VHDL entity or a Gowin IP core: the Gowin build reads it, the SystemVerilog reader slang "
                          "cannot; to check the rest of the design here, set reader = \"yosys\" in [project])")
    return msgs


def _drop_generic(msgs: list[dict]) -> list[dict]:
    """slang ends with "Design elaboration failed; see full log": not worth showing next to the real errors."""
    generic = [m for m in msgs if m["file"] is None and m["kind"] == "error" and m["text"].startswith("Design elaboration failed")]
    if generic and len(generic) < sum(m["kind"] == "error" for m in msgs):
        return [m for m in msgs if m not in generic]
    return msgs


def check_together(p: Project, tc: Toolchain) -> dict:
    """slang reader: {rel path: messages} of all the sources read together; messages about no source file
    (e.g. "Design elaboration failed") go to the first one, unless another error tells more."""
    rc, lines = _yosys(p, tc, sv.read_script(p, tc), "check_file.log")
    msgs = _drop_generic(parse_yosys(lines))
    own = [p.rel(f) for f in p.sources]
    out: dict = {rel: [] for rel in own}

    def key(name):                                  # the same file, however the tool writes its name
        return os.path.normcase(os.path.abspath(os.path.join(str(p.root), name)))

    index = {key(rel): rel for rel in own}
    stray = []
    for m in msgs:
        if m["file"] and key(m["file"]) in index:
            m["file"] = index[key(m["file"])]
            out[m["file"]].append(m)
        else:
            stray.append(m)
    if rc and not any(m["kind"] == "error" for m in msgs):
        stray.append(dict(file=None, line=None, kind="error", text="Yosys (read_slang) could not read the sources "
                          "(see build/check_file.log)"))
    if own:
        for m in stray:
            m["file"] = m["file"] or own[0]
            out[own[0]].append(m)
    return out


def elaborate(p: Project, tc: Toolchain, also_known: set = frozenset()) -> tuple[list[dict], dict | None]:
    """(messages, port bits or None) for the whole design from the top module.
    also_known: lower-case names of modules defined outside the Verilog sources (VHDL entities)."""
    out = p.build_dir / "elab.json"
    if out.exists():
        out.unlink()
    # flatten: the timing constraints (Constraints page) look for nets and cells by hierarchical name
    rc, lines = _yosys(p, tc, "%s; hierarchy -top %s; proc; %s; write_json %s" % (sv.read_script(p, tc, top=p.top), p.top,
                                                                               sv.flat(p), p.rel(out)), "elab.log")
    msgs = slang_hints(_drop_generic(parse_yosys(lines)), also_known)
    if rc or not out.exists():
        if not any(m["kind"] == "error" for m in msgs):
            msgs.append(dict(file=None, line=None, kind="error", text="elaboration failed (see build/elab.log)"))
        return msgs, None
    net = json.loads(out.read_text())
    mods = net.get("modules", {})
    known = primitives(tc)
    for name, mod in mods.items():
        for cell in mod.get("cells", {}).values():
            t = cell["type"]
            if not t.startswith("$") and t not in mods and t not in known and t.lower() not in also_known:
                src = cell.get("attributes", {}).get("src", "")
                m = re.match(r"([^:|]+):(\d+)", src)
                msgs.append(dict(file=m[1] if m else None, line=int(m[2]) if m else None, kind="error",
                                 text="module `%s` is used in `%s` but is not defined in the sources" % (t, name)))
    bits = constraints.port_bits(net, p.top) if p.top in mods else None
    return msgs, bits


def check_testbench(p: Project, tc: Toolchain) -> list[dict] | None:
    """Icarus Verilog compile of the testbench with the sources (None: Icarus Verilog not installed)."""
    exe = tc.find("iverilog")
    if not exe or not p.testbench:
        return None
    try:
        lib = sim_library(tc, p.build_dir)         # the same primitive models as the simulation
    except FlowError as e:
        return [dict(file=p.rel(p.testbench[0]), line=None, kind="error", text=str(e))]
    from .flow import sim_extra
    files = [p.rel(f) for f in sv.package_order(p.testbench + p.sources)] + sim_extra(p, lib) + lib["files"]
    r = subprocess.run([exe, "-g2012", "-t", "null", "-s", p.tb_top] + [x for r_ in lib["roots"] for x in ("-s", r_)] + files,
                       cwd=p.root, env=tc.env(), capture_output=True, text=True, timeout=120)
    msgs = []
    for l in (r.stdout + r.stderr).splitlines():
        m = _IVERILOG.match(l.strip())
        if m and not re.search(r"(cells_(sim|xtra_gw1n)|prim_sim|gowin_gsr)\.v$|\.vo$", m["file"]):
            kind = "warning" if m["kind"] == "warning" else "error"
            msgs.append(dict(file=m["file"], line=int(m["line"]), kind=kind, text=m["text"].strip()))
    if r.returncode and not any(m["kind"] == "error" for m in msgs):
        msgs.append(dict(file=p.rel(p.testbench[0]), line=None, kind="error",
                         text="Icarus Verilog could not compile the testbench (top module %s)" % p.tb_top))
    return msgs


def lint(p: Project, tc: Toolchain, log=print) -> list[dict]:
    """Verilator lint of the sources; returns the messages about the project files."""
    exe = tc.find("verilator")
    if not exe:
        raise FileNotFoundError("Verilator is not installed (mkbus_gw1nz setup --full, or apt install verilator)")
    # PROCASSINIT: "reg x = 0;" initial values are valid on FPGAs (loaded by the bitstream)
    cmd = [exe, "--lint-only", "-DSYNTHESIS", "-Wall", "-Wno-DECLFILENAME", "-Wno-PINCONNECTEMPTY", "-Wno-PROCASSINIT", "-Wno-fatal",
           "--top-module", p.top] + [p.rel(s) for s in p.sources]
    share = tc.yosys_share()
    if share and (share / "gowin" / "cells_sim.v").exists():
        cmd += ["-v", str(share / "gowin" / "cells_sim.v")]       # Gowin primitives as a library
    r = subprocess.run(cmd, cwd=p.root, env=tc.env(), capture_output=True, text=True, timeout=300)
    own = {p.rel(s) for s in p.sources}
    msgs = []
    for l in (r.stdout + r.stderr).splitlines():
        m = _VERILATOR.match(l.strip())
        if m and m["file"] in own:
            text = ("%s: " % m["code"] if m["code"] else "") + m["text"].strip()
            msgs.append(dict(file=m["file"], line=int(m["line"]), kind="error" if m["kind"] == "Error" else "warning", text=text))
    for m in msgs:
        log("%s:%s: %s: %s" % (m["file"], m["line"], m["kind"], m["text"]))
    log("lint (Verilator): %d error(s), %d warning(s)" % (sum(m["kind"] == "error" for m in msgs),
                                                         sum(m["kind"] == "warning" for m in msgs)))
    return msgs


def tool_key(flow: str, sim_models: str) -> str:
    return "%s/%s" % (flow, sim_models)


class Checker:
    """Incremental checks: files are re-read only when their modification time or size changes."""

    def __init__(self):
        self.cache: dict = {}         # rel path -> (stamp, messages)
        self.signature = None

    def files(self, p: Project) -> list[tuple[Path, str]]:
        out = [(f, "source") for f in p.sources]
        out += [(f, "vhdl") for f in p.vhdl]
        out += [(f, "gowin") for f in p.gowin_files if f not in p.sources + p.vhdl]
        out += [(f, "testbench") for f in p.testbench if f not in p.sources]
        return out

    def signature_of(self, p: Project, tools: str = timing.FLOW_OSS) -> tuple:
        """tools: what the messages depend on besides the files (tool_key: build flow, simulation models)."""
        sig = [p.top, tools, sv.reader(p), tuple(sorted(p.excluded.items())), tuple(p.problems), tuple(p.warnings)]
        for f, role in self.files(p):
            try:
                st = f.stat()
                sig.append((p.rel(f), role, st.st_mtime_ns, st.st_size))
            except OSError:
                sig.append((p.rel(f), role, None, None))
        return tuple(sig)

    def run(self, p: Project, tc: Toolchain) -> dict:
        self.signature = self.signature_of(p, tool_key(tc.flow, tc.sim_models))
        gowin = tc.flow == timing.FLOW_GOWIN
        together = None
        if sv.reader(p) == "slang" and p.sources:          # one read of all the sources, again when any of them changes
            stamps = []
            for f in p.sources:
                try:
                    st = f.stat()
                    stamps.append((p.rel(f), st.st_mtime_ns, st.st_size))
                except OSError:
                    stamps.append((p.rel(f), None, None))
            key = ("slang", tuple(stamps))
            if self.cache.get("*together*", (None,))[0] != key:
                from . import ipcores
                known = vhdl.all_entities(p.vhdl) | ipcores.modules(p)
                self.cache["*together*"] = (key, {f: slang_hints(m, known) for f, m in check_together(p, tc).items()})
            together = self.cache["*together*"][1]
        files = []
        for f, role in self.files(p):
            rel = p.rel(f)
            if role == "testbench":
                files.append(dict(file=rel, role=role, ok=True, messages=[], note=""))
                continue
            if role == "vhdl" and not gowin:
                files.append(dict(file=rel, role=role, ok=False, messages=[dict(
                    file=rel, line=None, kind="error", text="VHDL: the open-source tools read Verilog / SystemVerilog only. "
                    "Choose the Gowin flow (Setup page) to build this project, or exclude the file")]))
                continue
            if role in ("vhdl", "gowin"):
                files.append(dict(file=rel, role=role, ok=True, messages=[], note=(
                    "checked by Gowin when it builds" if gowin else "for the Gowin flow only: not used by the open-source flow")))
                continue
            try:
                st = f.stat()
                stamp = (st.st_mtime_ns, st.st_size)
            except OSError:
                files.append(dict(file=rel, role=role, ok=False, messages=[dict(file=rel, line=None, kind="error",
                                                                                 text="file not found")]))
                continue
            if together is not None:
                msgs = together.get(rel, [])
            else:
                if self.cache.get(rel, (None,))[0] != stamp:
                    self.cache[rel] = (stamp, check_file(p, tc, f))
                msgs = self.cache[rel][1]
            files.append(dict(file=rel, role=role, ok=not any(m["kind"] == "error" for m in msgs), messages=msgs))
        tb = [f for f in files if f["role"] == "testbench"]
        if tb:
            tmsgs = check_testbench(p, tc)
            if tmsgs is None:
                for f in tb:
                    f["note"] = "not checked: needs Icarus Verilog (mkbus_gw1nz setup --full)"
            else:
                srcmsgs = {(m["file"], m["line"]) for f in files if f["role"] == "source" for m in f["messages"]}
                for f in tb:
                    f["messages"] = [m for m in tmsgs if m["file"] == f["file"]]
                    f["ok"] = not any(m["kind"] == "error" for m in f["messages"])
                # errors elsewhere (e.g. a module the testbench needs) go to the first testbench file
                other = [m for m in tmsgs if m["file"] not in {f["file"] for f in files} and (m["file"], m["line"]) not in srcmsgs]
                if other:
                    tb[0]["messages"] += other
                    tb[0]["ok"] = tb[0]["ok"] and not any(m["kind"] == "error" for m in other)
        problems = [dict(file="project.toml", line=None, kind="error", text=t) for t in p.problems]
        notes = [dict(file="project.toml", line=None, kind="warning", text=t + ": the simulation is skipped") for t in p.warnings]
        vtop = vhdl.find_entity(p.vhdl, p.top) if p.vhdl else None
        if not problems and (vtop is not None or not p.sources) and (gowin or not p.vhdl):
            # the top level is VHDL: Yosys cannot build the hierarchy; the ports come from the entity
            (p.build_dir / "elab.json").unlink(missing_ok=True)
            bits = vhdl.ports(vtop.read_text(encoding="utf-8", errors="replace"), p.top) if vtop is not None else None
            note = "VHDL top level: the design is checked by Gowin when it builds" if vtop is not None else \
                "no entity %s found in the VHDL sources" % p.top
            elab = dict(ok=vtop is not None, skipped=False, note=note, messages=[] if vtop is not None else [
                dict(file=None, line=None, kind="error", text="top level `%s` not found in the sources" % p.top)])
        elif not problems and all(f["ok"] for f in files if f["role"] in ("source", "vhdl")):
            from . import ipcores                              # (modules of the [gowin] files: encrypted IP cores)
            emsgs, bits = elaborate(p, tc, vhdl.all_entities(p.vhdl) | ipcores.modules(p))
            seen = {(m["file"], m["line"], m["text"]) for f in files for m in f["messages"]}
            emsgs = [m for m in emsgs if (m["file"], m["line"], m["text"]) not in seen]
            elab = dict(ok=not any(m["kind"] == "error" for m in emsgs), messages=emsgs, skipped=False)
        else:
            bits, elab = None, dict(ok=False, messages=[], skipped=True)
        msgs = [m for f in files for m in f["messages"]] + elab["messages"] + problems + notes
        return dict(files=files, elab=elab, bits=bits, problems=problems, notes=notes,
                    excluded=[dict(file=f, pattern=pat) for f, pat in sorted(p.excluded.items())],
                    errors=sum(m["kind"] == "error" for m in msgs), warnings=sum(m["kind"] == "warning" for m in msgs))
