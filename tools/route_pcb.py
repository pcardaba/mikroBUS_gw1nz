"""Route mikroBUS_gw1nz.kicad_pcb (rev 1.2, 4 layers) on top of the gen_pcb.py placement.

    python3 tools/route_pcb.py [--no-freerouting]

Stack-up (JLC04161H-7628): F.Cu signals | In1.Cu solid GND | In2.Cu +3V3 plane with a +1V2 island | B.Cu signals.

Stages
  1. power: every FPGA supply pin goes to its decoupling capacitor on F.Cu (pin -> cap -> via), every other
     power / GND SMD pad gets a short stub and its own via to its plane.  +1V2 vias only inside the island,
     +3V3 vias well outside it, GND vias anywhere (In1 is one continuous plane: nothing is routed on it).
  2. signals: Freerouting (CLI) on F.Cu / B.Cu only, vias expensive, F.Cu preferred (it references the GND
     plane; B.Cu references the +3V3 plane).
  3. GND pours on F.Cu / B.Cu, stitched to In1.
The result is checked with kicad-cli DRC (schematic parity included).
"""
import math
import os
import shutil
import subprocess
import sys
from array import array

import pcbnew

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PCB = os.path.join(ROOT, "mikroBUS_gw1nz.kicad_pcb")
WORK = os.path.join(ROOT, "build", "route")
FREEROUTING = os.path.expanduser("~/.local/share/freerouting/freerouting-cli")
OX, OY = 100.0, 100.0
G = 0.05                       # grid (mm)
CLR = 0.15                     # copper clearance used by this script (board rule 0.127)
EDGE = 0.4
VIA_D, VIA_DRILL = 0.6, 0.3
VIA_PITCH = 1.0                # min centre distance between two vias (keeps the In1 antipads apart)
W_PWR, W_QFN = 0.3, 0.2
W, H, NOTCH = 25.4, 57.15, 2.54
OUTLINE = [(0, 0), (W, 0), (W, H - NOTCH), (W - NOTCH, H), (0, H)]
LAYERS = (pcbnew.F_Cu, pcbnew.B_Cu)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from gen_pcb import ISLAND     # +1V2 island on In2 (FPGA body)


def mm(v):
    return pcbnew.FromMM(v)


def to_mm(p):
    return (pcbnew.ToMM(p.x) - OX, pcbnew.ToMM(p.y) - OY)


def pt(x, y):
    return pcbnew.VECTOR2I(mm(OX + x), mm(OY + y))


def seg_dist(px, py, ax, ay, bx, by):
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
    return math.hypot(px - ax - t * dx, py - ay - t * dy)


def poly_dist(x, y, poly):
    """Signed distance to a polygon outline: < 0 inside."""
    d = min(seg_dist(x, y, *a, *b) for a, b in zip(poly, poly[1:] + poly[:1]))
    inside = False
    for (ax, ay), (bx, by) in zip(poly, poly[1:] + poly[:1]):
        if (ay > y) != (by > y) and x < ax + (y - ay) * (bx - ax) / (by - ay):
            inside = not inside
    return -d if inside else d


def edge_dist(x, y):
    return -poly_dist(x, y, OUTLINE)


# Signal corridors kept free of power / GND vias (x0, y0, x1, y1).  Empty since the fan-out (stage 1a) is
# routed before the power vias, which then simply avoid the real tracks.
KEEPOUT = []
CLOCK = {"/CLK_24M576", "Net-(X1-OUT)", "/MB_SCK"}
CLK_CLR = 0.2                  # Clock net class clearance


def need(a, b, clr):
    """Clearance between nets a and b (the Clock class asks for more)."""
    return max(clr, CLK_CLR) if (a in CLOCK or b in CLOCK) else clr


def keepout_ok(x, y, r=VIA_D / 2):
    return not any(x0 - r < x < x1 + r and y0 - r < y < y1 + r for x0, y0, x1, y1 in KEEPOUT)


def plane_ok(net, x, y):
    """Can a via of `net` at (x, y) reach its plane?"""
    if not keepout_ok(x, y):
        return False
    if net == "+1V2":
        return poly_dist(x, y, ISLAND) < -0.35
    if net == "+3V3":
        return poly_dist(x, y, ISLAND) > 0.8
    return True


