#!/usr/bin/env python3
"""One-step installer of the mkbus_gw1nz FPGA tools (Linux, Windows, macOS).

    python3 fpga/install.py            core tools: Yosys, nextpnr, Apicula (Python packages, ~400 MB)
    python3 fpga/install.py --full     + OSS CAD Suite: openFPGALoader, Icarus Verilog, GTKWave,
                                         native tools (download 0.6-0.75 GB, 2.5 GB on disk)

Everything goes into fpga/.venv and fpga/.tools (ignored by git); nothing is installed system-wide
and no administrator rights are needed.  Remove those two folders to uninstall.
Requires Python >= 3.10 (on Debian/Ubuntu also the python3-venv package).
"""
import argparse
import os
import subprocess
import sys
import venv
from pathlib import Path

HERE = Path(__file__).resolve().parent


def run(cmd, **kw):
    print("$ " + " ".join(str(c) for c in cmd), flush=True)
    r = subprocess.run([str(c) for c in cmd], **kw)
    if r.returncode:
        sys.exit("install.py: command failed (exit %d)" % r.returncode)


def main():
    if sys.version_info < (3, 10):
        sys.exit("Python >= 3.10 is required (this is %s)" % sys.version.split()[0])
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--full", action="store_true", help="also download the OSS CAD Suite (programmer, simulator, viewers)")
    ap.add_argument("--venv", default=str(HERE / ".venv"), help="virtual environment folder (default fpga/.venv)")
    args = ap.parse_args()

    env_dir = Path(args.venv)
    py = env_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not py.exists():
        print("creating the Python virtual environment %s" % env_dir, flush=True)
        try:
            venv.EnvBuilder(with_pip=True).create(env_dir)
        except Exception as e:                      # Debian/Ubuntu without python3-venv
            sys.exit("cannot create the virtual environment (%s).\n"
                     "Debian/Ubuntu: sudo apt install python3-venv, then run this again." % e)
    run([py, "-m", "pip", "install", "--quiet", "--upgrade", "pip"])
    run([py, "-m", "pip", "install", "--quiet", "--editable", HERE])
    run([py, "-m", "mkbus_gw1nz", "setup"] + (["--full"] if args.full else []))

    print("\nDone.")
    if env_dir.resolve() == (HERE / ".venv").resolve():
        launcher = HERE / ("mkbus_gw1nz.cmd" if os.name == "nt" else "mkbus_gw1nz")
        print("Run the tools with:\n  %s <command>      (e.g. %s new my_blinky)\nor activate the environment first:" % (launcher, launcher))
    else:
        print("Activate the environment first:")
    print("  %s" % (env_dir / "Scripts" / "activate" if os.name == "nt" else "source %s" % (env_dir / "bin" / "activate")))
    print("  mkbus_gw1nz -h")


if __name__ == "__main__":
    main()
