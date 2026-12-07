"""Build mikroBUS_gw1nz.kicad_pcb (4 layers, placement + planes, not routed) with the KiCad pcbnew API.

Run after gen_sch.py:  python3 tools/gen_pcb.py [--force]
Footprints, values, LCSC fields and schematic links come from the schematic netlist (kicad-cli),
placement from PLACE below, silkscreen pin names from design.connector_rows().
Coordinates: board frame in mm, origin = top-left corner of the board, y down.
"""
import os
import subprocess
import sys
import tempfile

import pcbnew
from sexpr import parse, find, findall
import design
import gen_pro

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PROJECT = "mikroBUS_gw1nz"
KICAD_FP = "/usr/share/kicad/footprints"
OX, OY = 100.0, 100.0          # board origin on the drawing sheet

# 3D models (renders only): the KiCad 9 library has no model for these two footprints, so use the closest
# stock model (same body size, pitch and pad layout).  U1: GW1NZ QN48 = 6x6 mm, 0.4 mm pitch (UQFN model is
# thinner, invisible from above).  X1: 3225 ceramic oscillator = same body and 4 pads as the 3225 crystal.
MODEL_SUBST = {
    "QFN-48-1EP_6x6mm_P0.4mm_EP4.3x4.3mm": "Package_DFN_QFN.3dshapes/UQFN-48-1EP_6x6mm_P0.4mm_EP4.45x4.45mm.step",
    "Oscillator_SMD_Abracon_ASE-4Pin_3.2x2.5mm": "Crystal.3dshapes/Crystal_SMD_3225-4Pin_3.2x2.5mm.step",
}

# --- outline: add-on board size L (mikroBUS standard specifications v2.00, 2015, p.12) ---------
W, H = 25.4, 57.15
R_TOP = 2.54                   # rounded top corners
NOTCH = 2.54                   # 45 deg insertion notch, bottom-right corner (mandatory)

# --- pin grid -------------------------------------------------------------------------------------
X_L, X_R = 1.27, W - 1.27      # mikroBUS rows 22.86 mm apart
Y_MB1 = H - 3.81 - 7 * 2.54    # mikroBUS pin 1 (AN / PWM) = 35.56; GND pin 3.81 mm above the bottom edge
Y_IO1 = Y_MB1 - 3.81 - 9 * 2.54  # user I/O pin 1 = 8.89: 1.5 pitch gap -> separate group, off the mikroBUS grid
Y_JTAG = 5.08                  # J5 odd row (TCK TDI TDO NC TMS); even row (GND NC VCC NC GND) at 2.54

FPGA_X, FPGA_Y = 12.7, 20.32
LED_Y = 51.0
# +1V2 island on In2 under the FPGA body only (In2 is +3V3 everywhere else, so no B.Cu signal crosses a
# plane split outside the FPGA area); the LDO feeds it with a B.Cu trace (tools/route_pcb.py)
ISLAND = [(FPGA_X - 3.3, FPGA_Y - 3.3), (FPGA_X + 3.3, FPGA_Y - 3.3), (FPGA_X + 3.3, FPGA_Y + 3.3),
          (FPGA_X - 3.3, FPGA_Y + 3.3)]
MID_X = 15.6                   # column of small parts between the mikroBUS rows

