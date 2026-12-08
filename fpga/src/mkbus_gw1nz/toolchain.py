"""Locate (and optionally download) the FPGA tools.

Two providers give the synthesis / place-and-route / pack tools.  Each one is used as a whole set,
because the nextpnr chip database and the Apicula packer must come from the same release:

* "yowasp" (core, always installed): Yosys and nextpnr compiled to WebAssembly (YoWASP, pip
  packages) + Apicula.  Same on every OS, versions pinned in pyproject.toml.
* "oss-cad-suite" (optional, `mkbus_gw1nz setup --full`): a pinned dated release of YosysHQ's OSS
  CAD Suite, native binaries, which also brings openFPGALoader, Icarus Verilog and GTKWave.

Auxiliary programs (openFPGALoader, iverilog, vvp, gtkwave) are searched in the OSS CAD Suite first,
then on the PATH.  Nothing is redistributed in the repository: everything is downloaded from the
upstream projects at install time (see fpga/THIRD_PARTY.md).

A Toolchain also carries the build flow: "oss" (the tools above) or "gowin" (Gowin EDA, installed by
the user: see gowin.py).  With the Gowin flow the open-source tools still do everything but the build:
live source check, schematic, simulation, programming.
"""
from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.error
import urllib.request
from pathlib import Path

FPGA_ROOT = Path(__file__).resolve().parents[2]          # <repo>/fpga
IS_WINDOWS = os.name == "nt"
EXE = ".exe" if IS_WINDOWS else ""

# OSS CAD Suite release used by `setup --full` (asset name -> SHA-256 from the GitHub release).
OSS_CAD_DATE = "2026-12-05"
OSS_CAD_SHA256 = {
    "darwin-arm64": "a737b8a57a69ee6d8950c7b30cb26106344957a244cc8d9a5c3ba15ffa60a064",
    "darwin-x64": "289bd77de9082611333e7cb4ef0e95c4853bb7fe31c0771164fe61d3dd8e5235",
    "linux-arm64": "02d4784b676004e758aaa5c414504b92595791c421423705af8523739c2f15b7",
    "linux-x64": "bc0bbaf0e1f11566ed19c17e8410f9594607fb75b3392c6cbe477195cc59056a",
    "windows-x64": "cfc161726b973a015e95975cac80e14fb82b73d6b03adda3595ea15ea51068dc",
}
OSS_CAD_URL = "https://github.com/YosysHQ/oss-cad-suite-build/releases/download/{date}/oss-cad-suite-{plat}-{nodash}.tgz"


class ToolError(Exception):
    pass


def tools_dir() -> Path:
    return Path(os.environ.get("MKBUS_TOOLS_DIR", FPGA_ROOT / ".tools"))


def oss_cad_root() -> Path | None:
    root = tools_dir() / "oss-cad-suite"
    return root if (root / "bin").is_dir() else None


def scripts_dir() -> Path:
    """Directory of the console scripts of the running Python environment (venv bin/ or Scripts/)."""
    return Path(sys.executable).parent


