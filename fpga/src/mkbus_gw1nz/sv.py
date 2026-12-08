"""SystemVerilog support: which Yosys reader parses the sources, package order, Gowin primitive stubs.

Yosys has two readers of Verilog:

* "yosys": its built-in `read_verilog -sv`, Verilog 2005 plus a subset of SystemVerilog.  It does not
  understand `import pkg::*;` inside a module or in its header, nor package types used through an
  import, and it needs every package read before the files that use it.
* "slang": `read_slang` (yosys-slang, built into the Yosys of YoWASP and of the OSS CAD Suite), a complete
  SystemVerilog 2017 front end: packages, imports, interfaces, structs, enums, in any file order.

The project chooses with `reader = "auto" | "slang" | "yosys"` in [project] of project.toml.  "auto"
(the default) uses slang when a source file is a .sv file and the built-in reader otherwise, so the
Verilog projects keep the reader they were made with.

Slang elaborates the whole hierarchy while reading, so it must know the Gowin primitives a design
instantiates (rPLL, OSCZ, ...) with their ports and parameters, and must leave them as cells: it reads a
stub library generated from Yosys' Gowin cell library (headers only, marked (* blackbox *)).

The other tools that read the sources in the order given (Icarus Verilog, Verilator, Gowin) need each
package before its users: package_order() puts the files that declare packages first.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

READERS = ("auto", "slang", "yosys")
SV_EXT = (".sv", ".svh")
STUBS = "gowin_prims_bb.v"            # in build/: the Gowin primitives for slang
# outputs of a primitive left unconnected (CLKOUTP of an rPLL, ...) are normal
SLANG_OPTS = "-j 1 -Wno-unconnected-output-port"     # -j 1: no threads in WebAssembly (YoWASP)

_stubs_cache: dict = {}


def _uncomment(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", "", text)


# -- reader choice --------------------------------------------------------------------------------

def reader(p) -> str:
    """"slang" or "yosys": the reader used for this project's sources."""
    choice = getattr(p, "reader", "auto")
    if choice != "auto":
        return choice
    return "slang" if any(f.suffix.lower() == ".sv" for f in p.sources) else "yosys"


def read_script(p, tc, files=None, top: str | None = None) -> str:
    """The Yosys commands that read the sources (files: default the project sources).
    top: the top module for slang (else slang elaborates every module nobody instantiates)."""
    files = package_order(p.sources if files is None else files)
    if reader(p) == "yosys":
        return "read_verilog -sv %s" % " ".join('"%s"' % p.rel(f) for f in files)
    # read_slang keeps the quotes Yosys leaves around arguments: the file names go in a slang command
    # file (-f), where quotes work (paths with spaces), named after its contents (jobs may run at once)
    stubs = primitive_stubs(tc, p.build_dir)
    lines = (['-v "%s"' % p.rel(stubs)] if stubs else []) + ['"%s"' % p.rel(f) for f in files]
    text = "\n".join(lines) + "\n"
    cmdfile = p.build_dir / "slang" / ("sources_%s.f" % hashlib.sha1(text.encode()).hexdigest()[:10])
    if not cmdfile.exists():
        cmdfile.parent.mkdir(parents=True, exist_ok=True)
        cmdfile.write_text(text, encoding="utf-8")
    return "read_slang %s -f %s%s" % (SLANG_OPTS, p.rel(cmdfile), " --top %s" % top if top else "")


def flat(p) -> str:
    """The commands that flatten the design for name lookups (timing constraints): slang puts $buf cells
    on the ports of the sub-modules, which opt_clean removes (else a sub-module's clk is another net)."""
    return "flatten; opt_clean" if reader(p) == "slang" else "flatten"


# -- package order ----------------------------------------------------------------------------------

_PKG = re.compile(r"^\s*package\s+(?:automatic\s+|static\s+)?(\w+)\s*;", re.M)
_USE = re.compile(r"\b(\w+)\s*::")


