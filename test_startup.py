import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

import startup
from startup import FLAG, LinuxStart, OnlyOne, WindowsStart, program


class StartTest(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_windows(self):
        import winreg
        root = rf"Software\PeerBurrow-test-{os.getpid()}"  # never the real entries

        def forget():
            for path in (root + r"\Run", root + r"\Allowed", root):
                try:
                    winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
                except FileNotFoundError:
                    pass
        self.addCleanup(forget)
        with mock.patch.multiple(startup, RUN=root + r"\Run", ALLOWED=root + r"\Allowed"):
            start = WindowsStart()
            self.assertFalse(start.is_on())
            start.set(False)  # nothing there: no trouble
            start.set(True)
            self.assertTrue(start.is_on())
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, startup.RUN) as key:
                command = winreg.QueryValueEx(key, startup.NAME)[0]
            self.assertTrue(command.startswith('"') and command.endswith('" ' + FLAG), command)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, startup.ALLOWED) as key:
                winreg.SetValueEx(key, startup.NAME, 0, winreg.REG_BINARY, b"\x03" + bytes(11))
            self.assertFalse(start.is_on())  # switched off in Task Manager
            start.set(True)
            self.assertTrue(start.is_on())   # and on again here
            start.set(False)
            self.assertFalse(start.is_on())

    def test_linux(self):
        with tempfile.TemporaryDirectory() as home, mock.patch.dict(os.environ, XDG_CONFIG_HOME=home):
            start = LinuxStart()
            self.assertFalse(start.is_on())
            start.set(False)
            with mock.patch.object(startup, "program", lambda: ["/a b/100%/$x", "app.py"]):
                start.set(True)
            self.assertTrue(start.is_on())
            text = start.file.read_text("utf-8")
            self.assertIn('Exec="/a b/100%%/\\\\$x" "app.py" --startup\n', text)
            start.file.write_text(text + "Hidden=true\n", "utf-8")
            self.assertFalse(start.is_on())
            start.set(True)
            self.assertTrue(start.is_on())
            start.set(False)
            self.assertFalse(start.file.exists())

    def test_program_exists(self):
        for part in program():
            self.assertTrue(pathlib.Path(part).is_file(), part)

    def test_only_one(self):
        with tempfile.TemporaryDirectory() as home, tempfile.TemporaryDirectory() as other:
            home = pathlib.Path(home)
            first = OnlyOne(home)
            self.assertTrue(first.first)
            self.assertFalse(first.asked())
            second = OnlyOne(home)
            self.assertFalse(second.first)
            second.ask()
            self.assertTrue(first.asked())
            self.assertFalse(first.asked())  # once
            second.close()
            elsewhere = OnlyOne(pathlib.Path(other))
            self.assertTrue(elsewhere.first)  # other keys, another window
            elsewhere.close()
            first.close()
            again = OnlyOne(home)
            self.assertTrue(again.first)
            again.close()


if __name__ == "__main__":
    unittest.main()