# ---------------------------------------------------------------------------------------------------
# Obstacle map: for each layer, the centre positions forbidden to a probe of radius r (track or via)
class Occ:
    """Copper items as primitive shapes (for exact clearance checks of a few candidate positions)."""

    def __init__(self, board):
        self.items = []            # (layer set, net, kind, geometry)
        for fp in board.GetFootprints():
            for p in fp.Pads():
                ls = {L for L, lay in enumerate(LAYERS) if p.IsOnLayer(lay)}
                if not ls:
                    continue
                x, y = to_mm(p.GetPosition())
                sx, sy = pcbnew.ToMM(p.GetSize().x), pcbnew.ToMM(p.GetSize().y)
                if int(round(fp.GetOrientationDegrees())) % 180:
                    sx, sy = sy, sx
                hole = pcbnew.ToMM(p.GetDrillSize().x) / 2 if p.GetAttribute() == pcbnew.PAD_ATTRIB_PTH else 0
                if p.GetShape() == pcbnew.PAD_SHAPE_CIRCLE:
                    self.items.append((ls, p.GetNetname(), "circle", (x, y, sx / 2), hole))
                else:
                    self.items.append((ls, p.GetNetname(), "rect", (x, y, sx / 2, sy / 2), hole))
        for t in board.GetTracks():
            self.add_track(t)

    def add_track(self, t):
        if isinstance(t, pcbnew.PCB_VIA):
            x, y = to_mm(t.GetPosition())
            self.items.append(({0, 1}, t.GetNetname(), "via", (x, y, pcbnew.ToMM(t.GetWidth(pcbnew.F_Cu)) / 2),
                               pcbnew.ToMM(t.GetDrillValue()) / 2))
        else:
            L = 0 if t.GetLayer() == pcbnew.F_Cu else 1
            a, b = to_mm(t.GetStart()), to_mm(t.GetEnd())
            self.items.append(({L}, t.GetNetname(), "seg", (a[0], a[1], b[0], b[1], pcbnew.ToMM(t.GetWidth()) / 2), 0))

    @staticmethod
    def dist(kind, g, x, y):
        if kind in ("circle", "via"):
            return math.hypot(x - g[0], y - g[1]) - g[2]
        if kind == "rect":
            dx = max(abs(x - g[0]) - g[2], 0.0)
            dy = max(abs(y - g[1]) - g[3], 0.0)
            return math.hypot(dx, dy)
        return seg_dist(x, y, g[0], g[1], g[2], g[3]) - g[4]

    @staticmethod
    def seg_to_item(kind, g, ax, ay, bx, by):
        """Distance from segment a-b to an item (sampled)."""
        n = max(2, int(math.hypot(bx - ax, by - ay) / 0.02))
        return min(Occ.dist(kind, g, ax + (bx - ax) * k / n, ay + (by - ay) * k / n) for k in range(n + 1))

    def via_fits(self, net, x, y, clr=CLR):
        r = VIA_D / 2
        if edge_dist(x, y) < r + EDGE:
            return False
        for ls, n, kind, g, hole in self.items:
            if kind == "via":
                if math.hypot(x - g[0], y - g[1]) < VIA_PITCH - 1e-6:
                    return False
                if n == net:
                    continue
            if n == net and kind != "via":
                # same-net pad: the via must not sit in an SMD pad (no via-in-pad), may touch it
                if kind in ("rect", "circle") and ls == {0} and self.dist(kind, g, x, y) < r + 0.05:
                    return False
                continue
            if self.dist(kind, g, x, y) < r + need(net, n, clr) - 1e-4:
                return False
            if hole and math.hypot(x - g[0], y - g[1]) < hole + VIA_DRILL / 2 + 0.3:
                return False
        return True

    def blockers(self, net, L, a, b, hw, clr=CLR):
        """Items too close to segment a-b (for error messages): (net, kind, centre, gap)."""
        out = []
        for ls, n, kind, g, hole in self.items:
            if L in ls and n != net:
                d = self.seg_to_item(kind, g, a[0], a[1], b[0], b[1]) - hw
                if d < need(net, n, clr) - 1e-4:
                    out.append((n, kind, (round(g[0], 2), round(g[1], 2)), round(d, 3)))
        return out

    def seg_fits(self, net, L, ax, ay, bx, by, hw, clr=CLR):
        for ls, n, kind, g, hole in self.items:
            if L not in ls or n == net:
                continue
            # cheap reject
            if kind == "seg":
                cx, cy = (g[0] + g[2]) / 2, (g[1] + g[3]) / 2
                rad = math.hypot(g[2] - g[0], g[3] - g[1]) / 2 + g[4]
            else:
                cx, cy = g[0], g[1]
                rad = math.hypot(g[2], g[3]) if kind == "rect" else g[2]
            c = need(net, n, clr)
            if seg_dist(cx, cy, ax, ay, bx, by) > rad + hw + c + 0.05:
                continue
            if self.seg_to_item(kind, g, ax, ay, bx, by) < hw + c - 1e-4:
                return False
        return True