# ref -> (x, y, rotation deg).  Rotation 90 puts pad 1 of a two-pad part at the bottom, 270 at the top,
# 0 at the left, 180 at the right.
PLACE = {
    # connectors (plated holes only)
    "J1": (X_L, Y_MB1, 0), "J2": (X_R, Y_MB1, 0),
    "J3": (X_L, Y_IO1, 0), "J4": (X_R, Y_IO1, 0),
    "J5": (7.62, Y_JTAG, 90),          # pin 1 at left, odd row below the even row
    "J6": (3.81, 2.54, 0),             # SEL (pin 1) above GND (pin 2)
    # FPGA, not rotated: pins 1-12 left (top to bottom), 13-24 bottom, 25-36 right, 37-48 top
    "U1": (FPGA_X, FPGA_Y, 0),
    # decoupling: supply pad of each capacitor 1.2 mm from its FPGA pin, courtyards touching
    "C8": (8.1, 17.4, 180),            # VCCIO0 pin 1  (left side, top)
    "C5": (8.1, 22.9, 180),            # VCC pin 12    (left side, bottom)
    "C9": (17.3, 22.9, 0),             # VCCIO1 pin 25 (right side, bottom)
    "C7": (17.3, 17.74, 0),            # VCCX pin 36   (right side, top)
    "C6": (15.3, 15.65, 90),            # VCC pin 37    (top side, right end)
    # Config pins 42-46 (0.4 mm pitch) leave straight up between I/O 47 and I/O 41; their resistors sit
    # in a row 4 mm above the pins, where the fan-out has room: READY pull-up, MODE0, MODE1 straps
    "R15": (11.45, 12.3, 270), "R3": (12.6, 12.3, 90), "R4": (13.65, 12.3, 90),
    # oscillator with its decoupling capacitor and series resistor above it; from R17 the clock goes
    # to pin 33 on the bottom layer, under the J4 fan-out
    "X1": (16.4, 11.9, 0), "C11": (15.2, 9.55, 180), "R17": (17.4, 9.55, 0),
    # JTAG: TCK pull-down under J5 pin 1, TMS pull-up under J5 pin 9
    "R2": (7.62, 8.7, 270), "R16": (17.78, 8.0, 0),
    # RELOAD: button top-right with its series resistor; pull-up and debounce capacitor at pin 48
    "SW2": (22.6, 4.0, 90), "R6": (20.2, 6.2, 270),
    "R5": (10.15, 15.65, 270), "C12": (9.1, 15.65, 270),
    # power: LDO under the FPGA, input capacitor on its left, output parts on its right; the 3.3 V bulk C10
    # sits under the LDO (2026-11-27, user approved) so the bottom-left fan-out (pins 13-21) has room
    "U2": (12.7, 29.2, 0),
    "C10": (11.4, 31.9, 0), "C2": (9.75, 28.725, 270),   # C2 straddles U2 IN / GND
    "C3": (15.65, 28.5, 90), "C4": (15.65, 31.05, 90),
    "C1": (5.6, 52.07, 270),           # input bulk at the mikroBUS 3V3 pin, between the pin labels and D1
    # user reset, DONE LED driver, I2C pull-ups (between the mikroBUS rows)
    "SW1": (12.7, 37.6, 90),
    "R10": (MID_X, 35.6, 90), "R11": (MID_X, 37.8, 90), "C13": (MID_X, 40.0, 90),
    "Q1": (12.7, 43.6, 0), "R7": (10.1, 43.0, 270),
    # I2C pull-ups next to J2 (2026-11-27, user approved): R13 between the TX and SCL traces, R14 between
    # the SCL and SDA traces, each tapping the line below it (in the middle column SCL had to cross SDA)
    "R13": (20.9, 44.45, 0), "R14": (20.9, 46.99, 0),
    # LEDs (PWR RLD DONE RST) with their resistors on the right
    "D1": (7.6, LED_Y, 90), "R1": (9.3, LED_Y, 90),
    "D3": (11.0, LED_Y, 90), "R9": (12.7, LED_Y, 90),
    # D2 is turned 180 deg (cathode up): its cathode track arrives from above, so with the cathode at the
    # bottom it crossed the R8-D2 link and Freerouting put that link on B.Cu with a via inside each pad
    "D2": (14.4, LED_Y, 270), "R8": (16.1, LED_Y, 90),
    "D4": (17.8, LED_Y, 90), "R12": (19.5, LED_Y, 90),
}

