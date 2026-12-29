"""Presses the real buttons of the window, against a second app without one."""
import os
import pathlib
import tempfile
import time
import tkinter as tk
import unittest

import session as session_module
from app import App
from link import local_addresses
from session import Session
from test_meet import PASSWORD, Server

SHOTS = os.environ.get("SHOTS")  # a folder for pictures, on Windows


@unittest.skipUnless(local_addresses(), "needs a network")
class AppTest(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError:
            self.skipTest("needs a screen")
        self.server = Server()
        self.addCleanup(self.server.listener.close)
        self.homes, self.sessions = [], []
        for name in ("window", "other"):
            temporary = tempfile.TemporaryDirectory()
            self.addCleanup(temporary.cleanup)
            home = pathlib.Path(temporary.name)
            (home / "share" / "photos").mkdir(parents=True)
            (home / "share" / "photos" / f"{name}.jpg").write_bytes(b"x" * 2_345_678)
            (home / "share" / f"{name}.txt").write_text(name)
            self.homes.append(home)
            self.sessions.append(Session(home / "keys", stun=[], brokers=[self.server.address], tls=False))
        self.addCleanup(self.sessions[1].shut_down)
        self.app = App(self.root, self.sessions[0])
        self.failures = []
        self.root.report_callback_exception = lambda *error: self.failures.append(error)

    def tearDown(self):
        if hasattr(self, "app"):
            self.app.session.set_wake_password("")
            self.app.close()
            self.assertEqual(self.failures, [])

    def until(self, check, seconds=10):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            if check():
                return
            time.sleep(0.01)
        self.fail(self.app.session.state())

    def shot(self, name):
        if SHOTS:
            from PIL import ImageGrab
            self.root.attributes("-topmost", True)
            end = time.monotonic() + 0.4
            while time.monotonic() < end:
                self.root.update()
            x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
            ImageGrab.grab((x, y, x + self.root.winfo_width(), y + self.root.winfo_height())).save(
                pathlib.Path(SHOTS, name + ".png"))

    def test_the_whole_way(self):
        app, (mine, other), parts = self.app, self.sessions, lambda: self.app.parts
        parts()["start"].invoke()
        self.assertIn("short name", app.error["text"])
        parts()["name"].insert(0, "other")
        app.set_folder(str(self.homes[0] / "share"))
        self.shot("1-pair")
        parts()["start"].invoke()
        other.begin("window", str(self.homes[1] / "share"))
        self.until(lambda: "theirs" in parts() and other.phase == "code")
        self.shot("2-code")
        parts()["theirs"].insert(0, "nonsense")
        parts()["submit"].invoke()
        self.assertIn("not accepted", app.error["text"])
        parts()["theirs"].delete(0, "end")
        parts()["theirs"].insert(0, other.code)
        other.submit_code(mine.code)
        parts()["submit"].invoke()
        self.until(lambda: "same" in parts())
        self.shot("3-confirm")
        other.confirm(True)
        parts()["same"].invoke()
        self.until(lambda: "tree" in parts() and len(app.names) == 2)
        parts()["all"].invoke()
        parts()["entry"].insert(0, "Hello from the window")
        parts()["say"].invoke()
        self.until(lambda: other.messages and all(
            parts()["tree"].set(row, "status") == "Saved" for row in app.rows.values()))
        other.say("Hello back")
        self.until(lambda: "Hello back" in parts()["talk"].get("1.0", "end"))
        self.assertTrue((self.homes[0] / "share/received-from-other/photos/other.jpg").exists())
        self.shot("4-files")
        parts()["book"].select(1)
        self.shot("5-chat")
        app.stop_button.invoke()
        self.until(lambda: "connect" in parts() and other.phase == "ended")

        # from now on no codes: the other device allows us to wake it
        parts()["allow"].invoke()
        self.assertIn("password first", app.error["text"])
        other.set_wake_password(PASSWORD, str(self.homes[1] / "share"))
        other.allow_wake("window", True)
        parts()["password"].insert(0, PASSWORD)
        self.shot("6-device")
        parts()["connect"].invoke()
        self.until(lambda: "tree" in parts() and other.woken)
        app.stop_button.invoke()
        self.until(lambda: "connect" in parts())

        # and it may wake us
        app.wake_button.invoke()
        parts()["wake_password"].insert(0, "short")
        parts()["wake_save"].invoke()
        self.assertIn("8 characters", app.error["text"])
        parts()["wake_password"].insert(0, PASSWORD)
        parts()["wake_save"].invoke()
        self.shot("7-wake")
        app.go("device", "other")
        parts()["allow"].invoke()
        self.assertIn("Can wake this computer: other", app.wake_line["text"])
        self.until(lambda: other.phase == "ended" and mine.meet.online)
        other.connect("window", None, PASSWORD + "short")
        self.until(lambda: "tree" in parts())
        self.assertIn("woke this device", app.log.get("1.0", "end"))
        app.stop_button.invoke()

    def test_nobody_answers(self):
        old, session_module.CALL_FOR = session_module.CALL_FOR, 0.5
        self.addCleanup(setattr, session_module, "CALL_FOR", old)
        from keys import save_peers
        save_peers(self.app.session.home, {"other": self.sessions[1].meet.mine.hex()})
        self.app.go("device", "other")
        self.app.parts["connect"].invoke()
        self.until(lambda: self.app.session.phase == "ended")
        self.until(lambda: "did not answer" in self.app.where["text"])


if __name__ == "__main__":
    unittest.main()
