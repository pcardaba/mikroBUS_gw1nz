"""Check the schematic netlist against design.PARTS (every pin, every net).

Usage: python3 tools/check_net.py [netlist.net]   (default: exports one with kicad-cli first)
Nets are compared as sets of pins: an unlabelled internal node may keep KiCad's automatic name,
a labelled net must carry the design name.  Exit code 1 on any mismatch.
"""
import os
import subprocess
import sys
import tempfile
from sexpr import parse, find, findall
import design

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def netlist(path=None):
    if path is None:
        path = os.path.join(tempfile.mkdtemp(), "mikroBUS_gw1nz.net")
        subprocess.run(["kicad-cli", "sch", "export", "netlist", "-o", path,
                        os.path.join(ROOT, "mikroBUS_gw1nz.kicad_sch")], check=True, capture_output=True)
    t = parse(open(path).read())
    got = {}
    for net in findall(find(t, "nets"), "net"):
        name = find(net, "name")[1].lstrip("/")
        for node in findall(net, "node"):
            got[(find(node, "ref")[1], find(node, "pin")[1])] = name
    return got


def auto_named(name):
    return name is None or name.startswith(("Net-(", "unconnected-"))


def main():
    got = netlist(sys.argv[1] if len(sys.argv) > 1 else None)
    bad = 0
    nets = {}      # design net -> [(ref, pin)]
    for ref, (_, pins, _) in design.PARTS.items():
        for pin, net in pins.items():
            g = got.get((ref, pin))
            if net is None:
                if not (g is None or g.startswith("unconnected-")):
                    bad += 1
                    print("MISMATCH %s pin %s: design not connected, schematic %r" % (ref, pin, g))
            else:
                nets.setdefault(net, []).append((ref, pin))
    # each design net must be exactly one schematic net (same pins, nothing extra); a schematic net
    # without a label (auto-named Net-(...)) is accepted for an internal node, any other name must match
    by_sch = {}
    for k, name in got.items():
        if k[0] in design.PARTS:
            by_sch.setdefault(name, set()).add(k)
    for net, nodes in sorted(nets.items()):
        names = {got.get(k) for k in nodes}
        if len(names) != 1 or None in names:
            bad += 1
            print("SPLIT NET %s: schematic nets %s" % (net, sorted(str(n) for n in names)))
            continue
        name = names.pop()
        if by_sch[name] != set(nodes):
            bad += 1
            print("SHORT %s: schematic net %s also has %s" % (net, name, sorted(by_sch[name] - set(nodes))))
        if name != net and not auto_named(name):
            bad += 1
            print("NAME %s: schematic calls it %s" % (net, name))
        if len(nodes) < 2:
            bad += 1
            print("SINGLE-PIN NET", net, nodes)
    extra = [k for k in got if k[0] not in design.PARTS and not k[0].startswith("#")]
    for k in extra:
        bad += 1
        print("EXTRA", k, got[k])
    print("%d parts, %d nets, %d mismatches" % (len(design.PARTS), len(nets), bad))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
