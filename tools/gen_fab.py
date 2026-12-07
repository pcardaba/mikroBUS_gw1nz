"""JLCPCB fabrication and assembly files from mikroBUS_gw1nz.kicad_pcb.

    python3 tools/gen_fab.py

Writes production/ (not versioned):
  gerbers/                          Gerber RS-274X (Protel extensions) + Excellon drill, as JLCPCB asks for KiCad
  mikroBUS_gw1nz_gerbers.zip          the same, zipped: upload this for the PCB
  mikroBUS_gw1nz_bom.csv              Comment, Designator, Footprint, LCSC Part #  (SMT parts only)
  mikroBUS_gw1nz_cpl.csv              Designator, Mid X, Mid Y, Layer, Rotation
The pin headers J1-J6 carry "exclude from BOM / position files": they are not assembled.

Rotations: KiCad and the JLCPCB placement viewer use different zero orientations for some packages; ROT holds
the usual corrections (added to the KiCad angle).  Always confirm IC / LED orientation in the JLCPCB preview.
"""
import csv
import os
import re
import shutil
import subprocess
import zipfile

import pcbnew

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
NAME = "mikroBUS_gw1nz"
PCB = os.path.join(ROOT, NAME + ".kicad_pcb")
OUT = os.path.join(ROOT, "production")
GERB = os.path.join(OUT, "gerbers")
LAYERS = "F.Cu,In1.Cu,In2.Cu,B.Cu,F.Paste,B.Paste,F.SilkS,B.SilkS,F.Mask,B.Mask,Edge.Cuts"
# footprint name pattern -> degrees added for JLCPCB.  Checked per part against the JLCPCB (EasyEDA) footprint with
# easyeda2kicad: C8545 / C2864597 have pin 1 bottom-right ("-BR") -> +180; the FPGA C5799569 is
# "VQFN-48_..._-TL" (pin 1 top-left, same as KiCad) -> no correction (the generic "QFN +270" table entry was wrong here).
ROT = [(r"^SOT-23", 180)]


def run(*cmd):
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit("%s\n%s%s" % (" ".join(cmd), r.stdout, r.stderr))


def natural(ref):
    m = re.match(r"([A-Za-z]+)(\d+)", ref)
    return (m.group(1), int(m.group(2)))


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(GERB)
    run("kicad-cli", "pcb", "export", "gerbers", "-o", GERB + "/", "--layers", LAYERS, "--no-x2", "--no-netlist",
        "--subtract-soldermask", PCB)
    run("kicad-cli", "pcb", "export", "drill", "-o", GERB + "/", "--format", "excellon", "--excellon-units", "mm",
        "--excellon-zeros-format", "decimal", "--excellon-oval-format", "alternate", "--excellon-separate-th", PCB)
    for f in os.listdir(GERB):
        if f.endswith(".gbrjob"):
            os.remove(os.path.join(GERB, f))
    with zipfile.ZipFile(os.path.join(OUT, NAME + "_gerbers.zip"), "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(os.listdir(GERB)):
            z.write(os.path.join(GERB, f), f)

    board = pcbnew.LoadBoard(PCB)
    parts = []
    for fp in board.GetFootprints():
        if fp.GetAttributes() & (pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_EXCLUDE_FROM_POS_FILES) or fp.IsDNP():
            continue
        lcsc = fp.GetFieldByName("LCSC").GetText() if fp.HasFieldByName("LCSC") else ""
        if not lcsc:
            raise SystemExit("no LCSC part number on " + fp.GetReference())
        name = str(fp.GetFPID().GetLibItemName())
        rot = fp.GetOrientationDegrees() + sum(d for pat, d in ROT if re.match(pat, name))
        pos = fp.GetPosition()
        parts.append(dict(ref=fp.GetReference(), value=fp.GetValue(), fp=name, lcsc=lcsc,
                          x=pcbnew.ToMM(pos.x), y=-pcbnew.ToMM(pos.y), rot=rot % 360,
                          layer="Bottom" if fp.GetLayer() == pcbnew.B_Cu else "Top"))
    parts.sort(key=lambda p: natural(p["ref"]))

    groups = {}
    for p in parts:
        groups.setdefault((p["value"], p["fp"], p["lcsc"]), []).append(p["ref"])
    with open(os.path.join(OUT, NAME + "_bom.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Comment", "Designator", "Footprint", "LCSC Part #"])
        for (value, name, lcsc), refs in sorted(groups.items(), key=lambda g: natural(g[1][0])):
            w.writerow([value, ",".join(refs), name, lcsc])
    with open(os.path.join(OUT, NAME + "_cpl.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Designator", "Mid X", "Mid Y", "Layer", "Rotation"])
        for p in parts:
            w.writerow([p["ref"], "%.4fmm" % p["x"], "%.4fmm" % p["y"], p["layer"], "%g" % p["rot"]])
    print("%d parts, %d BOM lines -> %s" % (len(parts), len(groups), OUT))


if __name__ == "__main__":
    main()
