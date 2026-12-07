"""Open source files in a text editor (the cockpit's "Open" buttons).

The user can pick an editor in the cockpit (Setup page; stored in the user settings).  Otherwise
("automatic") the choice is, in order:
  1. $EDITOR (the user's choice).  Terminal editors (vim, nano, ...) are started in a terminal window,
     since the cockpit has no terminal of its own.
  2. Visual Studio Code (`code`), if installed.
  3. A text editor of the system: Windows Notepad++ then Notepad; macOS TextEdit (`open -t`);
     Linux the first graphical editor found (GNOME Text Editor, gedit, Kate, KWrite, Mousepad, Xed,
     Pluma, FeatherPad, Geany), else nano / vi in a terminal window.
The system's default application (xdg-open) is not used: Verilog files often have no default text
application, and the desktop then picks an office program.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = os.name == "nt"

TERMINAL_EDITORS = {"vi", "vim", "nvim", "nano", "pico", "micro", "joe", "jed", "ne", "mg", "hx", "helix",
                    "kak", "emacs-nox", "ed", "mcedit", "tilde"}
LINUX_GUI_EDITORS = ["gnome-text-editor", "gedit", "kate", "kwrite", "mousepad", "xed", "pluma",
                     "featherpad", "geany"]
TERMINALS = [("x-terminal-emulator", ["-e"]), ("gnome-terminal", ["--"]), ("konsole", ["-e"]),
             ("xfce4-terminal", ["-x"]), ("mate-terminal", ["-x"]), ("lxterminal", ["-e"]),
             ("kitty", []), ("alacritty", ["-e"]), ("xterm", ["-e"])]


LABELS = {"gnome-text-editor": "GNOME Text Editor", "gedit": "gedit", "kate": "Kate", "kwrite": "KWrite",
          "mousepad": "Mousepad", "xed": "Xed", "pluma": "Pluma", "featherpad": "FeatherPad", "geany": "Geany"}

# Editors offered in the cockpit's list when installed: (command, label, terminal editor?)
KNOWN = [("code", "Visual Studio Code", False), ("codium", "VSCodium", False), ("subl", "Sublime Text", False),
         ("zed", "Zed", False), ("gvim", "gVim", False), ("emacs", "Emacs", False)] + \
        [(n, LABELS.get(n, n), False) for n in LINUX_GUI_EDITORS] + \
        [("nano", "nano", True), ("micro", "micro", True), ("vim", "Vim", True), ("nvim", "Neovim", True)]


class EditorError(Exception):
    pass


def _is_terminal_editor(argv: list[str]) -> bool:
    name = Path(argv[0]).name.lower()
    if name.endswith(".exe"):
        name = name[:-4]
    if name == "emacs":
        return "-nw" in argv or "--no-window-system" in argv
    return name in TERMINAL_EDITORS


def _in_terminal(argv: list[str]) -> list[str] | None:
    if IS_WINDOWS:
        return ["cmd", "/c", "start", "", "cmd", "/c"] + argv
    if sys.platform == "darwin":
        return None                                    # no simple portable way: use a GUI editor instead
    for term, flag in TERMINALS:
        exe = shutil.which(term)
        if exe:
            return [exe] + flag + argv
    return None


def _wrap_windows(argv: list[str]) -> list[str]:
    """Batch files (code.cmd) need cmd.exe on Windows."""
    if IS_WINDOWS and argv[0].lower().endswith((".cmd", ".bat")):
        return ["cmd", "/c"] + argv
    return argv


def _windows_notepadpp() -> str | None:
    exe = shutil.which("notepad++")
    if exe:
        return exe
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if base and (Path(base) / "Notepad++" / "notepad++.exe").exists():
            return str(Path(base) / "Notepad++" / "notepad++.exe")
    return None


def split_command(text: str) -> list[str]:
    """Command line typed by the user -> argv (Windows paths with backslashes and quotes kept intact)."""
    if IS_WINDOWS:
        return [t[1:-1] if len(t) > 1 and t[0] == t[-1] == '"' else t for t in shlex.split(text, posix=False)]
    return shlex.split(text)


def _resolve(argv: list[str]) -> str | None:
    return shutil.which(argv[0]) or (argv[0] if Path(argv[0]).is_file() else None)


def _with_file(argv: list[str], path: str, what: str) -> tuple[list[str], str] | None:
    exe = _resolve(argv)
    if not exe:
        return None
    argv = [exe] + argv[1:] + [path]
    if _is_terminal_editor(argv):
        cmd = _in_terminal(argv)
        return (cmd, what + " in a terminal") if cmd else None
    return _wrap_windows(argv), what


def available(env: dict | None = None) -> list[dict]:
    """Editors installed on this computer: [{argv, label, terminal}], for the cockpit's list."""
    env = os.environ if env is None else env
    out, seen = [], set()

    def add(argv, label, terminal=False):
        exe = _resolve(argv)
        if exe and exe not in seen:
            seen.add(exe)
            out.append(dict(argv=[exe] + argv[1:], label=label + (" (in a terminal)" if terminal else ""), terminal=terminal))
    if env.get("EDITOR", "").strip():
        argv = split_command(env["EDITOR"])
        add(argv, "$EDITOR: %s" % env["EDITOR"].strip(), _is_terminal_editor(argv))
    if IS_WINDOWS:
        npp = _windows_notepadpp()
        if npp:
            add([npp], "Notepad++")
    for cmd, label, term in KNOWN:
        if term and _in_terminal(["x"]) is None:
            continue
        add([cmd], label, term)
    if IS_WINDOWS:
        add(["notepad.exe"], "Notepad")
    if sys.platform == "darwin":
        out.append(dict(argv=["open", "-t"], label="TextEdit (default text editor)", terminal=False))
    return out