LABEL_H, LABEL_W, LABEL_T = 0.8, 0.7, 0.15     # silkscreen pin names (JLCPCB: line >= 0.15 mm)
PAD_R = 0.85


# ---------------------------------------------------------------------------------------------------
def mm(v):
    return pcbnew.FromMM(v)


def pt(x, y):
    return pcbnew.VECTOR2I(mm(OX + x), mm(OY + y))


def read_netlist():
    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "n.net")
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o", out,
                        os.path.join(ROOT, PROJECT + ".kicad_sch")], check=True, capture_output=True)
        t = parse(open(out).read())
    comps = {}
    for c in findall(find(t, "components"), "comp"):
        ref = find(c, "ref")[1]
        props = {find(p, "name")[1]: (find(p, "value")[1] if find(p, "value") else "") for p in findall(c, "property")}
        comps[ref] = dict(value=find(c, "value")[1], footprint=find(c, "footprint")[1],
                          uuid=find(c, "tstamps")[1], props=props)
    pins = {}
    for n in findall(find(t, "nets"), "net"):
        name = find(n, "name")[1]
        for node in findall(n, "node"):
            pins[(find(node, "ref")[1], find(node, "pin")[1])] = name
    return comps, pins


def add_seg(board, a, b, layer, width=0.1):
    s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_SEGMENT)
    s.SetStart(pt(*a))
    s.SetEnd(pt(*b))
    s.SetLayer(layer)
    s.SetWidth(mm(width))
    board.Add(s)


def add_arc(board, start, mid, end, layer, width=0.05):
    s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_ARC)
    s.SetArcGeometry(pt(*start), pt(*mid), pt(*end))
    s.SetLayer(layer)
    s.SetWidth(mm(width))
    board.Add(s)


def add_poly(board, pts, layer, fill=True, width=0.0):
    s = pcbnew.PCB_SHAPE(board, pcbnew.SHAPE_T_POLY)
    s.SetPolyPoints([pt(x, y) for x, y in pts])
    s.SetLayer(layer)
    s.SetFilled(fill)
    s.SetWidth(mm(width))
    board.Add(s)


def add_text(board, txt, x, y, layer=None, rot=0, h=LABEL_H, w=LABEL_W, t=LABEL_T, just="center", bold=False):
    layer = pcbnew.F_SilkS if layer is None else layer
    tx = pcbnew.PCB_TEXT(board)
    tx.SetText(txt)
    tx.SetPosition(pt(x, y))
    tx.SetLayer(layer)
    tx.SetTextSize(pcbnew.VECTOR2I(mm(w), mm(h)))
    tx.SetTextThickness(mm(t))
    tx.SetTextAngleDegrees(rot)
    tx.SetHorizJustify({"left": pcbnew.GR_TEXT_H_ALIGN_LEFT, "right": pcbnew.GR_TEXT_H_ALIGN_RIGHT,
                        "center": pcbnew.GR_TEXT_H_ALIGN_CENTER}[just])
    tx.SetVertJustify(pcbnew.GR_TEXT_V_ALIGN_CENTER)
    if layer in (pcbnew.B_SilkS, pcbnew.B_Cu, pcbnew.B_Fab):
        tx.SetMirrored(True)
    board.Add(tx)
    return tx


def design_rules(board):
    """JLCPCB 4-layer standard capabilities with margin (also written to the .kicad_pro by gen_pro.py)."""
    ds = board.GetDesignSettings()
    ds.m_TrackMinWidth = mm(0.127)
    ds.m_MinClearance = mm(0.127)
    ds.m_ViasMinSize = mm(0.5)
    ds.m_ViasMinAnnularWidth = mm(0.13)
    ds.m_MinThroughDrill = mm(0.3)
    ds.m_HoleToHoleMin = mm(0.25)
    ds.m_HoleClearance = mm(0.2)
    ds.m_CopperEdgeClearance = mm(0.3)
    ds.m_MinSilkTextHeight = mm(0.8)
    ds.m_MinSilkTextThickness = mm(0.15)
    ds.SetBoardThickness(mm(1.6))