# ---------------------------------------------------------------------------------------------------
class Board:
    def __init__(self, board):
        self.b = board
        self.pads = {}
        for fp in board.GetFootprints():
            for p in fp.Pads():
                if p.GetNumber():
                    self.pads["%s.%s" % (fp.GetReference(), p.GetNumber())] = p
        self.nets = {str(k): v for k, v in board.GetNetsByName().items()}
        self.occ = Occ(board)

    def xy(self, pad):
        return to_mm(self.pads[pad].GetPosition())

    def track(self, net, pts, width, L=0):
        for a, b in zip(pts, pts[1:]):
            t = pcbnew.PCB_TRACK(self.b)
            t.SetStart(pt(*a))
            t.SetEnd(pt(*b))
            t.SetWidth(mm(width))
            t.SetLayer(LAYERS[L])
            t.SetNet(self.nets[net])
            self.b.Add(t)
            self.occ.add_track(t)

    def via(self, net, x, y):
        v = pcbnew.PCB_VIA(self.b)
        v.SetPosition(pt(x, y))
        v.SetWidth(mm(VIA_D))
        v.SetDrill(mm(VIA_DRILL))
        v.SetNet(self.nets[net])
        self.b.Add(v)
        self.occ.add_track(v)

    def btrack(self, net, pts, width):
        """B.Cu track along pts, checked against everything already on B.Cu."""
        for a, b in zip(pts, pts[1:]):
            if not self.occ.seg_fits(net, 1, a[0], a[1], b[0], b[1], width / 2):
                raise RuntimeError("%s: B.Cu segment %s-%s blocked" % (net, a, b))
        self.track(net, pts, width, L=1)

    def pad_via(self, pad, r=1.6, away=None, width=W_PWR, prefer=None, plane=True):
        """Via next to `pad` (plane rules respected) joined by a straight F.Cu stub.
        away: (x, y) of the part this pad decouples: the via goes on the far side of the pad.
        prefer: (dx, dy) unit direction to favour."""
        p = self.pads[pad]
        net = p.GetNetname()
        px, py = self.xy(pad)
        best = None
        n = int(r / G)
        for j in range(-n, n + 1):
            for i in range(-n, n + 1):
                x, y = round((px + i * G) / G) * G, round((py + j * G) / G) * G
                d = math.hypot(x - px, y - py)
                if d > r or d < 0.35:
                    continue
                score = d
                if away is not None:
                    score -= 0.8 * (math.hypot(x - away[0], y - away[1]) - math.hypot(px - away[0], py - away[1]))
                if prefer is not None:
                    score -= 0.5 * ((x - px) * prefer[0] + (y - py) * prefer[1])
                if best and score >= best[0]:
                    continue
                if not (plane_ok(net, x, y) if plane else keepout_ok(x, y)) or not self.occ.via_fits(net, x, y):
                    continue
                if not self.occ.seg_fits(net, 0, px, py, x, y, width / 2):
                    continue
                best = (score, x, y)
        if best is None:
            raise RuntimeError("no via position for " + pad)
        _, x, y = best
        self.track(net, [(px, py), (x, y)], width)
        self.via(net, x, y)
        return x, y


# ---------------------------------------------------------------------------------------------------
# Stage 1: power
U1C = (12.7, 20.32)
QFN_PWR = [  # (pin, cap pad, corner points of the F.Cu path) - pins leave straight out, then to the cap
    ("U1.1", "C8.1", [(9.75, 18.12), (9.2, 18.12), (8.58, 17.5)]),
    ("U1.36", "C7.1", [(15.65, 18.12), (16.2, 18.12), (16.82, 17.74)]),
    ("U1.25", "C9.1", [(15.65, 22.52), (16.2, 22.52), (16.82, 22.9)]),
    ("U1.12", "C5.1", [(9.75, 22.52), (9.2, 22.52), (8.58, 22.9)]),
    ("U1.37", "C6.1", [(14.9, 17.37), (14.9, 16.8), (15.3, 16.4), (15.3, 16.13)]),
]


