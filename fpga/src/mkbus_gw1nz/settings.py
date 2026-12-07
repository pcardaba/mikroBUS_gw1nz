"""User settings, shared by the cockpit and the command line (one JSON file per user).

    recent   projects opened in the cockpit
    editor   editor chosen on the Setup page
    flow     "oss" (Yosys / nextpnr / Apicula) or "gowin" (Gowin EDA command-line tools)
    gowin    {"setup": script to source (or installation folder) that gives access to Gowin EDA}

MKBUS_SETTINGS=<file> uses another file (the tests do, so that they never touch the user's settings).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def settings_path() -> Path:
    if os.environ.get("MKBUS_SETTINGS"):
        return Path(os.environ["MKBUS_SETTINGS"])
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home()))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "mkbus_gw1nz" / "settings.json"


def load() -> dict:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save(s: dict) -> None:
    path = settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(s, indent=1), encoding="utf-8")
    except OSError:
        pass
