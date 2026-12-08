"""User project: project.toml (sources, top module, pin map, options)."""
from __future__ import annotations

import glob
import json
import os
import re
import shlex
import sys
from dataclasses import dataclass, field
from pathlib import Path

if sys.version_info >= (3, 11):
    import tomllib
else:                                     # pragma: no cover
    import tomli as tomllib

PROJECT_FILE = "project.toml"
DEFAULT_SDC = "timing.sdc"                # timing constraints (Constraints page), [timing] sdc = ... to change
DEFAULT_CABLE = "auto"                    # detect the adapter plugged in (any openFPGALoader cable)
VHDL_EXT = (".vhd", ".vhdl")              # read by the Gowin flow only (Yosys reads Verilog / SystemVerilog)
# [oss]: extra command-line options of the open-source tools, one key per tool (checked by flow.tool_options)
OSS_TOOLS = ("synth_gowin", "nextpnr", "gowin_pack")


class ProjectError(Exception):
    pass


@dataclass
class Project:
    root: Path
    name: str
    top: str
    sources: list[Path]
    testbench: list[Path]
    tb_top: str
    clock_mhz: float | None               # old [clock] mhz: target of the clocks without constraint (nextpnr --freq)
    cable: str
    sdc_name: str = DEFAULT_SDC
    pins: dict = field(default_factory=dict)       # raw [pins] table
    raw: dict = field(default_factory=dict)        # whole project.toml as read (patterns unexpanded)
    excluded: dict = field(default_factory=dict)   # rel path -> exclude pattern, for files left out
    problems: list = field(default_factory=list)   # e.g. no source file: the project opens, builds refuse
    warnings: list = field(default_factory=list)   # e.g. testbench file missing: only the simulation is skipped
    vhdl: list = field(default_factory=list)       # VHDL files of the sources list: Gowin flow only
    gowin_files: list = field(default_factory=list)    # [gowin] files: added to the Gowin project as they are
    gowin_options: dict = field(default_factory=dict)  # [gowin] options: set_option name -> value
    reader: str = "auto"                  # Yosys reader of the sources: auto | slang | yosys (see sv.py)
    oss_options: dict = field(default_factory=dict)    # [oss]: tool -> extra options as written (string)

    def require_sources(self) -> None:
        """Raise ProjectError when the project cannot be checked or built yet."""
        if self.problems:
            raise ProjectError("; ".join(self.problems))

    def require_verilog(self, what: str) -> None:
        """Raise ProjectError when the open-source tools have nothing to read (a VHDL-only design)."""
        self.require_sources()
        if not self.sources:
            raise ProjectError("%s reads Verilog / SystemVerilog only, and this project has VHDL sources only: "
                               "build it with the Gowin flow (Setup page, or --flow gowin)" % what)

    @property
    def build_dir(self) -> Path:
        return self.root / "build"

    @property
    def sdc(self) -> Path:
        """The project's timing constraints file (may not exist yet)."""
        return self.root / self.sdc_name

    @property
    def bitstream(self) -> Path:
        return self.build_dir / (self.name + ".fs")

    def rel(self, p: Path) -> str:
        """Path relative to the project root, with forward slashes (tools run from the root)."""
        return rel_path(self.root, p)

    def files(self) -> list[Path]:
        """Every file the project lists (excluded ones too), wherever they are."""
        return self.sources + self.vhdl + self.testbench + self.gowin_files + \
            [(self.root / f).resolve() for f in self.excluded]

    def owns(self, path) -> bool:
        """True for a file of the project folder or a file the project lists (sources may live elsewhere)."""
        target = (self.root / path).resolve()
        root = self.root.resolve()
        return root == target or root in target.parents or target in {f.resolve() for f in self.files()}


def rel_path(root: Path, p) -> str:
    """Path of p as the tools see it from the project root: relative, with forward slashes.  Files outside
    the project folder get ../ paths (YoWASP's Yosys and nextpnr cannot read absolute /tmp paths); a file
    on another Windows drive keeps its absolute path."""
    target, root = Path(p).resolve(), Path(root).resolve()
    try:
        return target.relative_to(root).as_posix()
    except ValueError:
        pass
    try:
        return Path(os.path.relpath(target, root)).as_posix()
    except ValueError:                                    # another drive
        return target.as_posix()