class Toolchain:
    """Commands for the synthesis / place-and-route / pack tools of one provider."""

    def __init__(self, provider: str | None = None, flow: str | None = None, gowin_setup: str | None = None,
                 sim_models: str | None = None):
        """flow / gowin_setup / sim_models: None = the user's settings (environment variables first)."""
        provider = provider or os.environ.get("MKBUS_TOOLCHAIN") or ("oss-cad-suite" if _oss_complete() else "yowasp")
        if provider not in ("yowasp", "oss-cad-suite"):
            raise ToolError("unknown toolchain provider %r (yowasp or oss-cad-suite)" % provider)
        if provider == "oss-cad-suite" and not oss_cad_root():
            raise ToolError("OSS CAD Suite is not installed: run `mkbus_gw1nz setup --full`")
        self.provider = provider
        self.oss = oss_cad_root()
        from . import gowin
        if flow is None:
            flow = gowin.configured_flow()
        if flow not in gowin.FLOWS:
            raise ToolError("unknown flow %r (oss or gowin)" % flow)
        self.flow = flow
        self.gowin_setup = gowin_setup
        if sim_models is None:
            sim_models = gowin.configured_sim_models()
        if sim_models not in gowin.SIM_MODELS:
            raise ToolError("unknown simulation models %r (auto, yosys or gowin)" % sim_models)
        self.sim_models = sim_models

    def gowin(self):
        """The Gowin EDA tools (gowin.Gowin); ToolError when they are not set up."""
        from . import gowin
        return gowin.locate(self.gowin_setup)

    # -- environment -----------------------------------------------------------------------------
    def env(self) -> dict:
        env = dict(os.environ)
        if self.oss:
            # Windows needs bin/ and lib/ on the PATH for the DLLs; on Linux/macOS the bin/ entries
            # are wrappers that set up their own libraries.
            extra = [str(self.oss / "bin"), str(self.oss / "lib")]
            env["PATH"] = os.pathsep.join(extra + [env.get("PATH", "")])
        return env

    # -- core tools ------------------------------------------------------------------------------
    def yosys(self) -> list[str]:
        if self.provider == "yowasp":
            return [_script("yowasp-yosys")]
        return [_oss_bin(self.oss, "yosys")]

    def nextpnr(self) -> list[str]:
        if self.provider == "yowasp":
            return [_script("yowasp-nextpnr-himbaechel-gowin")]
        return [_oss_bin(self.oss, "nextpnr-himbaechel")]

    def gowin_pack(self) -> list[str]:
        if self.provider == "yowasp":
            return [sys.executable, "-m", "apycula.gowin_pack"]
        return [_oss_bin(self.oss, "gowin_pack")]

    def gowin_pll(self) -> list[str]:
        if self.provider == "yowasp":
            return [sys.executable, "-m", "apycula.gowin_pll"]
        return [_oss_bin(self.oss, "gowin_pll")]

    def yosys_share(self) -> Path | None:
        """Yosys data directory (simulation models of the Gowin primitives live in gowin/)."""
        if self.provider == "yowasp":
            try:
                import yowasp_yosys
            except ImportError:
                return None
            share = Path(yowasp_yosys.__file__).parent / "share"
        else:
            share = self.oss / "share" / "yosys"
        return share if share.is_dir() else None

    # -- auxiliary programs ----------------------------------------------------------------------
    def find(self, name: str) -> str | None:
        """openFPGALoader, iverilog, vvp, gtkwave...: OSS CAD Suite first, then PATH."""
        if self.oss:
            for d in ("bin", "lib"):
                p = self.oss / d / (name + EXE)
                if p.exists():
                    return str(p)
        return shutil.which(name)

    def versions(self) -> dict:
        """Tool -> version string (or an error text)."""
        out = {}
        out["yosys"] = _first_line(self.yosys() + ["-V"], self.env())
        out["nextpnr"] = _first_line(self.nextpnr() + ["--version"], self.env())
        if self.provider == "yowasp":
            out["apicula"] = _pkg_version("apycula")
        else:
            out["apicula"] = "from OSS CAD Suite %s" % OSS_CAD_DATE
        return out


def _oss_complete() -> bool:
    """OSS CAD Suite installed with the three core tools where expected (else: use YoWASP)."""
    root = oss_cad_root()
    if not root:
        return False
    try:
        for tool in ("yosys", "nextpnr-himbaechel", "gowin_pack"):
            _oss_bin(root, tool)
    except ToolError:
        return False
    return True


def _script(name: str) -> str:
    p = scripts_dir() / (name + EXE)
    if p.exists():
        return str(p)
    found = shutil.which(name)
    if found:
        return found
    raise ToolError("%s not found: install the core tools with `python fpga/install.py`" % name)