def _scan(f: Path) -> tuple[set, set]:
    try:
        text = _uncomment(f.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return set(), set()
    return set(_PKG.findall(text)), set(_USE.findall(text))


def package_order(files: list) -> list:
    """The files with those that declare packages first, each after the packages it uses; the others keep
    their order.  (Tools that read files in order need a package before its users.)"""
    info = {f: _scan(Path(f)) for f in files}
    pkg_files = [f for f in files if info[f][0]]
    if not pkg_files:
        return list(files)
    where = {}
    for f in pkg_files:
        for name in info[f][0]:
            where.setdefault(name, f)
    out, state = [], {}

    def visit(f):
        if state.get(f):
            return                      # done, or a cycle (left as it is: the tools will report it)
        state[f] = 1
        for used in sorted(info[f][1]):
            dep = where.get(used)
            if dep is not None and dep != f:
                visit(dep)
        out.append(f)

    for f in pkg_files:
        visit(f)
    return out + [f for f in files if f not in out]


# -- Gowin primitives for slang ---------------------------------------------------------------------

def stub_text(library: list) -> str:
    """Blackbox stubs (header, parameters, ports) of every module of the Verilog cell libraries
    (the first definition of a name wins)."""
    seen, out = set(), ["// Gowin primitives as black boxes for read_slang: generated by mkbus_gw1nz from Yosys' cell library\n"]
    for path in library:
        text = _uncomment(Path(path).read_text(errors="replace"))
        text = re.sub(r"\(\*.*?\*\)", " ", text, flags=re.S)           # attributes
        for a, b in (("specify", "endspecify"), ("function", "endfunction"), ("task", "endtask"), ("generate", "endgenerate")):
            text = re.sub(r"\b%s\b.*?\b%s\b" % (a, b), " ", text, flags=re.S)
        for m in re.finditer(r"\bmodule\s+(\w+)(.*?)\bendmodule\b", text, re.S):
            name, rest = m[1], m[2]
            if name in seen:
                continue
            seen.add(name)
            depth, end = 0, len(rest)
            for i, ch in enumerate(rest):                                # the header ends at the first ; outside ()
                if ch == "(":
                    depth += 1
                elif ch == ")":
                    depth -= 1
                elif ch == ";" and depth == 0:
                    end = i
                    break
            header = re.sub(r"\b(input|output|inout)\s+(reg|wire|logic)\b", r"\1", rest[:end])
            header = re.sub(r"(\b(?:input|output|inout)\b[^,()]*?)\s*=\s*[^,()]*", r"\1", header)   # port initial values
            keep = []
            for st in rest[end + 1:].split(";"):
                st = " ".join(st.split())
                if re.match(r"(input|output|inout)\b", st):
                    st = re.sub(r"^(input|output|inout)\s+(reg|wire|logic)\b", r"\1", st)
                    st = re.sub(r"\s*=\s*[^,]*", "", st)
                    keep.append(st)
                elif re.match(r"(parameter|localparam)\b", st):
                    keep.append(st)
            out.append("(* blackbox *)\nmodule %s%s;\n%s\nendmodule\n" % (name, " ".join(header.split()),
                                                                       "".join("  %s;\n" % k for k in keep)))
    return "".join(out)


def primitive_stubs(tc, build_dir: Path) -> Path | None:
    """build/gowin_prims_bb.v (written when missing or different); None without Yosys' Gowin library.
    In the build folder because YoWASP's Yosys reads only files under its working folder (or ../)."""
    share = tc.yosys_share()
    library = [share / "gowin" / f for f in ("cells_sim.v", "cells_xtra_gw1n.v")] if share else []
    library = [f for f in library if f.exists()]
    if not library:
        return None
    key = tuple((str(f), f.stat().st_mtime_ns) for f in library)
    if key not in _stubs_cache:
        _stubs_cache[key] = stub_text(library)
    text = _stubs_cache[key]
    out = Path(build_dir) / STUBS
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        if out.read_text() == text:
            return out
    except OSError:
        pass
    out.write_text(text)
    return out