def power(bd):
    # FPGA supply pins -> decoupling capacitor (0.25 mm: narrower than 0.4 mm pitch allows)
    for pin, cap, path in QFN_PWR:
        bd.track(bd.pads[pin].GetNetname(), path, W_QFN)
    # FPGA GND pins 2 / 26 straight into the exposed pad
    bd.track("GND", [(9.75, 18.52), (10.9, 18.52)], 0.2)
    bd.track("GND", [(15.65, 22.12), (14.5, 22.12)], 0.2)
    # exposed pad: 9 thermal / GND vias (3 x 3, 1.2 mm pitch) - 5 come from gen_pcb.py
    have = {(round(x, 2), round(y, 2)) for x, y in
            (to_mm(t.GetPosition()) for t in bd.b.GetTracks() if isinstance(t, pcbnew.PCB_VIA))}
    for dx in (-1.2, 0, 1.2):
        for dy in (-1.2, 0, 1.2):
            x, y = round(U1C[0] + dx, 2), round(U1C[1] + dy, 2)
            if (x, y) not in have:
                bd.via("GND", x, y)
    # decoupling capacitors: via on the far side of the cap
    capvia = {}
    for _, cap, _ in QFN_PWR:
        g = cap[:-1] + "2"
        capvia[cap] = bd.pad_via(cap, away=U1C)
        bd.pad_via(g, away=U1C)
    # LDO: C2 straddles IN / GND (straight 0.4 mm stubs, one +3V3 and one GND via between C2 and U2),
    # EN -> C10 (3.3 V bulk under the LDO) with its own +3V3 via; the left of C2 stays free for the fan-out
    bd.track("+3V3", [bd.xy("U2.1"), bd.xy("C2.1")], 0.4)
    bd.track("GND", [bd.xy("U2.2"), bd.xy("C2.2")], 0.4)
    bd.via("+3V3", 10.65, 28.25)
    bd.via("GND", 10.6, 29.3)
    bd.track("+3V3", [bd.xy("U2.3"), (10.62, 30.15), bd.xy("C10.1")], 0.4)
    bd.pad_via("C10.1", prefer=(0, 1), width=0.4)
    bd.pad_via("C10.2", prefer=(0, 1), width=0.4)
    bd.track("+1V2", [bd.xy("U2.5"), (14.8, 28.25), bd.xy("C3.1")], 0.4)
    # 1.2 V to the island: C3 / C4 vias, then a B.Cu trace (over the solid +3V3 plane) straight up into the
    # bottom-right corner of the island, between pins 24 and 25
    v3 = bd.pad_via("C3.1", plane=False, prefer=(1, 0), width=0.4)
    v4 = bd.pad_via("C4.1", plane=False, prefer=(1, 0), width=0.4)
    bd.btrack("+1V2", [v4, v3], 0.4)
    fx, fy = 15.65, 23.3
    if not bd.occ.via_fits("+1V2", fx, fy):
        raise RuntimeError("no room for the island feed via")
    bd.via("+1V2", fx, fy)
    bd.btrack("+1V2", [(fx, fy), (v3[0], fy + (v3[0] - fx)), v3], 0.4)
    for pad in ("C3.2", "C4.2"):
        bd.pad_via(pad, away=(13.84, 28.25), width=0.4)
    # oscillator: VDD and EN tied, C11 at VDD
    bd.track("+3V3", [bd.xy("X1.1"), bd.xy("X1.4")], 0.4)
    bd.track("+3V3", [bd.xy("X1.4"), bd.xy("C11.1")], W_PWR)    # C11 rotated: its 3.3 V pad above VDD
    bd.pad_via("X1.1", prefer=(-1, 0))
    bd.pad_via("C11.2", prefer=(-1, 0))
    bd.pad_via("X1.2", prefer=(1, 0))
    # RECONFIG_N network: C12 and R5 share one 3.3 V via
    bd.track("+3V3", [bd.xy("C12.1"), bd.xy("R5.1")], W_PWR)
    bd.pad_via("C12.1", prefer=(-1, -1))
    # mikroBUS 3.3 V input bulk capacitor next to J1 pin 7 (3V3) and pin 8 (GND)
    bd.track("+3V3", [bd.xy("C1.1"), (4.6, 51.29), (4.11, 50.8), bd.xy("J1.7")], 0.5)
    bd.track("GND", [bd.xy("C1.2"), (4.6, 52.84), (3.6, 53.34), bd.xy("J1.8")], 0.5)
    bd.pad_via("C1.1", prefer=(1, 0), width=0.4)
    bd.pad_via("C1.2", prefer=(1, 0), width=0.4)
    # everything else: one via per pad
    for pad in ("R15.1", "R16.1", "R10.1", "R13.1", "R14.1", "R7.1", "R1.1", "R9.1", "R8.1", "R12.1",
                "R2.2", "R3.2", "R4.2", "C13.2", "Q1.2", "SW1.2", "SW2.2", "D1.1"):
        try:
            bd.pad_via(pad)
        except RuntimeError:
            bd.pad_via(pad, r=2.5)
    return (fx, fy)


def island_keepout(board, feed_via):
    """B.Cu rule area over the +1V2 island: no signal track may cross the plane split under it.
    A pocket is left where the 1.2 V feed enters the island (bottom-right corner)."""
    (x0, y0), (x1, _), (_, y1), _ = ISLAND
    fx, fy = feed_via
    pts = [(x0, y0), (x1, y0), (x1, fy - 0.45), (fx - 0.5, fy - 0.45), (fx - 0.5, y1), (x0, y1)]
    z = pcbnew.ZONE(board)
    z.SetIsRuleArea(True)
    z.SetDoNotAllowTracks(True)
    z.SetDoNotAllowVias(False)
    z.SetDoNotAllowPads(False)
    z.SetDoNotAllowFootprints(False)
    z.SetLayer(pcbnew.B_Cu)
    z.SetZoneName("B.Cu keepout over 1V2 island")
    o = z.Outline()
    o.NewOutline()
    for x, y in pts:
        o.Append(mm(OX + x), mm(OY + y))
    board.Add(z)


# ---------------------------------------------------------------------------------------------------
# Stage 1b: signals whose topology is decided here (Freerouting routes the rest around them)
W_SIG = 0.15


def path(bd, net, legs, clr=CLR):
    """legs: list of (layer, [points]); a via is added between consecutive legs (at the shared point)."""
    for k, (L, pts) in enumerate(legs):
        for a, b in zip(pts, pts[1:]):
            if not bd.occ.seg_fits(net, L, a[0], a[1], b[0], b[1], W_SIG / 2, clr):
                raise RuntimeError("%s: %s segment %s-%s blocked" % (net, "FB"[L], a, b))
        if k:
            x, y = pts[0]
            if not bd.occ.via_fits(net, x, y, clr):
                raise RuntimeError("%s: no room for a via at %s" % (net, (x, y)))
            bd.via(net, x, y)
        bd.track(net, pts, W_SIG, L)


def prerouted(bd):
    # 24.576 MHz clock: series resistor R17 at the oscillator, one hop under the J4 fan-out (B.Cu, over the
    # +3V3 plane, right of the C7 vias), via just outside pin 33 between the pin 34 and pin 32 exits
    path(bd, "/CLK_24M576", [
        (0, [bd.xy("R17.2"), (18.75, 9.55), (19.2, 10.0)]),
        (1, [(19.2, 10.0), (19.2, 18.95), (18.7, 19.45), (17.25, 19.45)]),
        (0, [(17.25, 19.45), (16.85, 19.32), bd.xy("U1.33")]),
    ])
    # SPI SCK (pin 27, GCLKT_3) to J1 pin 4: via next to pin 27, B.Cu down the right side (past the end of the
    # 1.2 V feed), then diagonally under the board centre to the J1 through-hole pad: one via in total
    path(bd, "/MB_SCK", [
        (0, [bd.xy("U1.27"), (16.6, 21.72), (16.9, 22.02)]),
        (1, [(16.9, 22.02), (18.62, 22.02), (19.2, 22.6), (19.2, 30.8), (6.82, 43.18), bd.xy("J1.4")]),
    ])