def outline(board):
    e, r = pcbnew.Edge_Cuts, R_TOP
    c45 = r * (1 - 0.7071067811865476)
    add_seg(board, (r, 0), (W - r, 0), e, 0.05)
    add_arc(board, (W - r, 0), (W - c45, c45), (W, r), e)
    add_seg(board, (W, r), (W, H - NOTCH), e, 0.05)
    add_seg(board, (W, H - NOTCH), (W - NOTCH, H), e, 0.05)
    add_seg(board, (W - NOTCH, H), (0, H), e, 0.05)
    add_seg(board, (0, H), (0, r), e, 0.05)
    add_arc(board, (0, r), (c45, c45), (r, 0), e)


def zone(board, net, layer, pts, priority=0, name=""):
    z = pcbnew.ZONE(board)
    z.SetLayer(layer)
    z.SetNet(board.FindNet(net))
    assert z.GetNetCode() > 0, net
    z.SetAssignedPriority(priority)
    z.SetLocalClearance(mm(0.2))
    z.SetMinThickness(mm(0.2))
    z.SetPadConnection(pcbnew.ZONE_CONNECTION_THERMAL)
    z.SetThermalReliefGap(mm(0.25))
    z.SetThermalReliefSpokeWidth(mm(0.3))
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    if name:
        z.SetZoneName(name)
    o = z.Outline()
    o.NewOutline()
    for x, y in pts:
        o.Append(mm(OX + x), mm(OY + y))
    board.Add(z)
    return z


def board_poly(inset=0.0):
    """Board outline polygon (corners approximated), optionally inset."""
    i = inset
    return [(i + 0.8, i), (W - i - 0.8, i), (W - i, i + 0.8), (W - i, H - NOTCH - i * 0.4),
            (W - NOTCH - i * 0.4, H - i), (i, H - i), (i, i + 0.8)]


# --- silkscreen ----------------------------------------------------------------------------------
def pin_xy(ref, pin):
    """Board position of a connector pin from PLACE (stock 2.54 mm header footprints)."""
    x, y, rot = PLACE[ref]
    p = int(pin)
    if ref == "J5":                         # rot 90: odd pins right along y0, even pins one row above
        col, row = (p - 1) // 2, (p - 1) % 2
        return (x + 2.54 * col, y - 2.54 * row)
    return (x, y + 2.54 * (p - 1))