def _oss_bin(root: Path, name: str) -> str:
    for cand in (root / "bin" / (name + EXE), root / "bin" / name):
        if cand.exists():
            return str(cand)
    raise ToolError("%s not found in %s" % (name, root))


def _pkg_version(name: str) -> str:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return "not installed"


def _first_line(cmd: list[str], env: dict) -> str:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        return "error: %s" % e
    lines = [l for l in (r.stdout + r.stderr).splitlines() if l.strip() and not l.startswith("Preparing to run")]
    return lines[0].strip() if lines else "(no output, exit %d)" % r.returncode


# ---------------------------------------------------------------------------------------------
# OSS CAD Suite download

def oss_cad_platform() -> str:
    machine = platform.machine().lower()
    arch = "arm64" if machine in ("arm64", "aarch64") else "x64"
    if IS_WINDOWS:
        if arch != "x64":
            raise ToolError("OSS CAD Suite is only built for x64 Windows")
        return "windows-x64"
    if sys.platform == "darwin":
        return "darwin-" + arch
    return "linux-" + arch


def oss_cad_url(plat: str | None = None) -> str:
    plat = plat or oss_cad_platform()
    return OSS_CAD_URL.format(date=OSS_CAD_DATE, plat=plat, nodash=OSS_CAD_DATE.replace("-", ""))


def oss_cad_archive(plat: str | None = None) -> Path:
    """Where `setup --full` looks for the archive before downloading it."""
    return tools_dir() / oss_cad_url(plat).rsplit("/", 1)[1]


