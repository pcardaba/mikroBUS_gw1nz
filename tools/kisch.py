"""Small KiCad 9 schematic writer (library symbols, wires, net labels, power symbols).

Used by gen_sch.py.  A pin is either drawn automatically (short wire stub ending in a net label or
power symbol) or left to the caller, who wires it by hand (part(..., manual={pins})).  Wires are
split and junction dots are added automatically where a wire end or a pin lands on another wire.
tools/check_net.py compares the result with the per-part net tables in design.py.
"""
import math
import os
import uuid as _uuid

from sexpr import Sym, dump, parse, find, findall
import gen_lib

S = Sym
ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PROJECT = "mikroBUS_gw1nz"
KICAD_SYM = "/usr/share/kicad/symbols"
_ns = _uuid.UUID("3b8e2f41-9c7d-4e15-a6f2-5d0c7e1b2a02")   # rev1 namespace


def U(*key):
    """Deterministic UUID so that regenerating keeps stable identifiers."""
    return str(_uuid.uuid5(_ns, "/".join(str(k) for k in key)))


SHEET_UUID = U("sheet", "root")
FONT = [S("font"), [S("size"), 1.27, 1.27]]

# ---------------------------------------------------------------------------
# Library symbols
_libcache = {}


def _load_lib(lib):
    if lib not in _libcache:
        if lib == "mikroBUS_gw1nz":
            t = gen_lib.library()
        else:
            t = parse(open(os.path.join(KICAD_SYM, lib + ".kicad_sym")).read())
        _libcache[lib] = {s[1]: s for s in findall(t, "symbol")}
    return _libcache[lib]


def _rename_units(sym, old, new):
    out = []
    for x in sym:
        if isinstance(x, list) and x and x[0] == "symbol" and isinstance(x[1], str) and x[1].startswith(old + "_"):
            x = [x[0], new + x[1][len(old):]] + x[2:]
        out.append(x)
    return out


def lib_symbol(lib_id):
    """Return a flattened copy of a library symbol named lib_id for lib_symbols."""
    lib, name = lib_id.split(":")
    syms = _load_lib(lib)
    s = syms[name]
    ext = find(s, "extends")
    if ext:
        parent = syms[ext[1]]
        child_props = {p[1]: p for p in findall(s, "property")}
        body = []
        for x in parent[2:]:
            if isinstance(x, list) and x and x[0] == "property" and x[1] in child_props:
                body.append(child_props.pop(x[1]))
            else:
                body.append(x)
        # insert remaining child properties after the last property
        idx = max(i for i, x in enumerate(body) if isinstance(x, list) and x and x[0] == "property") + 1
        body[idx:idx] = list(child_props.values())
        s = [S("symbol"), name] + body
        s = _rename_units(s, ext[1], name)
    s = [S("symbol"), lib_id] + list(s[2:])
    return s


def pins_of(lib_id):
    """pin number -> (x, y, angle) in library coordinates (y up)."""
    s = lib_symbol(lib_id)
    res = {}
    for sub in findall(s, "symbol"):
        for p in findall(sub, "pin"):
            at = find(p, "at")
            res[str(find(p, "number")[1])] = (float(at[1]), float(at[2]), float(at[3]))
    return res