# ---------------------------------------------------------------------------------------------------
# Stage 1a: FPGA fan-out, routed by hand (planar order around U1, see the notes per group)
# legs: (layer 0 = F.Cu / 1 = B.Cu, [points or "REF.PAD"]); a via joins two consecutive legs
FANOUT = {
    # --- top side (pins 37-48) ------------------------------------------------------------------
    # IOT10A (GCLKT_0) up the left of R15 / the READY via column, then right above C11 / R17, under R16
    "IO_IOT10A": [(0, ["U1.47", (10.9, 16.85), (10.74, 16.69), (10.74, 9.05), (10.9, 8.89), "J4.1"])],
    # DONE: one via right above pin 46, the rest (B.Cu down to Q1 / R7 / D3) is left to Freerouting
    "DONE": [(0, ["U1.46", (11.3, 16.97), (11.27, 16.94), (11.27, 16.3)]), (1, [(11.27, 16.3)])],
    "READY": [(0, ["U1.45", (11.7, 16.85), (11.8, 16.75), (11.8, 15.9), (11.7, 15.8), (11.7, 12.9)])],
    # JTAGSEL_N: between R15 and R3, one via above them, B.Cu down between their vias, left under the
    # fan-out and up the left edge to J6 (outside the JTAG bottom-layer lines)
    "JTAGSEL_N": [(0, ["U1.44", (12.1, 15.5), (12.025, 15.425), (12.025, 10.3)]),
                  (1, [(12.025, 10.3), (12.025, 13.3), (2.5, 13.3), (2.5, 2.54), "J6.1"])],
    "MODE0": [(0, ["U1.43", (12.5, 12.9)])],
    "MODE1": [(0, ["U1.42", (12.9, 13.5), (13.4, 13.0)])],
    # pins 41-38 to J4.2-J4.5: band under X1 / over C6
    "IO_IOT15B": [(0, ["U1.41", (13.3, 13.75), (19.4, 13.75), (21.72, 11.43), "J4.2"])],
    "IO_IOT16A": [(0, ["U1.40", (13.7, 14.05), (23.3, 14.05), "J4.3"])],
    "IO_IOT16B": [(0, ["U1.39", (14.1, 14.35), (20.2, 14.35), (22.36, 16.51), "J4.4"])],
    "IO_IOT17A": [(0, ["U1.38", (14.5, 14.65), (19.6, 14.65), (22.0, 17.05), (22.0, 18.4), (22.65, 19.05), "J4.5"])],
    # RECONFIG_N: R5 / C12, then up between J5.1 and J5.3, right between the two J5 rows to R6
    "RECONFIG_N": [(0, ["U1.48", (10.5, 16.97), (10.15, 16.62), "R5.2"]), (0, ["R5.2", "C12.2"]),
                   (0, ["C12.2", (8.4, 16.13), (8.4, 14.0), (8.89, 13.51), (8.89, 3.81), (18.9, 3.81),
                        (20.2, 5.11), "R6.1"])],
    # --- left side (pins 1-12): JTAG ---------------------------------------------------------------
    # TCK on F.Cu all the way (left of C8, up to R2 and J5.1); TMS / TDI / TDO go up beside it and swap
    # order on B.Cu through one via each (J5 order is TCK TDI TDO .. TMS, the FPGA order TCK TMS TDI TDO)
    "TCK": [(0, ["U1.3", (6.4, 18.92), (6.4, 8.19), "R2.1"]), (0, ["R2.1", "J5.1"])],
    "TMS": [(0, ["U1.4", (4.8, 19.32), (4.8, 12.5), (5.3, 12.0), (5.6, 12.0)]),
            (1, [(5.6, 12.0), (6.3, 12.0), (6.3, 7.3), (17.78, 7.3), "J5.9"]), (0, ["J5.9", (17.78, 6.6), (18.29, 7.2), "R16.2"])],
    "TDI": [(0, ["U1.5", (9.25, 19.72), (9.15, 19.62), (4.5, 19.62), (4.5, 11.5), (5.0, 11.0), (5.6, 11.0)]),
            (1, [(5.6, 11.0), (4.9, 10.3), (4.9, 6.6), (10.16, 6.6), "J5.3"])],
    "TDO": [(0, ["U1.7", (9.25, 20.52), (9.095, 20.675), (4.2, 20.675), (4.2, 10.5), (4.7, 10.0), (5.6, 10.0)]),
            (1, [(5.6, 10.0), (5.6, 6.95), (12.7, 6.95), "J5.5"])],
    # USER_RST_N: via right at pin 6 (TDI / TDO step aside), B.Cu continued by Freerouting
    "USER_RST_N": [(0, ["U1.6", (8.85, 20.15)]), (1, [(8.85, 20.15)])],
    # --- left side: user I/O to J3.1-J3.4 (outside the JTAG lines) -----------------------------------
    "IO_IOT10B": [(0, ["U1.8", (9.35, 20.92), (9.27, 21.0), (3.9, 21.0), (3.9, 8.89), "J3.1"])],
    "IO_IOR2A": [(0, ["U1.9", (3.6, 21.32), (3.6, 11.43), "J3.2"])],
    "IO_IOR2B": [(0, ["U1.10", (3.3, 21.72), (3.3, 13.97), "J3.3"])],
    "IO_IOR3A": [(0, ["U1.11", (3.0, 22.12), (3.0, 16.51), "J3.4"])],
    # --- bottom side (pins 13-24) -----------------------------------------------------------------
    # 13-17 to J3.5-J3.9, 18-21 down to J1 (nested: each line turns left one step lower)
    "IO_IOR10B": [(0, ["U1.13", (10.5, 23.85), (2.7, 23.85), (2.7, 19.05), "J3.5"])],
    "IO_IOR6B": [(0, ["U1.14", (10.9, 24.15), (2.4, 24.15), (2.4, 21.59), "J3.6"])],
    "IO_IOR6D": [(0, ["U1.15", (11.3, 24.5), (1.27, 24.5)])],
    "IO_IOR6F": [(0, ["U1.16", (11.7, 24.8), (3.0, 24.8), (3.0, 26.67), "J3.8"])],
    "IO_IOR6G": [(0, ["U1.17", (12.1, 25.1), (3.3, 25.1), (3.3, 29.21), "J3.9"])],
    "MB_RST": [(0, ["U1.18", (12.5, 25.4), (3.6, 25.4), (3.6, 38.1), "J1.2"])],
    "MB_CS": [(0, ["U1.19", (12.9, 25.7), (3.9, 25.7), (3.9, 40.64), "J1.3"])],
    "MB_MISO": [(0, ["U1.20", (13.3, 26.0), (4.2, 26.0), (4.2, 45.72), "J1.5"])],
    "MB_MOSI": [(0, ["U1.21", (13.7, 26.3), (4.5, 26.3), (4.5, 48.26), "J1.6"])],
    # 22-24 right under C9, down the right of the LDO output group to J2.4-J2.6
    "MB_SDA": [(0, ["U1.22", (14.1, 24.7), (17.7, 24.7), (17.7, 48.26), "J2.6"]), (0, ["R14.2", (21.41, 48.26)])],
    "MB_SCL": [(0, ["U1.23", (14.5, 24.4), (18.0, 24.4), (18.0, 45.72), "J2.5"]), (0, ["R13.2", (21.41, 45.72)])],
    "MB_TX": [(0, ["U1.24", (14.9, 24.1), (18.3, 24.1), (18.3, 43.18), "J2.4"])],
    # --- right side (pins 25-36): pitch 0.4 -> 0.32 below the clock via (jogs staggered bottom-up) ------
    "MB_RX": [(0, ["U1.28", (19.05, 21.32), (19.05, 40.64), "J2.3"])],
    "MB_INT": [(0, ["U1.29", (16.1, 20.92), (16.18, 21.0), (19.35, 21.0), (19.35, 38.1), "J2.2"])],
    "MB_PWM": [(0, ["U1.30", (16.18, 20.52), (16.34, 20.68), (19.65, 20.68), (19.65, 35.56), "J2.1"])],
    "IO_IOR6A": [(0, ["U1.31", (16.34, 20.12), (16.58, 20.36), (19.95, 20.36), (19.95, 29.21), "J4.9"])],
    "IO_IOR5B": [(0, ["U1.32", (16.58, 19.72), (16.9, 20.04), (20.25, 20.04), (20.25, 26.67), "J4.8"])],
    "IO_IOR3B": [(0, ["U1.34", (16.1, 18.92), (16.17, 18.85), (20.55, 18.85), (20.55, 24.13), "J4.7"])],
    "IO_IOT17B": [(0, ["U1.35", (20.85, 18.52), (20.85, 21.59), "J4.6"])],
    # --- small local nets ------------------------------------------------------------------------
    "Net-(X1-OUT)": [(0, ["X1.3", (16.89, 10.6), "R17.1"])],
    "Net-(R6-Pad2)": [(0, ["R6.2", "SW2.1"])],
}


