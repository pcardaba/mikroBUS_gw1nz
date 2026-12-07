"""JTAG adapters: any cable supported by openFPGALoader, with automatic detection.

The board's JTAG header J5 follows the Gowin download cable pinout, but any adapter works with
flying wires.  project.toml can name the openFPGALoader cable ([program] cable = "ft2232") or
leave "auto": the adapter plugged in is then recognised from its USB ID.
"""
from __future__ import annotations

import re
import subprocess
import sys
from dataclasses import dataclass

from .toolchain import IS_WINDOWS, Toolchain, ToolError

AUTO = "auto"

# USB IDs shared by several openFPGALoader cables: the generic name is the best default
# (FTDI chips: JTAG on the first interface; choose e.g. ft2232_b by hand for the second one).
PREFERRED = {
    (0x0403, 0x6010): "ft2232",
    (0x0403, 0x6011): "ft4232",
    (0x0403, 0x6014): "ft232",
    (0x0403, 0x6001): "ft232RL",
    (0x0403, 0x6015): "ft231X",
    (0x0403, 0x6043): "ft4232hp",
}

# A few adapters people are likely to use with this board (shown first in the cockpit).
COMMON = ["ch347_jtag", "gwu2x", "ft2232", "ft232", "ft4232", "tigard", "dirtyJtag", "cmsisdap",
          "jlink", "digilent_hs2", "usb-blaster"]


@dataclass
class Adapter:
    vid: int
    pid: int
    probe: str = ""          # openFPGALoader's probe type / cable name
    manufacturer: str = ""
    serial: str = ""
    product: str = ""
    accessible: bool = True  # False: seen on USB but cannot be opened (permissions / driver)

    @property
    def usb_id(self) -> str:
        return "%04x:%04x" % (self.vid, self.pid)

    def cable(self, cables: dict | None = None) -> str:
        if (self.vid, self.pid) in PREFERRED:
            return PREFERRED[(self.vid, self.pid)]
        for name, ids in (cables or {}).items():
            if ids == (self.vid, self.pid):
                return name
        return self.probe

    def describe(self) -> str:
        what = " ".join(x for x in (self.manufacturer, self.product) if x and x != "none") or self.probe
        return "%s  %s%s" % (self.usb_id, what, "" if self.accessible else "  (no access: permissions / driver)")


def _run(tc: Toolchain, args: list[str]) -> str:
    from .flow import loader
    try:
        r = subprocess.run([loader(tc)] + args, capture_output=True, text=True, env=tc.env(), timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ToolError("openFPGALoader failed: %s" % e)
    return r.stdout + r.stderr


_CABLE_RE = re.compile(r"^(\S+?)\s*0x([0-9a-fA-F]{4}):(?:0x)?([0-9a-fA-F]{4})\s*$")


def list_cables(tc: Toolchain) -> dict:
    """{cable name: (vid, pid)} of every cable openFPGALoader supports."""
    out = {}
    for line in _run(tc, ["--list-cables"]).splitlines():
        m = _CABLE_RE.match(line.strip())
        if m and m.group(1) != "cable":
            out[m.group(1)] = (int(m.group(2), 16), int(m.group(3), 16))
    return out


_ROW_RE = re.compile(r"^\s*\d+\s+\d+\s+0x([0-9a-fA-F]{4}):0x([0-9a-fA-F]{4})\s+(\S+)\s*(.*)$")
_NOACCESS_RE = re.compile(r"can.t open device with vid:[vp]id = 0x([0-9a-fA-F]{4}):0x([0-9a-fA-F]{4})")


def parse_scan(text: str) -> list[Adapter]:
    found = []
    for line in text.splitlines():
        m = _ROW_RE.match(line)
        if m:
            rest = m.group(4).split(None, 2)
            rest += [""] * (3 - len(rest))
            found.append(Adapter(int(m.group(1), 16), int(m.group(2), 16), m.group(3), rest[0], rest[1], rest[2]))
            continue
        m = _NOACCESS_RE.search(line)
        if m:
            found.append(Adapter(int(m.group(1), 16), int(m.group(2), 16), accessible=False))
    return found


def scan(tc: Toolchain) -> list[Adapter]:
    """JTAG adapters plugged in (as recognised by openFPGALoader)."""
    return parse_scan(_run(tc, ["--scan-usb"]))


def access_hint(adapter: Adapter | None = None) -> str:
    usb = adapter.usb_id if adapter else "<vid:pid>"
    if IS_WINDOWS:
        return ("Windows: install the WinUSB driver once with Zadig (https://zadig.akeo.ie) on the adapter's "
                "JTAG interface (USB ID %s; for FTDI adapters interface 0)." % usb.upper().replace(":", " "))
    if sys.platform.startswith("linux"):
        return "Linux: allow USB access once with the rule printed by `mkbus_gw1nz udev %s`." % usb
    return "Check that no other program (vendor tool, serial terminal) holds the adapter."


def resolve(tc: Toolchain, cable: str | None) -> str:
    """Cable name to give openFPGALoader: the configured one, or the detected adapter for "auto"."""
    if cable and cable != AUTO:
        return cable
    found = scan(tc)
    if not found:
        raise ToolError("no JTAG adapter found. Plug it in, or name its openFPGALoader cable with "
                        "--cable / [program] cable in project.toml (list: `mkbus_gw1nz cables --all`)")
    blocked = [a for a in found if not a.accessible]
    usable = [a for a in found if a.accessible]
    if not usable:
        raise ToolError("adapter %s found but it cannot be opened. %s" % (blocked[0].usb_id, access_hint(blocked[0])))
    known = list_cables(tc)
    names = sorted({a.cable(known) for a in usable})
    if len(names) > 1:
        raise ToolError("several JTAG adapters found (%s): choose one with --cable or [program] cable"
                        % ", ".join(names))
    return names[0]


def udev_rules(ids: list[str]) -> str:
    lines = ["# mkbus_gw1nz: USB access to JTAG adapters for openFPGALoader"]
    for i in ids:
        vid, pid = i.lower().split(":")
        lines.append('SUBSYSTEM=="usb", ATTRS{idVendor}=="%s", ATTRS{idProduct}=="%s", MODE="0660", '
                     'GROUP="plugdev", TAG+="uaccess"' % (vid, pid))
    return "\n".join(lines) + "\n"