def ref_path(root: Path, p) -> str:
    """How to write a chosen file in project.toml: relative inside the project and near it (up to ../../../),
    absolute when it is far away (a folder of shared IP, a library)."""
    r = rel_path(root, p)
    return r if not r.startswith("../../../../") and not Path(r).is_absolute() else Path(p).resolve().as_posix()


def _strings(value, what: str) -> list[str]:
    """A string or a list of strings of project.toml (anything else: a clear error, not a traceback)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, list) and all(isinstance(x, str) for x in value):
        return value
    raise ProjectError("%s: %s must be a list of file names, e.g. [\"rtl/*.v\"]" % (PROJECT_FILE, what))


def _table(data: dict, name: str) -> dict:
    t = data.get(name, {})
    if not isinstance(t, dict):
        raise ProjectError("%s: %s must be a section ([%s])" % (PROJECT_FILE, name, name))
    return t


def _pattern(root: Path, pat: str) -> str:
    """A file pattern of project.toml as a glob: relative to the project folder, or absolute (~ allowed)."""
    return str(Path(root) / os.path.expanduser(pat))


def _globs(root: Path, patterns, what: str, problems: list) -> list[Path]:
    if isinstance(patterns, str):
        patterns = [patterns]
    out = []
    for pat in patterns:
        hits = [h for h in sorted(glob.glob(_pattern(root, pat), recursive=True)) if Path(h).is_file()]
        if not hits:
            problems.append("%s: no file matches %r" % (what, pat))
        out += [Path(h) for h in hits if Path(h) not in out]
    return out


def pattern_files(root: Path, pattern: str) -> set:
    """Resolved files matched by one exclude pattern (folders: all their files)."""
    out = set()
    for h in glob.glob(_pattern(root, pattern), recursive=True):
        h = Path(h)
        out |= {h.resolve()} if h.is_file() else {x.resolve() for x in h.rglob("*") if x.is_file()}
    return out


def _excluded(root: Path, patterns) -> dict:
    """{resolved path: pattern} of the files matched by the exclude patterns (folders: all their files)."""
    if isinstance(patterns, str):
        patterns = [patterns]
    out = {}
    for pat in patterns:
        for h in sorted(glob.glob(_pattern(root, pat), recursive=True)):
            h = Path(h)
            for f in ([h] if h.is_file() else [x for x in h.rglob("*") if x.is_file()]):
                out.setdefault(f.resolve(), pat)
    return out


def find_root(start: Path) -> Path:
    start = Path(start).resolve()
    for d in [start] + list(start.parents):
        if (d / PROJECT_FILE).is_file():
            return d
    raise ProjectError("no %s in %s or its parents (create a project with `mkbus_gw1nz new <dir>`)" % (PROJECT_FILE, start))


def load(path: Path | str = ".") -> Project:
    root = find_root(Path(path))
    try:
        data = tomllib.loads((root / PROJECT_FILE).read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ProjectError("%s: %s" % (root / PROJECT_FILE, e))
    known = {"project", "clock", "timing", "program", "pins", "gowin", "oss"}
    extra = set(data) - known
    if extra:
        raise ProjectError("%s: unknown section(s) %s" % (PROJECT_FILE, ", ".join(sorted(extra))))
    # Problems in the file lists do not stop the loading (the cockpit must stay usable to fix them);
    # check / build / simulation refuse to run while there are some.
    p = _table(data, "project")
    for section in ("clock", "timing", "program", "pins", "gowin", "oss"):
        _table(data, section)
    problems: list[str] = []
    if not p.get("sources"):
        problems.append("no source file listed: add sources = [...] (e.g. \"rtl/*.v\")")
    warnings: list[str] = []                 # testbench problems: they only skip the simulation
    tb = _strings(p.get("testbench", []), "testbench")
    excl = _excluded(root, _strings(p.get("exclude", []), "exclude"))
    sources = _globs(root, _strings(p.get("sources", []), "sources"), "sources", problems)
    testbench = _globs(root, tb, "testbench", warnings) if tb else []
    excluded = {}
    for f in sources + testbench:
        if f.resolve() in excl:
            excluded[rel_path(root, f)] = excl[f.resolve()]
    sources = [f for f in sources if f.resolve() not in excl]
    testbench = [f for f in testbench if f.resolve() not in excl]
    vhdl = [f for f in sources if f.suffix.lower() in VHDL_EXT]
    sources = [f for f in sources if f.suffix.lower() not in VHDL_EXT] if vhdl else sources
    from . import sv
    sources = sv.package_order(sources)          # SystemVerilog packages before the files that use them
    reader = p.get("reader", "auto")
    if reader not in sv.READERS:
        raise ProjectError("%s: reader must be one of %s (Yosys reader of the sources: auto = slang when a source "
                           "is a .sv file)" % (PROJECT_FILE, ", ".join('"%s"' % r for r in sv.READERS)))
    if not sources and not vhdl and p.get("sources") and not any(x.startswith("sources:") for x in problems):
        problems.append("every source file is excluded: include at least one again")
    sdc = str(data.get("timing", {}).get("sdc", DEFAULT_SDC))
    target = (root / sdc).resolve()
    if root.resolve() not in target.parents:
        raise ProjectError("%s: [timing] sdc must be a file inside the project folder" % PROJECT_FILE)
    clock = data.get("clock", {}).get("mhz")
    if clock is not None and (isinstance(clock, bool) or not isinstance(clock, (int, float))):
        raise ProjectError("%s: [clock] mhz must be a number" % PROJECT_FILE)
    # [gowin]: files and options for the Gowin flow only (extra constraints, IP cores, set_option values)
    gw = data.get("gowin", {})
    unknown = set(gw) - {"files", "options"}
    if unknown:
        raise ProjectError("%s: unknown key(s) in [gowin]: %s (known: files, options)" % (PROJECT_FILE, ", ".join(sorted(unknown))))
    gowin_files = [f for f in _globs(root, _strings(gw.get("files", []), "[gowin] files"), "[gowin] files", problems)
                   if f.resolve() not in excl]
    options = gw.get("options", {})
    if not isinstance(options, dict) or not all(re.fullmatch(r"[a-z][a-z0-9_]*", str(k)) and isinstance(v, (str, int, float, bool))
                                                for k, v in options.items()):
        raise ProjectError("%s: [gowin] options must be a table of set_option names and values, "
                           "e.g. { place_option = 2 }" % PROJECT_FILE)
    # [oss]: extra options of the open-source tools (a string, or a list of strings: one option or value each)
    oss = data.get("oss", {})
    unknown = set(oss) - set(OSS_TOOLS)
    if unknown:
        raise ProjectError("%s: unknown key(s) in [oss]: %s (known: %s)" % (PROJECT_FILE, ", ".join(sorted(unknown)), ", ".join(OSS_TOOLS)))
    oss_options = {}
    for tool, v in oss.items():
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            v = " ".join(shlex.quote(x) for x in v)
        if not isinstance(v, str):
            raise ProjectError("%s: [oss] %s must be a string of command-line options, e.g. %s = \"--tmg-ripup\""
                               % (PROJECT_FILE, tool, tool))
        if v.strip():
            oss_options[tool] = v.strip()
    return Project(
        root=root,
        name=str(p.get("name", root.name)),
        top=str(p.get("top", "top")),
        sources=sources,
        testbench=testbench,
        tb_top=str(p.get("tb_top", "tb")),
        clock_mhz=float(clock) if clock is not None else None,
        cable=str(data.get("program", {}).get("cable", DEFAULT_CABLE)),
        sdc_name=sdc,
        pins=data.get("pins", {}),
        raw=data,
        excluded=excluded,
        problems=problems,
        warnings=warnings,
        vhdl=vhdl,
        gowin_files=gowin_files,
        gowin_options=dict(options),
        reader=reader,
        oss_options=oss_options,
    )


# ---------------------------------------------------------------------------------------------
# Writing project.toml (cockpit).  The file is rewritten in this canonical layout.

_HEADER = """# mkbus_gw1nz project file.  Board pins: `mkbus_gw1nz pins`.
# Written by the mkbus_gw1nz cockpit: comments other than these are not kept.
"""
_PINS_HELP = """# top-level port = board pin, or { pin = ..., <I/O options> }, or { tie = 0 } / { tie = 1 } (input
# without a pin, fixed at that value).  An output left out is not connected (removed by the build).
# Options: pull = up|down|none|keeper, drive = 4|8|12|16|24 (mA), slew = fast|slow,
#          open_drain = true|false, hysteresis = none|l2h|h2l|high.   All pins are LVCMOS33.
"""


def _key(k: str) -> str:
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k, ensure_ascii=False)


def _val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)      # (\ud83d-style escapes of JSON are not valid TOML)
    if isinstance(v, list):
        return "[" + ", ".join(_val(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join("%s = %s" % (_key(k), _val(x)) for k, x in v.items()) + " }"
    raise TypeError("cannot write %r to TOML" % (v,))


def dumps(data: dict, pin_comments: dict | None = None) -> str:
    """project.toml text from a dict like the one load() reads."""
    pin_comments = pin_comments or {}
    p = data.get("project", {})
    out = [_HEADER, "[project]"]
    notes = {"exclude": "      # left out of sources / testbench",
             "reader": "      # SystemVerilog reader: auto (slang for .sv sources), slang, yosys (built-in)"}
    for k in ("name", "top", "sources", "testbench", "exclude", "tb_top", "reader"):
        if k in p and p[k] not in ("", []) and not (k == "reader" and p[k] == "auto"):
            out.append("%s = %s%s" % (k, _val(p[k]), notes.get(k, "")))
    if data.get("timing", {}).get("sdc"):
        out += ["", "[timing]", "sdc = %s   # timing constraints (Constraints page)" % _val(str(data["timing"]["sdc"]))]
    if data.get("clock", {}).get("mhz") is not None:          # old setting, kept until removed (Constraints page)
        out += ["", "[clock]", "mhz = %s   # old setting: target of the clocks the SDC file does not constrain" %
                _val(float(data["clock"]["mhz"]))]
    cable = data.get("program", {}).get("cable", DEFAULT_CABLE)
    out += ["", "[program]",
            '%s   # "auto": detect the adapter, or an openFPGALoader cable name (mkbus_gw1nz cables)' % ("cable = " + _val(cable))]
    gw = data.get("gowin", {})
    if gw.get("files") or gw.get("options"):
        out += ["", "# Gowin flow only: extra files given to Gowin EDA as they are (constraints, IP cores, netlists)",
                "# and set_option values.  The open-source tools do not read them.", "[gowin]"]
        if gw.get("files"):
            out.append("files = %s" % _val(gw["files"]))
        if gw.get("options"):
            out.append("options = %s" % _val(gw["options"]))
    oss = {k: v for k, v in data.get("oss", {}).items() if v not in ("", [])}
    if oss:
        out += ["", "# Open-source flow only: extra command-line options of each tool, added to those the build gives",
                "# (Build page, Tool options).  Keys: %s." % ", ".join(OSS_TOOLS), "[oss]"]
        for k in OSS_TOOLS:
            if k in oss:
                out.append("%s = %s" % (k, _val(oss[k])))
    out += ["", _PINS_HELP.rstrip("\n"), "[pins]"]
    for port, entry in data.get("pins", {}).items():
        line = "%s = %s" % (_key(port), _val(entry))
        if port in pin_comments:
            line = "%-40s # %s" % (line, pin_comments[port])
        out.append(line)
    return "\n".join(out) + "\n"


def save(root: Path, data: dict, pin_comments: dict | None = None) -> Project:
    """Write project.toml (validated by reading it back) and return the loaded project."""
    text = dumps(data, pin_comments)
    tomllib.loads(text)                        # never write a file we cannot read
    path = Path(root) / PROJECT_FILE
    old = path.read_text(encoding="utf-8") if path.exists() else None
    path.write_text(text, encoding="utf-8")
    try:
        return load(root)                      # file-list problems are reported, not fatal
    except ProjectError:
        if old is not None:                    # keep the last valid project file
            path.write_text(old, encoding="utf-8")
        raise