# ---------------------------------------------------------------------------
class Schematic:
    def __init__(self):
        self.items = []
        self.lib_ids = []
        self.pwr_n = 0
        self.refs = set()
        self.nets = {}   # net -> list of (ref, pin)
        self.wires = []  # ((x1, y1), (x2, y2))
        self.pin_pts = {}  # (x, y) -> number of connected symbol pins there

    # -- primitives ---------------------------------------------------------
    def wire(self, x1, y1, x2, y2):
        a, b = (r(x1), r(y1)), (r(x2), r(y2))
        assert a != b and (a[0] == b[0] or a[1] == b[1]), ("wire must be horizontal or vertical", a, b)
        self.wires.append((a, b))

    def _pin(self, x, y):
        k = (r(x), r(y))
        self.pin_pts[k] = self.pin_pts.get(k, 0) + 1

    def label(self, name, x, y, ang):
        just = "left bottom" if ang in (0, 90) else "right bottom"
        a = {0: 0, 90: 0, 180: 180, 270: 0}[ang]
        if ang in (90, 270):
            just = "left bottom"
        self.items.append([S("label"), name, [S("at"), r(x), r(y), a],
                           [S("fields_autoplaced"), S("yes")],
                           [S("effects"), FONT, [S("justify")] + [S(j) for j in just.split()]],
                           [S("uuid"), U("lbl", name, x, y)]])

    def no_connect(self, x, y):
        self.items.append([S("no_connect"), [S("at"), r(x), r(y)], [S("uuid"), U("nc", x, y)]])

    def text(self, s, x, y, size=1.27, bold=False):
        f = [S("font"), [S("size"), size, size]]
        if bold:
            f.append([S("bold"), S("yes")])
        self.items.append([S("text"), s, [S("exclude_from_sim"), S("no")], [S("at"), r(x), r(y), 0],
                           [S("effects"), f, [S("justify"), S("left"), S("top")]],
                           [S("uuid"), U("txt", s[:40], x, y)]])

    def box(self, x1, y1, x2, y2, title):
        self.items.append([S("rectangle"), [S("start"), r(x1), r(y1)], [S("end"), r(x2), r(y2)],
                           [S("stroke"), [S("width"), 0.254], [S("type"), S("dash")], [S("color"), 0, 0, 132, 1]],
                           [S("fill"), [S("type"), S("none")]], [S("uuid"), U("box", x1, y1)]])
        self.text(title, x1 + 1.27, y1 + 1.27, size=2.0, bold=True)

    # -- symbols ------------------------------------------------------------
    def _use(self, lib_id):
        if lib_id not in self.lib_ids:
            self.lib_ids.append(lib_id)

    def _symbol(self, lib_id, ref, value, x, y, rot, props, pins, in_bom=True, ref_at=None, val_at=None,
                hide_ref=False, hide_val=False, power=False):
        self._use(lib_id)
        ra = ref_at or (x, y - 5.08, "left")
        va = val_at or (x, y + 5.08, "left")

        fang = 90 if rot in (90, 270) else 0

        def p(name, val, at, hide=False, just=None):
            eff = [S("effects"), FONT]
            if just in ("left", "right") and rot in (90, 180):   # KiCad mirrors justification here
                just = {"left": "right", "right": "left"}[just]
            if just and just != "center":
                eff.append([S("justify"), S(just)])
            if hide:
                eff.append([S("hide"), S("yes")])
            return [S("property"), name, val, [S("at"), r(at[0]), r(at[1]), fang], eff]

        e = [S("symbol"), [S("lib_id"), lib_id], [S("at"), r(x), r(y), rot], [S("unit"), 1],
             [S("exclude_from_sim"), S("no")], [S("in_bom"), S("yes" if in_bom else "no")],
             [S("on_board"), S("yes")], [S("dnp"), S("no")]]
        if not power:
            e.append([S("fields_autoplaced"), S("no")])
        e.append([S("uuid"), U("sym", ref)])
        e.append(p("Reference", ref, ra[:2], hide=hide_ref, just=ra[2]))
        e.append(p("Value", value, va[:2], hide=hide_val, just=va[2]))
        for k, v in props:
            e.append(p(k, v, (x, y), hide=True))
        for num in pins:
            e.append([S("pin"), num, [S("uuid"), U("pin", ref, num)]])
        e.append([S("instances"), [S("project"), PROJECT,
                                   [S("path"), "/" + SHEET_UUID, [S("reference"), ref], [S("unit"), 1]]]])
        self.items.append(e)

    def power(self, net, x, y, direction):
        """Place a power symbol whose pin is at (x, y), pointing toward `direction` (screen deg)."""
        lib_id = {"+3V3": "power:+3V3", "+1V2": "power:+1V2", "GND": "power:GND"}[net]
        if net == "GND":
            rot = (direction - 270) % 360
        else:
            rot = (direction - 90) % 360
        self.pwr_n += 1
        ref = "#PWR%03d" % self.pwr_n
        # value text position: beyond the symbol along direction
        dx, dy = _vec(direction)
        off = 5.6 if direction in (0, 180) else 5.0
        vx, vy = x + dx * off, y + dy * off
        self._symbol(lib_id, ref, net, x, y, rot,
                     [("Footprint", ""), ("Datasheet", ""), ("Description", "Power symbol")],
                     ["1"], ref_at=(x, y, "center"), val_at=(vx, vy, "center"), hide_ref=True, power=True)
        self._pin(x, y)

    def pwr_flag(self, x, y, net):
        """Power symbol at (x, y) + PWR_FLAG 5.08 mm to the right, joined by a wire."""
        self.power(net, x, y, 270 if net == "GND" else 90)
        self.wire(x, y, x + 7.62, y)
        self.pwr_n += 1
        ref = "#FLG%03d" % self.pwr_n
        fx = x + 7.62
        self._symbol("power:PWR_FLAG", ref, "PWR_FLAG", fx, y, 0,
                     [("Footprint", ""), ("Datasheet", "~"), ("Description", "Power flag")],
                     ["1"], ref_at=(fx, y - 2, "center"), val_at=(fx, y - 4.0, "center"), hide_ref=True, power=True)
        self._pin(fx, y)

    def part(self, lib_id, ref, value, x, y, rot=0, nets=None, fields=None, stub=2.54, in_bom=True,
             ref_at=None, val_at=None, stubs=None, manual=()):
        """Place a part; nets: pin number -> net name | None (no-connect).

        Pins listed in `manual` get no stub: the caller wires them.  Returns pin -> (x, y)."""
        assert ref not in self.refs, ref
        self.refs.add(ref)
        nets = nets or {}
        stubs = stubs or {}
        pins = pins_of(lib_id)
        fields = fields or []
        self._symbol(lib_id, ref, value, x, y, rot, fields, sorted(pins, key=_natkey), in_bom=in_bom,
                     ref_at=ref_at, val_at=val_at)
        ends = {}
        for num, (px, py, pa) in pins.items():
            if num not in nets:
                raise ValueError("%s pin %s has no net assignment" % (ref, num))
            net = nets[num]
            ex, ey = _xform(px, py, rot)
            ex, ey = r(x + ex), r(y + ey)
            ends[num] = (ex, ey)
            out = (pa + 180 + rot) % 360          # outward direction, lib frame (y up)
            if net is None:
                self.no_connect(ex, ey)
                continue
            self.nets.setdefault(net, []).append((ref, num))
            self._pin(ex, ey)
            if num in manual or "*" in manual:   # manual wiring: caller draws the wires
                continue
            L = stubs.get(num, stub)
            dx, dy = _vec(out)
            sx, sy = ex + dx * L, ey + dy * L
            if L:
                self.wire(ex, ey, sx, sy)
            if net in ("+3V3", "+1V2", "GND"):
                self.power(net, sx, sy, out)
            else:
                self.label(net, sx, sy, out)
        return ends

    def path(self, *pts):
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            self.wire(x1, y1, x2, y2)

    def _wire_items(self):
        """Split wires at every wire end / pin that lands on them and add the junction dots."""
        pts = set(self.pin_pts)
        for a, b in self.wires:
            pts.update((a, b))
        segs = set()
        for a, b in self.wires:
            lo, hi = (a, b) if a <= b else (b, a)
            if lo[0] == hi[0]:
                inner = sorted(p for p in pts if p[0] == lo[0] and lo[1] < p[1] < hi[1])
            else:
                inner = sorted(p for p in pts if p[1] == lo[1] and lo[0] < p[0] < hi[0])
            chain = [lo] + inner + [hi]
            segs.update(zip(chain, chain[1:]))
        ends = {}
        for a, b in segs:
            ends[a] = ends.get(a, 0) + 1
            ends[b] = ends.get(b, 0) + 1
        out = []
        for a, b in sorted(segs):
            out.append([S("wire"), [S("pts"), [S("xy"), a[0], a[1]], [S("xy"), b[0], b[1]]],
                        [S("stroke"), [S("width"), 0], [S("type"), S("default")]],
                        [S("uuid"), U("w", a[0], a[1], b[0], b[1])]])
        for p, n in sorted(ends.items()):
            if n >= 3 or (n == 2 and self.pin_pts.get(p)):
                out.append([S("junction"), [S("at"), p[0], p[1]], [S("diameter"), 0],
                            [S("color"), 0, 0, 0, 0], [S("uuid"), U("j", p[0], p[1])]])
        return out

    # -- output -------------------------------------------------------------
    def render(self, title_block):
        libs = [S("lib_symbols")] + [lib_symbol(l) for l in self.lib_ids]
        doc = [S("kicad_sch"), [S("version"), 20250114], [S("generator"), "eeschema"],
               [S("generator_version"), "9.0"], [S("uuid"), SHEET_UUID], [S("paper"), "A3"],
               title_block, libs] + self.items + self._wire_items() + [
            [S("sheet_instances"), [S("path"), "/", [S("page"), "1"]]],
            [S("embedded_fonts"), S("no")]]
        return dump(doc) + "\n"


def r(v):
    return round(v, 4)


def _vec(ang):
    """Unit vector for an angle in the library frame (y up), converted to screen (y down)."""
    a = math.radians(ang)
    return (round(math.cos(a), 6), round(-math.sin(a), 6))


def _xform(px, py, rot):
    """Library pin offset -> screen offset for a symbol rotated by rot (CCW)."""
    a = math.radians(rot)
    rx = px * math.cos(a) - py * math.sin(a)
    ry = px * math.sin(a) + py * math.cos(a)
    return (round(rx, 4), round(-ry, 4))


def _natkey(s):
    return (len(s), s)


# ---------------------------------------------------------------------------
