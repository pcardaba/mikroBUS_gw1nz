"""Board pin database (generated from tools/design.py by tools/gen_cst.py)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

BOARD_JSON = Path(__file__).with_name("board") / "mikroBUS_gw1nz.json"


@dataclass(frozen=True)
class Pin:
    name: str               # board name: CLK, RESET, SCK, ..., IOT10A
    group: str              # board, mikroBUS, header
    fpga_pin: int           # QN48 package pin
    io: str                 # Gowin I/O name (IOR7A)
    gowin: str              # full Gowin pin name (IOR7A/GCLKT_3/SSPI_CS_N)
    bank: int
    net: str
    connector: str | None   # J1..J4
    conn_pin: int | None
    silk: str | None
    default_pull: str
    direction: str          # "in" (board drives it) or "inout"
    notes: tuple = field(default_factory=tuple)
    aliases: tuple = field(default_factory=tuple)

    @property
    def where(self) -> str:
        if self.connector:
            return "%s.%d" % (self.connector, self.conn_pin)
        return {"CLK": "oscillator X1", "RESET": "button SW1"}.get(self.name, "on board")


class Board:
    def __init__(self, path: Path = BOARD_JSON):
        data = json.loads(Path(path).read_text())
        self.data = data
        self.device = data["device"]
        self.family = data["family"]
        self.io_type = data["io_type"]
        self.clock_mhz = data["clock"]["mhz"]
        self.nextpnr_vopt = list(data["nextpnr_vopt"])
        self.pack_options = list(data["pack_options"])
        self.pins = [Pin(**dict(p, notes=tuple(p["notes"]), aliases=tuple(p["aliases"]))) for p in data["pins"]]
        self._lookup = {}
        for p in self.pins:
            for key in (p.name,) + p.aliases:
                self._lookup[key.upper()] = p

    def pin(self, ref) -> Pin:
        """Resolve a board pin from its board name (SCK), Gowin I/O name (IOR7A), connector position
        (J1.4), package pin number (27) or net name (MB_SCK); case-insensitive."""
        key = str(ref).strip().upper()
        if key in self._lookup:
            return self._lookup[key]
        raise KeyError("unknown board pin %r. Use a name from `mkbus_gw1nz pins` (e.g. SCK, IOT10A, J4.1, CLK)" % ref)