def fanout(bd):
    """Route FANOUT; every segment / via is checked (clearance by net class).  Returns the conflicts."""
    errs = []
    for name, legs in FANOUT.items():
        net = name if name in bd.nets else "/" + name
        prev = None
        for L, pts in legs:
            first = pts[0]
            pts = [bd.xy(p) if isinstance(p, str) else p for p in pts]
            tht = isinstance(first, str) and bd.pads[first].GetAttribute() == pcbnew.PAD_ATTRIB_PTH
            if prev is not None and prev[0] != L and not tht:   # layer change: via at the shared point
                x, y = pts[0]
                if not bd.occ.via_fits(net, x, y):
                    errs.append("%s: via %s" % (name, (x, y)))
                bd.via(net, x, y)
            for a, b in zip(pts, pts[1:]):
                if not bd.occ.seg_fits(net, L, a[0], a[1], b[0], b[1], W_SIG / 2):
                    errs.append("%s: %s %s-%s  blocked by %s" % (name, "FB"[L], a, b,
                                                                  bd.occ.blockers(net, L, a, b, W_SIG / 2)))
            if len(pts) > 1:
                bd.track(net, pts, W_SIG, L)
            prev = (L, pts[-1])
    return errs


# ---------------------------------------------------------------------------------------------------
def save(board, path):
    """Fill the zones and save (the .kicad_pro next to it gets the project rules for kicad-cli DRC)."""
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(path, board)
    shutil.copy(os.path.join(ROOT, "mikroBUS_gw1nz.kicad_pro"), os.path.splitext(path)[0] + ".kicad_pro")