def silkscreen(board):
    rows = design.connector_rows()
    gap = PAD_R + 0.35
    for ref, side in (("J1", "L"), ("J3", "L"), ("J2", "R"), ("J4", "R")):
        for p, net, label in rows[ref]:
            x, y = pin_xy(ref, p)
            if side == "L":
                add_text(board, label, x + gap, y, just="left")
            else:
                add_text(board, label, x - gap, y, just="right")
    for p, net, label in rows["J5"]:
        x, y = pin_xy("J5", p)
        add_text(board, label, x, y - 1.7 if p % 2 == 0 else y + 1.7)   # clear of a fitted header body
    for p, net, label in rows["J6"]:
        x, y = pin_xy("J6", p)
        add_text(board, label, x - gap, y, just="right")
    # pin-1 marker of the JTAG header (no shroud: plain 2x5 pins)
    x1, y1 = pin_xy("J5", 1)
    add_poly(board, [(x1 - 1.25, y1), (x1 - 1.85, y1 - 0.4), (x1 - 1.85, y1 + 0.4)], pcbnew.F_SilkS)
    # separation between the user I/O group and the mikroBUS rows, 3.3 V marker
    ysep = Y_MB1 - 1.9
    add_seg(board, (0.4, ysep), (3.4, ysep), pcbnew.F_SilkS, 0.15)
    add_seg(board, (W - 3.4, ysep), (W - 0.4, ysep), pcbnew.F_SilkS, 0.15)
    add_text(board, "3.3V I/O ONLY", W / 2, ysep, h=0.8, w=0.7)
    # buttons and LEDs
    sx, sy, _ = PLACE["SW2"]
    add_text(board, "RELOAD", sx - 2.4, sy - 1.0, rot=90)
    sx, sy, _ = PLACE["SW1"]
    add_text(board, "RESET", sx - 2.6, sy, rot=90)
    for ref, label in (("D1", "PWR"), ("D3", "RLD"), ("D2", "DONE"), ("D4", "RST")):
        x, y, _ = PLACE[ref]
        add_text(board, label, x, y + 2.6)
    # board name (front, bottom), revision on the back
    add_text(board, design.BOARD["name_silk"], W / 2 - 0.6, H - 1.35, h=1.0, w=0.9, t=0.18)
    add_text(board, "GW1NZ-LV1 FPGA  rev " + design.BOARD["rev"], W / 2, H - 1.6, layer=pcbnew.B_SilkS, h=1.0, w=0.9, t=0.18)
    add_text(board, "4 layers  ENIG  3.3V only", W / 2, H - 3.2, layer=pcbnew.B_SilkS)
    # back side: pin names horizontally (mikroBUS standard v2.00, p.12), mikroBUS names only
    for ref, side in (("J1", "L"), ("J2", "R"), ("J3", "L"), ("J4", "R")):
        for p, net, label in rows[ref]:
            x, y = pin_xy(ref, p)
            label = label.split("/")[0]
            # mirrored on the back: left column labels sit to the right of the pin seen from below
            if side == "L":
                add_text(board, label, x + gap, y, layer=pcbnew.B_SilkS, just="right")
            else:
                add_text(board, label, x - gap, y, layer=pcbnew.B_SilkS, just="left")
    for p, net, label in rows["J5"]:
        x, y = pin_xy("J5", p)
        add_text(board, label, x, y - 1.5 if p % 2 == 0 else y + 1.5, layer=pcbnew.B_SilkS)


def strip_silk(fp):
    """Remove the stock silkscreen outline of pin headers (labels replace it; edge columns would overhang)."""
    for item in list(fp.GraphicalItems()):
        if item.GetLayer() == pcbnew.F_SilkS and item.Type() == pcbnew.PCB_SHAPE_T:
            fp.Remove(item)


