"""Tests of the editor choice for the cockpit's "Open" buttons (no editor is started)."""
import _env  # noqa: F401  (test settings: first import)
import sys
import unittest
from pathlib import Path
from unittest import mock

from mkbus_gw1nz import editor

F = Path("rtl/top.v")


def which_from(available):
    return lambda name: ("/usr/bin/" + name) if name in available else None


class EditorTest(unittest.TestCase):
    def choose(self, env, available):
        with mock.patch.object(editor.shutil, "which", side_effect=which_from(available)):
            return editor.editor_command(F, env)

    def test_editor_variable_wins(self):
        cmd, what = self.choose({"EDITOR": "gedit --new-window"}, {"gedit", "code"})
        self.assertEqual(cmd[-3:], ["/usr/bin/gedit", "--new-window", str(F)])
        self.assertIn("$EDITOR", what)

    def test_code_when_no_editor_variable(self):
        cmd, what = self.choose({}, {"code", "mousepad"})
        self.assertEqual(cmd[-2:], ["/usr/bin/code", str(F)])
        self.assertEqual(what, "Visual Studio Code")

    def test_missing_editor_variable_falls_back(self):
        cmd, what = self.choose({"EDITOR": "notinstalled"}, {"code"})
        self.assertEqual(what, "Visual Studio Code")

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux editors")
    def test_linux_terminal_editor_gets_a_terminal(self):
        cmd, what = self.choose({"EDITOR": "vim"}, {"vim", "x-terminal-emulator", "code"})
        self.assertEqual(cmd, ["/usr/bin/x-terminal-emulator", "-e", "/usr/bin/vim", str(F)])
        self.assertIn("terminal", what)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux editors")
    def test_linux_gui_editor_then_nano(self):
        self.assertEqual(self.choose({}, {"mousepad", "pluma"})[1], "mousepad")
        cmd, what = self.choose({}, {"nano", "xterm"})
        self.assertEqual(cmd, ["/usr/bin/xterm", "-e", "/usr/bin/nano", str(F)])
        with self.assertRaises(editor.EditorError):
            self.choose({}, set())

    def test_user_choice_wins(self):
        with mock.patch.object(editor.shutil, "which", side_effect=which_from({"gedit", "code", "mousepad"})):
            cmd, what = editor.editor_command(F, {"EDITOR": "gedit"}, {"argv": ["mousepad"], "label": "Mousepad"})
        self.assertEqual((cmd[-2:], what), (["/usr/bin/mousepad", str(F)], "Mousepad"))
        with mock.patch.object(editor.shutil, "which", side_effect=which_from(set())):
            with self.assertRaises(editor.EditorError):
                editor.editor_command(F, {}, {"argv": ["gone"], "label": "gone"})

    def test_available_lists_installed_only(self):
        with mock.patch.object(editor.shutil, "which", side_effect=which_from({"code", "mousepad"})):
            labels = [e["label"] for e in editor.available({})]
        self.assertIn("Visual Studio Code", labels)
        if sys.platform.startswith("linux"):
            self.assertIn("Mousepad", labels)
        self.assertNotIn("Sublime Text", labels)

    @unittest.skipUnless(sys.platform == "win32", "Windows editors")
    def test_windows_notepad(self):
        with mock.patch.object(editor, "_windows_notepadpp", return_value=None):
            self.assertEqual(self.choose({}, set()), (["notepad.exe", str(F)], "Notepad"))


if __name__ == "__main__":
    unittest.main()