def editor_command(path: Path, env: dict | None = None, choice: dict | None = None) -> tuple[list[str], str]:
    """(command line, description) to open `path` in an editor.

    choice: the user's setting, {"argv": [...], "label": "..."}; None or {} = automatic."""
    env = os.environ if env is None else env
    path = str(path)
    if choice and choice.get("argv"):
        if choice["argv"][:2] == ["open", "-t"]:
            return ["open", "-t", path], choice.get("label", "TextEdit")
        r = _with_file(list(choice["argv"]), path, choice.get("label") or Path(choice["argv"][0]).name)
        if r:
            return r
        raise EditorError("the editor chosen in Setup (%s) cannot be started: choose another one"
                          % (choice.get("label") or choice["argv"][0]))
    # 1. $EDITOR
    ed = env.get("EDITOR", "").strip()
    if ed:
        argv = shlex.split(ed, posix=not IS_WINDOWS)
        exe = shutil.which(argv[0]) or (argv[0] if Path(argv[0]).exists() else None)
        if exe:
            argv = [exe] + argv[1:] + [path]
            if _is_terminal_editor(argv):
                cmd = _in_terminal(argv)
                if cmd:
                    return cmd, "$EDITOR (%s) in a terminal" % Path(exe).name
            else:
                return _wrap_windows(argv), "$EDITOR (%s)" % Path(exe).name
    # 2. Visual Studio Code
    code = shutil.which("code")
    if code:
        return _wrap_windows([code, path]), "Visual Studio Code"
    # 3. system editors
    if IS_WINDOWS:
        npp = _windows_notepadpp()
        if npp:
            return [npp, path], "Notepad++"
        return ["notepad.exe", path], "Notepad"
    if sys.platform == "darwin":
        return ["open", "-t", path], "the default text editor"
    for name in LINUX_GUI_EDITORS:
        exe = shutil.which(name)
        if exe:
            return [exe, path], name
    for name in ("nano", "vi"):
        exe = shutil.which(name)
        cmd = _in_terminal([exe, path]) if exe else None
        if cmd:
            return cmd, "%s in a terminal" % name
    raise EditorError("no text editor found: set the EDITOR environment variable (e.g. EDITOR=gedit)")


def at_line(cmd: list[str], path: str, line: int | None) -> list[str]:
    """Add "go to line" arguments for the editors that support them (others just open the file)."""
    if not line:
        return cmd
    i = len(cmd) - 1 - cmd[::-1].index(path)            # position of the file in the command line
    exe = ""
    for k, v in enumerate(cmd[:i]):                       # the editor is the last program before the file
        n = Path(v).name.lower().rsplit(".", 1)[0] if v.lower().endswith((".exe", ".cmd")) else Path(v).name.lower()
        if n in ("code", "codium", "subl", "zed", "emacs", "gvim", "vim", "nvim", "vi", "nano", "gedit",
                 "kate", "kwrite", "micro", "notepad++", "mousepad", "geany"):
            exe = n
    if exe in ("code", "codium"):
        return cmd[:i] + ["-g", "%s:%d" % (path, line)] + cmd[i + 1:]
    if exe in ("subl", "zed"):
        return cmd[:i] + ["%s:%d" % (path, line)] + cmd[i + 1:]
    if exe in ("emacs", "gvim", "vim", "nvim", "vi", "nano", "gedit", "micro"):
        return cmd[:i] + ["+%d" % line, path] + cmd[i + 1:]
    if exe in ("kate", "kwrite"):
        return cmd[:i] + ["-l", str(line), path] + cmd[i + 1:]
    if exe == "notepad++":
        return cmd[:i] + ["-n%d" % line, path] + cmd[i + 1:]
    if exe == "geany":
        return cmd[:i] + ["-l", str(line), path] + cmd[i + 1:]
    if exe == "mousepad":
        return cmd[:i] + ["--line=%d" % line, path] + cmd[i + 1:]
    return cmd


def automatic(env: dict | None = None) -> str:
    """Description of the automatic choice (for the cockpit)."""
    try:
        return editor_command(Path("file.v"), env)[1]
    except EditorError:
        return "none found"


def open_in_editor(path: Path, choice: dict | None = None, line: int | None = None) -> str:
    """Start the editor (does not wait), at `line` when the editor supports it; returns its description."""
    cmd, what = editor_command(path, choice=choice)
    cmd = at_line(cmd, str(path), line)
    try:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=not IS_WINDOWS)
    except OSError as e:
        raise EditorError("cannot start %s: %s" % (what, e))
    return what