def drc(path):
    rpt = os.path.splitext(path)[0] + ".drc.rpt"
    subprocess.run(["kicad-cli", "pcb", "drc", "--schematic-parity", "-o", rpt, path], capture_output=True)
    counts = {}
    for line in open(rpt):
        if line.startswith("["):
            k = line.split("]")[0][1:]
            counts[k] = counts.get(k, 0) + 1
    return counts, rpt


# ---------------------------------------------------------------------------------------------------
# Stage 2: Freerouting
AUTOROUTE = """    (autoroute_settings
      (fanout off)
      (autoroute on)
      (postroute on)
      (vias on)
      (via_costs %d)
      (plane_via_costs 5)
      (start_ripup_costs 100)
      (start_pass_no 1)
      (layer_rule F.Cu
        (active on)
        (preferred_direction horizontal)
        (preferred_direction_trace_costs 1.0)
        (against_preferred_direction_trace_costs 1.2)
      )
      (layer_rule B.Cu
        (active on)
        (preferred_direction vertical)
        (preferred_direction_trace_costs %.1f)
        (against_preferred_direction_trace_costs %.1f)
      )
    )
"""


def freeroute(board_path, out_path, via_costs=200, b_cost=2.0, passes=60):
    """Export DSN (pre-routed copper protected), run the Freerouting CLI, import the session."""
    base = os.path.splitext(board_path)[0]
    b = pcbnew.LoadBoard(board_path)
    if not pcbnew.ExportSpecctraDSN(b, base + ".dsn"):
        raise SystemExit("DSN export failed")
    s = open(base + ".dsn").read().replace("(type route)", "(type protect)")
    s = s.replace('    (via "Via[0-3]_600:300_um")\n    (rule',
                  AUTOROUTE % (via_costs, b_cost, b_cost * 1.2) + '    (via "Via[0-3]_600:300_um")\n    (rule', 1)
    open(base + ".fr.dsn", "w").write(s)
    log = open(base + ".fr.log", "w")
    subprocess.run([FREEROUTING, "-de", base + ".fr.dsn", "-do", base + ".ses", "-mp", str(passes),
                    "--router.autorouter.ignore_net_classes=Power",
                    "--gui.enabled=false"], stdout=log, stderr=log, check=True)
    if not pcbnew.ImportSpecctraSES(b, base + ".ses"):
        raise SystemExit("SES import failed")
    save(b, out_path)
    return b


# ---------------------------------------------------------------------------------------------------
# Stage 3: GND pours on the outer layers, stitched to the In1 plane
def gnd_pours(board):
    gnd = board.GetNetsByName()["GND"]
    for lay, name in ((pcbnew.F_Cu, "GND top"), (pcbnew.B_Cu, "GND bottom")):
        z = pcbnew.ZONE(board)
        z.SetLayer(lay)
        z.SetNet(gnd)
        z.SetZoneName(name)
        o = z.Outline()
        o.NewOutline()
        for x, y in OUTLINE:
            o.Append(mm(OX + x), mm(OY + y))
        z.SetLocalClearance(mm(0.25))
        z.SetMinThickness(mm(0.25))
        z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)     # thermal reliefs: even soldering of 0402 parts
        z.SetThermalReliefGap(mm(0.2))
        z.SetThermalReliefSpokeWidth(mm(0.3))
        z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
        z.SetAssignedPriority(0)
        board.Add(z)
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())


def stitch(board, pitch=2.5):
    """GND vias on a staggered grid wherever both outer pours have copper and a via fits."""
    zones = {z.GetLayer(): z for z in board.Zones() if not z.GetIsRuleArea() and z.GetNetname() == "GND"
             and z.GetLayer() in LAYERS}
    occ = Occ(board)
    # a via hole under a silkscreen label leaves a gap in the printed text: keep stitching vias clear of it
    labels = [d.GetEffectiveShape(d.GetLayer()) for d in board.GetDrawings()
              if d.GetClass() == "PCB_TEXT" and d.GetLayer() in (pcbnew.F_SilkS, pcbnew.B_SilkS)]
    added = 0
    row = 0
    y = 1.2
    while y < H - 0.8:
        x = 1.0 + (pitch / 2 if row % 2 else 0.0)
        while x < W - 0.8:
            best = None
            for dx, dy in ((0, 0), (0.3, 0), (-0.3, 0), (0, 0.3), (0, -0.3), (0.3, 0.3), (-0.3, -0.3)):
                cx, cy = round((x + dx) / G) * G, round((y + dy) / G) * G
                ok = all(zones[l].HitTestFilledArea(l, pt(cx + ex, cy + ey))
                         for l in LAYERS for ex, ey in ((0.35, 0), (-0.35, 0), (0, 0.35), (0, -0.35)))
                if ok and occ.via_fits("GND", cx, cy) and \
                        not any(sh.Collide(pt(cx, cy), mm(VIA_DRILL / 2 + 0.1)) for sh in labels):
                    best = (cx, cy)
                    break
            if best:
                v = pcbnew.PCB_VIA(board)
                v.SetPosition(pt(*best))
                v.SetWidth(mm(VIA_D))
                v.SetDrill(mm(VIA_DRILL))
                v.SetNet(board.GetNetsByName()["GND"])
                board.Add(v)
                occ.add_track(v)
                added += 1
            x += pitch
        y += pitch / 2
        row += 1
    board.BuildConnectivity()
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    return added


