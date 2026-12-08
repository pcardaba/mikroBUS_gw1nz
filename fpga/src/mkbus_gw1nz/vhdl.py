"""Just enough VHDL reading for the cockpit: entity names and the ports of a top-level entity.

VHDL is built by the Gowin flow only (Yosys reads Verilog).  The pin editor still needs the ports of
the top level, so the entity declaration is read here: scalar ports and vectors whose bounds are
numbers ("7 downto 0", "0 to 3").  Bounds that depend on generics or constants cannot be worked out
without elaborating the design: the port list is then unknown (None) and the pin names are typed by
hand.
"""
from __future__ import annotations

import re
from pathlib import Path

_COMMENT = re.compile(r"--[^\n]*")
_ENTITY = re.compile(r"\bentity\s+(\w+)\s+is\b(.*?)\bend\b(?:\s+entity)?(?:\s+\w+)?\s*;", re.S | re.I)
_DIR = {"in": "input", "out": "output", "inout": "inout", "buffer": "output", "linkage": "inout"}


def _clean(text: str) -> str:
    return _COMMENT.sub("", text)


def entities(text: str) -> list[str]:
    """Names of the entities declared in a VHDL file."""
    return [m[1] for m in _ENTITY.finditer(_clean(text))]


def _port_clause(body: str) -> str | None:
    """Text between the parentheses of `port ( ... );` in an entity body."""
    m = re.search(r"\bport\s*\(", body, re.I)
    if not m:
        return None
    depth, i = 1, m.end()
    while i < len(body) and depth:
        depth += {"(": 1, ")": -1}.get(body[i], 0)
        i += 1
    return body[m.end():i - 1] if depth == 0 else None


def port_ranges(text: str, entity: str) -> list[tuple] | None:
    """[(port, direction, (left, right) or None for a scalar)] of an entity in declaration order, like
    constraints.port_ranges(); None when it cannot be read (entity not in this text, or vector bounds that
    are not plain numbers)."""
    for m in _ENTITY.finditer(_clean(text)):
        if m[1].lower() != entity.lower():
            continue
        clause = _port_clause(m[2])
        if clause is None:
            return []                                     # an entity without ports
        out = []
        for decl in clause.split(";"):
            if not decl.strip():
                continue
            d = re.match(r"\s*(?:signal\s+)?([\w\s,]+?)\s*:\s*(in|out|inout|buffer|linkage)?\s*([\w.]+)\s*(\(([^()]*)\))?\s*(?::=.*)?$",
                         decl, re.S | re.I)
            if not d:
                return None
            direction = _DIR[(d[2] or "in").lower()]
            names = [n.strip() for n in d[1].split(",") if n.strip()]
            rng = None
            if d[4] is not None:
                r = re.fullmatch(r"\s*(\d+)\s+(downto|to)\s+(\d+)\s*", d[5], re.I)
                if not r:
                    return None                           # generic-dependent range
                rng = (int(r[1]), int(r[3]))
            out += [(n, direction, rng) for n in names]
        return out
    return None


def ports(text: str, entity: str) -> dict | None:
    """{port bit: direction} of an entity, like constraints.port_bits(); None when it cannot be read
    (entity not in this text, or vector bounds that are not plain numbers)."""
    decls = port_ranges(text, entity)
    if decls is None:
        return None
    out = {}
    for name, direction, rng in decls:
        if rng is None:
            out[name] = direction
        else:
            for i in range(min(rng), max(rng) + 1):
                out["%s[%d]" % (name, i)] = direction
    return out


def find_entity(files: list[Path], entity: str) -> Path | None:
    """The VHDL file declaring an entity (names are case-insensitive in VHDL)."""
    for f in files:
        try:
            if entity.lower() in (e.lower() for e in entities(f.read_text(encoding="utf-8", errors="replace"))):
                return f
        except OSError:
            continue
    return None


def all_entities(files: list[Path]) -> set:
    out = set()
    for f in files:
        try:
            out |= {e.lower() for e in entities(f.read_text(encoding="utf-8", errors="replace"))}
        except OSError:
            pass
    return out