# --- build -----------------------------------------------------------------------------------------
def build(out_path):
    comps, pins = read_netlist()
    missing = sorted(set(comps) - set(PLACE))
    extra = sorted(set(PLACE) - set(comps))
    if missing or extra:
        raise SystemExit("placement table mismatch: missing %s, unknown %s" % (missing, extra))

    board = pcbnew.CreateEmptyBoard() if hasattr(pcbnew, "CreateEmptyBoard") else pcbnew.BOARD()
    board.SetCopperLayerCount(4)
    board.SetLayerName(pcbnew.In1_Cu, "In1.Cu_GND")
    board.SetLayerName(pcbnew.In2_Cu, "In2.Cu_PWR")
    board.SetLayerType(pcbnew.In1_Cu, pcbnew.LT_POWER)
    board.SetLayerType(pcbnew.In2_Cu, pcbnew.LT_POWER)
    design_rules(board)
    outline(board)

    nets = {}
    for name in sorted(set(pins.values())):
        ni = pcbnew.NETINFO_ITEM(board, name)
        board.Add(ni)
        nets[name] = ni

    for ref, c in sorted(comps.items()):
        nick, fpname = c["footprint"].split(":")
        fp = pcbnew.FootprintLoad(os.path.join(KICAD_FP, nick + ".pretty"), fpname)
        if fp is None:
            raise SystemExit("footprint not found: " + c["footprint"])
        fp.SetFPID(pcbnew.LIB_ID(nick, fpname))
        if fpname in MODEL_SUBST:
            models = fp.Models()             # index access: iterating yields copies
            for i in range(len(models)):
                models[i].m_Filename = "${KICAD9_3DMODEL_DIR}/" + MODEL_SUBST[fpname]
        fp.SetReference(ref)
        fp.SetValue(c["value"])
        for key in ("LCSC", "MPN"):
            if c["props"].get(key):
                fp.SetField(key, c["props"][key])
                fld = fp.GetFieldByName(key)
                fld.SetVisible(False)
                fld.SetLayer(pcbnew.F_Fab)
        fp.SetPath(pcbnew.KIID_PATH("/" + c["uuid"]))
        x, y, rot = PLACE[ref]
        board.Add(fp)
        fp.SetPosition(pt(x, y))
        fp.SetOrientationDegrees(rot)
        r = fp.Reference()
        r.SetLayer(pcbnew.F_Fab)              # no room on the silkscreen: designators on the assembly layer
        r.SetTextSize(pcbnew.VECTOR2I(mm(0.5), mm(0.5)))
        r.SetTextThickness(mm(0.08))
        r.SetPosition(fp.GetPosition())
        fp.Value().SetVisible(False)
        if ref.startswith("J"):               # plated holes only: not assembled, not in BOM / CPL
            fp.SetAttributes(fp.GetAttributes() | pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
            fp.SetBoardOnly(False)
            strip_silk(fp)
        for pad in fp.Pads():
            name = pins.get((ref, pad.GetNumber()))
            if name and name in nets:
                pad.SetNet(nets[name])

    # exposed pad: GND vias (0.3 mm drill) to the inner GND plane
    for dx, dy in ((0, 0), (-1.2, -1.2), (1.2, -1.2), (-1.2, 1.2), (1.2, 1.2)):
        v = pcbnew.PCB_VIA(board)
        v.SetPosition(pt(FPGA_X + dx, FPGA_Y + dy))
        v.SetWidth(mm(0.6))
        v.SetDrill(mm(0.3))
        v.SetNet(nets["GND"])
        board.Add(v)

    # planes: In1 = solid GND, In2 = +3V3 with a +1V2 island under the FPGA reaching the LDO
    full = board_poly(0.0)
    zone(board, "GND", pcbnew.In1_Cu, full, 0, "GND plane")
    zone(board, "+3V3", pcbnew.In2_Cu, full, 0, "3V3 plane")
    zone(board, "+1V2", pcbnew.In2_Cu, ISLAND, 1, "1V2 island")

    silkscreen(board)

    tb = board.GetTitleBlock()
    tb.SetTitle(design.BOARD["title"])
    tb.SetRevision(design.BOARD["rev"])
    tb.SetDate(design.BOARD["date"])
    tb.SetComment(0, "Placement v3 (rev 1.2, 4 layers) for review - not routed")
    tb.SetComment(2, design.licence_notice()[0])
    tb.SetComment(3, design.licence_notice()[1])
    pcbnew.SaveBoard(out_path, board)
    fill_zones(out_path)
    gen_pro.main()          # pcbnew.SaveBoard rewrites the .kicad_pro with default rules: restore ours last


def fill_zones(path):
    """Reload (so the board has its project and connectivity), fill the zones, save."""
    b = pcbnew.LoadBoard(path)
    b.BuildConnectivity()
    pcbnew.ZONE_FILLER(b).Fill(b.Zones())
    pcbnew.SaveBoard(path, b)


if __name__ == "__main__":
    out = os.path.join(ROOT, PROJECT + ".kicad_pcb")
    if os.path.exists(out) and "--force" not in sys.argv:
        b = pcbnew.LoadBoard(out)
        if len(b.GetTracks()) > 5:
            raise SystemExit("%s already has tracks: refusing to overwrite (use --force)" % out)
    build(out)
    print("written", out)