def drop_redundant(board):
    """Remove tracks lying entirely on a longer track of the same net and layer (Freerouting exit stubs
    duplicated over the hand-routed fan-out)."""
    tr = [t for t in board.GetTracks() if not isinstance(t, pcbnew.PCB_VIA)]
    gone = 0
    for t in tr:
        a, b = to_mm(t.GetStart()), to_mm(t.GetEnd())
        for u in tr:
            if u is t or u.GetNetname() != t.GetNetname() or u.GetLayer() != t.GetLayer() or \
                    u.GetLength() <= t.GetLength():
                continue
            p, q = to_mm(u.GetStart()), to_mm(u.GetEnd())
            if seg_dist(*a, *p, *q) < 1e-3 and seg_dist(*b, *p, *q) < 1e-3:
                board.Remove(t)
                gone += 1
                break
    return gone


def report(board):
    """Signal vias per net and B.Cu length per net."""
    from collections import Counter, defaultdict
    vias = Counter(t.GetNetname() for t in board.GetTracks() if isinstance(t, pcbnew.PCB_VIA))
    blen = defaultdict(float)
    for t in board.GetTracks():
        if not isinstance(t, pcbnew.PCB_VIA) and t.GetLayer() == pcbnew.B_Cu:
            blen[t.GetNetname()] += pcbnew.ToMM(t.GetLength())
    sig = {k: v for k, v in sorted(vias.items()) if k not in ("GND", "+3V3", "+1V2")}
    print("signal vias: %d  %s" % (sum(sig.values()), sig))
    print("B.Cu mm: %s" % {k: round(v, 1) for k, v in sorted(blen.items())})
    # B.Cu signal tracks crossing the edge of the +1V2 island (a split in their In2 reference plane)
    cross = defaultdict(int)
    for t in board.GetTracks():
        if isinstance(t, pcbnew.PCB_VIA) or t.GetLayer() != pcbnew.B_Cu or t.GetNetname() in ("+1V2", "GND", "+3V3"):
            continue
        a, c = to_mm(t.GetStart()), to_mm(t.GetEnd())
        k = int(max(abs(c[0] - a[0]), abs(c[1] - a[1])) / 0.05) + 1
        ins = [poly_dist(a[0] + (c[0] - a[0]) * i / k, a[1] + (c[1] - a[1]) * i / k, ISLAND) < 0 for i in range(k + 1)]
        cross[t.GetNetname()] += sum(1 for i in range(k) if ins[i] != ins[i + 1])
    print("B.Cu island-edge crossings: %s" % (dict(cross) if any(cross.values()) else "none"))
    # vias inside SMD pads (the solder drains into the hole): only the FPGA thermal pad may have them
    inpad = [(f.GetReference(), p.GetNumber(), to_mm(v.GetPosition()))
             for v in board.GetTracks() if isinstance(v, pcbnew.PCB_VIA)
             for f in board.GetFootprints() for p in f.Pads()
             if p.GetAttribute() == pcbnew.PAD_ATTRIB_SMD and p.HitTest(v.GetPosition())
             and not (f.GetReference() == "U1" and p.GetNumber() in ("49", ""))]
    print("vias in SMD pads: %s" % (inpad if inpad else "none"))


def main():
    os.makedirs(WORK, exist_ok=True)
    src = os.path.join(WORK, "placed.kicad_pcb")
    shutil.copy(PCB, src)
    board = pcbnew.LoadBoard(src)
    bd = Board(board)
    prerouted(bd)
    errs = fanout(bd)
    print("fan-out conflicts: %d" % len(errs))
    for e in errs:
        print("  " + e)
    feed = power(bd)
    if "--keepout" in sys.argv:
        island_keepout(board, feed)
    out = os.path.join(WORK, "power.kicad_pcb")
    save(board, out)
    print("written", out)
    if "--no-freerouting" in sys.argv:
        return
    routed = os.path.join(WORK, "routed.kicad_pcb")
    if "--reuse" not in sys.argv:
        freeroute(out, routed)
    b = pcbnew.LoadBoard(routed)
    print("redundant tracks removed:", drop_redundant(b))
    report(b)
    print("routed:", drc(routed)[0])
    gnd_pours(b)
    print("stitching vias:", stitch(b))
    final = os.path.join(WORK, "final.kicad_pcb")
    save(b, final)
    print("final:", drc(final)[0])


if __name__ == "__main__":
    main()