def _sha256_file(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            sha.update(chunk)
    return sha.hexdigest()


def _download_oss_cad(url: str, archive: Path, plat: str, log) -> None:
    log("downloading %s" % url)
    sha = hashlib.sha256()
    try:
        with urllib.request.urlopen(url, timeout=60) as r, open(archive, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            last = -1
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                sha.update(chunk)
                done += len(chunk)
                pct = done * 100 // total if total else -1
                if pct != last and pct % 10 == 0:
                    log("  %3d %%  (%d MB)" % (pct, done >> 20))
                    last = pct
    except (OSError, urllib.error.URLError) as e:
        archive.unlink(missing_ok=True)
        raise ToolError("download failed (%s).  Check the network (behind a proxy: set HTTPS_PROXY) and run "
                        "the command again, or download the file yourself (browser, curl) and save it as\n"
                        "  %s\nthe next run then uses it instead of downloading:\n  %s" % (e, archive, url))
    if sha.hexdigest() != OSS_CAD_SHA256[plat]:
        archive.unlink()
        raise ToolError("checksum mismatch for %s: download corrupted or release changed" % archive.name)


def install_oss_cad(force: bool = False, log=print) -> Path:
    plat = oss_cad_platform()
    dest = tools_dir()
    root = dest / "oss-cad-suite"
    stamp = root / ".mkbus_release"
    if root.exists() and not force:
        if stamp.exists() and stamp.read_text().strip() == OSS_CAD_DATE:
            log("OSS CAD Suite %s already installed in %s" % (OSS_CAD_DATE, root))
            return root
        log("replacing the OSS CAD Suite in %s with release %s" % (root, OSS_CAD_DATE))
    url = oss_cad_url(plat)
    dest.mkdir(parents=True, exist_ok=True)
    archive = oss_cad_archive(plat)
    if archive.is_file():
        # Archive placed there by hand (e.g. downloaded with curl behind a proxy): no download,
        # but the same checksum.  A wrong file is left alone so the user sees what to replace.
        log("using %s (already present: no download)" % archive)
        digest = _sha256_file(archive)
        if digest != OSS_CAD_SHA256[plat]:
            raise ToolError("checksum mismatch for %s (SHA-256 %s, expected %s): incomplete or wrong file; "
                            "delete it and download it again from %s" % (archive, digest, OSS_CAD_SHA256[plat], url))
    else:
        _download_oss_cad(url, archive, plat, log)
    log("checksum OK, extracting (this takes a while)...")
    if root.exists():
        shutil.rmtree(root)
    with tarfile.open(archive) as tar:
        _safe_extract(tar, dest)
    archive.unlink()
    if not (root / "bin").is_dir():
        raise ToolError("unexpected archive layout: %s/bin missing" % root)
    stamp.write_text(OSS_CAD_DATE + "\n")
    log("OSS CAD Suite %s installed in %s" % (OSS_CAD_DATE, root))
    return root


# ---------------------------------------------------------------------------------------------
# Browser libraries for the cockpit's schematic view (downloaded like the tools, never stored in git)

WEB_LIBS = [
    dict(name="netlistsvg", version="1.0.2", licence="MIT",
         url="https://registry.npmjs.org/netlistsvg/-/netlistsvg-1.0.2.tgz",
         integrity="sha512-g6E7Q58HLevr+ls7FZTMf1xT3iXXxUVD+s7I4ijGKH+bhaobjnZbzKAi+Ex1AlNWK7fzujz3x4V3xMKOGiWfQw==",
         files={"package/built/netlistsvg.bundle.js": "netlistsvg.bundle.js", "package/LICENSE": "netlistsvg.LICENSE"}),
    dict(name="elkjs", version="0.12.2", licence="EPL-2.0 OR GPL-3.0-or-later",
         url="https://registry.npmjs.org/elkjs/-/elkjs-0.12.2.tgz",
         integrity="sha512-YC42gyUwsOeKWB/EVTr1abEnNhDEoz+qeLshCBufNW0qrJPcxk+/s1lih4Sbke4BOgjficJGvJ2D9jL/QTC/ew==",
         files={"package/lib/elk.bundled.js": "elk.bundled.js", "package/LICENSE.md": "elkjs.LICENSE.md"}),
]


def web_libs_dir() -> Path:
    return tools_dir() / "web"


def web_libs_ok() -> bool:
    d = web_libs_dir()
    return all((d / out).is_file() for lib in WEB_LIBS for out in lib["files"].values())


def install_web_libs(force: bool = False, log=print) -> Path:
    """netlistsvg + elkjs (schematic drawing in the browser): about 2.8 MB, checked with npm's SHA-512."""
    import base64
    import io
    d = web_libs_dir()
    if web_libs_ok() and not force:
        return d
    d.mkdir(parents=True, exist_ok=True)
    for lib in WEB_LIBS:
        log("downloading %s %s (%s)" % (lib["name"], lib["version"], lib["licence"]))
        try:
            with urllib.request.urlopen(lib["url"], timeout=60) as r:
                data = r.read()
        except (OSError, urllib.error.URLError) as e:
            raise ToolError("download of %s failed (%s)" % (lib["name"], e))
        algo, b64 = lib["integrity"].split("-", 1)
        if base64.b64encode(hashlib.new(algo, data).digest()).decode() != b64:
            raise ToolError("integrity check failed for %s: download corrupted or package changed" % lib["name"])
        with tarfile.open(fileobj=io.BytesIO(data)) as tar:
            for member, out in lib["files"].items():
                try:
                    f = tar.extractfile(member)
                except KeyError:
                    f = None
                if f is None:
                    raise ToolError("%s: %s missing from the package" % (lib["name"], member))
                (d / out).write_bytes(f.read())
    log("schematic viewer libraries installed in %s" % d)
    return d


def _safe_extract(tar: tarfile.TarFile, dest: Path) -> None:
    if hasattr(tarfile, "data_filter"):                   # Python >= 3.12 (and security backports)
        tar.extractall(dest, filter="tar")
        return
    base = dest.resolve()
    for m in tar.getmembers():
        target = (dest / m.name).resolve()
        if base != target and base not in target.parents:
            raise ToolError("unsafe path in archive: %s" % m.name)
    tar.extractall(dest)
