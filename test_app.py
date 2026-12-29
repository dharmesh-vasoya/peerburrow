"""Presses the real buttons of the window, against a second app without one."""
import datetime
import gc
import os
import pathlib
import tempfile
import time
import threading
import tkinter as tk
import unittest
import urllib.request
from unittest import mock
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import session as session_module
import app as app_module
from app import App, day_title, installed_version, picks
from test_player import film
from version import VERSION
from keys import save_peers
from link import local_addresses
from session import Session
from player import PLAYING, VLC
from previews import pillow
from test_previews import photo
from test_meet import PASSWORD, Server
from test_punch import watch_threads

SHOTS = os.environ.get("SHOTS")  # a folder for pictures, on Windows


@unittest.skipUnless(local_addresses(), "needs a network")
class AppTest(unittest.TestCase):
    def setUp(self):
        watch_threads(self)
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
            del self.app, self.root
            gc.collect()  # this window's pictures, before another thread meets them
            gc.enable()

    def until(self, check, seconds=10):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            if check():
                return
            time.sleep(0.01)
        self.fail(self.app.session.state())

    def shot(self, name, window=None):
        if SHOTS:
            from PIL import ImageGrab
            window = window or self.root
            window.attributes("-topmost", True)
            end = time.monotonic() + 0.4
            while time.monotonic() < end:
                self.root.update()
            x, y = window.winfo_rootx(), window.winfo_rooty()
            ImageGrab.grab((x, y, x + window.winfo_width(), y + window.winfo_height())).save(
                pathlib.Path(SHOTS, name + ".png"))
            window.attributes("-topmost", False)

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
        self.shot("6-device")
        parts()["connect"].invoke()
        self.until(lambda: "wake_now" in parts())
        parts()["wake_now"].invoke()
        self.assertIn("password", app.error["text"])
        parts()["password"].insert(0, PASSWORD)
        self.assertEqual("remember" in parts(), mine.vault is not None)
        self.shot("6-calling")
        parts()["wake_now"].invoke()
        self.assertNotIn("wake_now", parts())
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

    def test_web_servers(self):
        class Page(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.write(b"hello")

            def log_message(self, *_):
                pass
        server = ThreadingHTTPServer(("127.0.0.1", 0), Page)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_port
        app, (mine, other), parts = self.app, self.sessions, lambda: self.app.parts
        save_peers(mine.home, {"other": other.meet.mine.hex()})
        save_peers(other.home, {"window": mine.meet.mine.hex()})
        # ours: add, refuse nonsense, allow the device
        app.web_button.invoke()
        parts()["web_add"].invoke()
        self.assertIn("name", app.error["text"])
        parts()["web_name"].insert(0, "My site")
        parts()["web_port"].insert(0, str(port))
        parts()["web_add"].invoke()
        parts()["web_allow", port, "other"].invoke()
        self.assertEqual(mine.web_servers(), [{"port": port, "name": "My site", "devices": ["other"]}])
        self.shot("8-web")
        parts()["web_all", port].invoke()                      # one box for all, the single ones make room
        self.assertTrue(mine.web_servers()[0]["all"])
        self.assertNotIn(("web_allow", port, "other"), parts())
        self.shot("8-web-all")
        parts()["web_all", port].invoke()
        self.assertIn(("web_allow", port, "other"), parts())
        self.assertFalse(mine.web_servers()[0]["all"])
        # theirs
        other.add_web_server("Camera", 443)
        other.add_web_server("Their site", port)
        other.allow_web(443, "window", True)
        other.allow_web(port, "window", True)
        app.go("device", "other")
        parts()["connect"].invoke()
        other.connect("window")
        self.until(lambda: ("web_open", port) in parts() and other.offers == {port: "My site"})
        opened, real = [], webbrowser.open
        webbrowser.open = opened.append
        self.addCleanup(setattr, webbrowser, "open", real)
        parts()["book"].select(2)
        parts()["web_open", port].invoke()
        self.assertEqual(len(opened), 1)
        self.assertTrue(opened[0].startswith("http://other.localhost:"))
        parts()["web_open", 443].invoke()
        self.assertTrue(opened[1].startswith("https://other.localhost:"))
        self.root.update()
        app.tick(again=False)
        self.shot("9-web-live")
        got = []
        threading.Thread(target=lambda: got.append(urllib.request.urlopen(
            opened[0].replace("other.localhost", "127.0.0.1"), timeout=8).read())).start()
        self.until(lambda: got == [b"hello"])
        parts()["web_allow", port, "other"].invoke()
        self.until(lambda: other.offers == {})
        parts()["web_remove", port].invoke()
        self.assertEqual(mine.web_servers(), [])

    @unittest.skipUnless(pillow(), "needs Pillow")
    def test_gallery(self):
        app, (mine, other) = self.app, self.sessions
        save_peers(mine.home, {"other": other.meet.mine.hex()})
        save_peers(other.home, {"window": mine.meet.mine.hex()})
        share = self.homes[1] / "share"
        for file in list(share.rglob("*")):
            if file.is_file():
                file.unlink()
        for i in range(60):
            (share / f"IMG_{i:03}.jpg").write_bytes(photo(1200, 800 + 10 * i))
        (share / "broken.jpg").write_bytes(b"no picture")
        (share / "clip.mp4").write_bytes(b"no video")
        (share / "note.txt").write_bytes(b"x")
        now = time.time()
        for i, name in enumerate([*(f"IMG_{i:03}.jpg" for i in range(60)), "broken.jpg", "clip.mp4"]):
            os.utime(share / name, (now - i, now - i))                     # newest first
        app.folder.set(str(self.homes[0] / "share"))  # downloads go in there, not to the real Downloads
        app.go("device", "other")
        app.parts["connect"].invoke()
        other.connect("window", str(share))
        self.until(lambda: "book" in app.parts and app.gallery and len(app.gallery.items) == 62)
        gallery = app.gallery
        self.assertEqual(app.parts["book"].select(), str(gallery.frame))  # opened by itself
        self.until(lambda: gallery.drawn and all(shown is not None for shown in gallery.drawn.values()))
        self.assertLess(len(gallery.drawn), 40)                            # only what is on the screen
        self.assertLess(len(mine.previews), 40)
        self.shot("10-gallery")
        gallery.canvas.yview_moveto(1)
        self.until(lambda: 61 in gallery.drawn and all(shown is not None for shown in gallery.drawn.values()))
        self.assertEqual(gallery.drawn[61], "")                            # the video has no picture here
        gallery.canvas.yview_moveto(0)
        gallery.fill()

        self.assertEqual([item[0] for item in gallery.items[:2]], ["IMG_000.jpg", "IMG_001.jpg"])
        columns = gallery.columns
        gallery.larger.invoke()
        self.assertLess(gallery.columns, columns)
        gallery.smaller.invoke()
        self.assertEqual((gallery.columns, gallery.places[0][0]), (columns, 0))
        self.assertLessEqual(gallery.canvas.winfo_width() - columns * (gallery.cell + gallery.gap), columns)
        gallery.pick.set("Videos")
        gallery.choose()
        self.assertEqual((len(gallery.items), gallery.count["text"]), (1, "1 video"))
        gallery.pick.set("All")
        gallery.choose()

        class At:
            x, y = 20, gallery.places[0][1] + 20
        gallery.click(At)
        viewer = gallery.viewer
        self.until(lambda: viewer.shown == "big")
        self.shot("11-viewer", viewer.top)
        viewer.zoom_by(5)
        self.assertEqual((viewer.zoom > 3, viewer.middle, viewer.shown), (True, (0.5, 0.5), "big"))
        viewer.move_to((0, 0))
        self.assertTrue(0 < viewer.middle[0] < 0.4 and 0 < viewer.middle[1] < 0.4, viewer.middle)
        viewer.zoom_by(-99)
        self.assertEqual((viewer.zoom, viewer.middle), (1, (0.5, 0.5)))
        viewer.next.invoke()
        self.assertIn("IMG_001", viewer.label["text"])
        self.until(lambda: viewer.shown == "big")
        viewer.save.invoke()
        self.until(lambda: viewer.save["text"] == "Saved")
        self.assertTrue((self.homes[0] / "share/received-from-other/IMG_001.jpg").exists())
        while viewer.index < 60:
            viewer.move(1)
        self.until(lambda: viewer.shown == "none")
        self.assertIn("No preview", viewer.screen["text"])
        self.assertFalse(viewer.play.winfo_manager())                      # only a video has the button
        viewer.move(1)
        self.assertTrue(viewer.play.winfo_manager())
        self.until(lambda: mine.their_version == VERSION)
        opened, real = [], webbrowser.open
        webbrowser.open = opened.append
        self.addCleanup(setattr, webbrowser, "open", real)
        viewer.play.invoke()
        got = []
        threading.Thread(target=lambda: got.append(urllib.request.urlopen(opened[0], timeout=8).read())).start()
        self.until(lambda: got == [b"no video"])
        self.until(lambda: any("window is playing clip.mp4" in entry["text"] for entry in other.log))
        if VLC.available():
            self.play_in_the_window(viewer, share)
        viewer.close()
        self.assertIsNone(gallery.viewer)
        gallery.click(At)
        log = "\n".join(entry["text"] for entry in other.log)
        self.assertIn("window is looking at previews of our photos", log)
        self.assertIn("window is viewing IMG_000.jpg", log)
        app.stop_button.invoke()                                           # closes the photo too
        self.assertRaises(OSError, urllib.request.urlopen, opened[0], timeout=3)
        self.until(lambda: "connect" in app.parts)
        self.assertIsNone(app.gallery)

    def play_in_the_window(self, viewer, share):
        class At:
            widget, x, y = viewer.line, viewer.line.winfo_reqwidth(), 5
        viewer.here.invoke()                                               # still "no video" in there
        self.until(lambda: "cannot be played here" in viewer.screen["text"])
        self.assertTrue(viewer.here.winfo_manager())
        (share / "clip.avi").write_bytes(film(8))
        os.utime(share / "clip.avi", (time.time() - 9999,) * 2)
        self.sessions[1].refresh()
        self.sessions[0].refresh()
        self.until(lambda: "clip.avi" in [item[0] for item in self.app.gallery.items])
        viewer = self.app.gallery.viewer or viewer
        viewer.items = self.app.gallery.items
        viewer.index = [item[0] for item in viewer.items].index("clip.avi")
        viewer.move(0)
        self.app.volume = 0
        viewer.here.invoke()
        self.until(lambda: viewer.film.state == PLAYING and viewer.clock["text"].endswith("/ 0:08"))
        self.shot("12-video", viewer.top)
        viewer.pause.invoke()
        self.until(lambda: viewer.pause["text"] == "Play")
        viewer.pause.invoke()
        At.x = viewer.line.winfo_width() * 3 // 4
        viewer.point(At)
        viewer.jump(At)
        self.until(lambda: viewer.film.time > 5500)
        viewer.move(-1)                                                    # ends it, the photo is back
        self.assertIsNone(viewer.film)
        self.until(lambda: not self.app.films and viewer.screen.winfo_manager())
        viewer.move(1)
        viewer.here.invoke()                                               # closed while it starts

    def test_only_the_window_clears_away(self):
        """Otherwise a network thread could wait for the window, and the window for it."""
        where = []

        class Old:
            def __del__(self):
                where.append(threading.current_thread())

        def drop():
            old = Old()
            old.itself = old
        drop()

        def work():
            rubbish = []
            for _ in range(200_000):
                rubbish.append([])
        thread = threading.Thread(target=work)
        thread.start()
        thread.join()
        self.assertEqual(where, [])
        self.app.root.after_cancel(self.app.sweeper)
        self.app.sweeps = 19
        self.app.sweep()
        self.assertEqual(where, [threading.main_thread()])

    def test_start_with_the_computer(self):
        app = self.app

        class Start:
            on = False

            def is_on(self):
                return self.on

            def set(self, on):
                self.on = on
        app.start = Start()
        app.with_system.set(False)
        app.start_box.invoke()
        self.assertEqual((app.start.on, app.with_system.get()), (True, True))
        app.start_box.invoke()
        self.assertEqual((app.start.on, app.with_system.get()), (False, False))
        app.root.iconify()
        self.root.update()
        app.come_forward()
        self.until(lambda: app.root.state() == "normal")
        self.shot("12-startup")

    def test_the_cross_leaves_it_running(self):
        app, said = self.app, []

        class Tray:
            place, wanted = True, []

            def works(self):
                return self.place

            def tell(self, text):
                said.append(text)

            def wish(self):
                return self.wanted.pop() if self.wanted else None

        class Only:
            again = False

            def asked(self):
                was, self.again = self.again, False
                return was
        app.tray, only = Tray(), Only()
        app.serve(only)
        app.leave()
        self.until(lambda: app.root.state() == "withdrawn")
        self.assertEqual(len(said), 1)
        only.again = True                                       # started a second time
        self.until(lambda: app.root.state() == "normal")
        app.leave()
        self.assertEqual((app.root.state(), len(said)), ("withdrawn", 1))  # told only once
        app.tray.wanted.append("open")
        self.until(lambda: app.root.state() == "normal")
        app.tray.place = False                                  # a desktop without a place for icons
        app.leave()
        self.until(lambda: app.root.state() == "iconic")
        app.come_forward()
        self.until(lambda: app.root.state() == "normal")
        ended = []
        with mock.patch.object(app, "close", lambda: ended.append(True)):
            app.tray.wanted.append("quit")
            self.until(lambda: ended)
        app.root.after_cancel(app.server)

    def test_dates_and_albums(self):
        now = datetime.datetime.now().replace(hour=12)
        self.assertEqual(day_title(now.timestamp()), "Today")
        self.assertEqual(day_title((now - datetime.timedelta(1)).timestamp()), "Yesterday")
        self.assertEqual(day_title(datetime.datetime(2020, 3, 5, 12).timestamp()), "5 March 2020")
        self.assertEqual(day_title(datetime.datetime(2020, 3, 5, 12).timestamp(), True), "March 2020")
        self.assertEqual(day_title(0), "Without a date")
        items = [("a.jpg", "photo", 3), ("trip/b.jpg", "photo", 2), ("trip/c.mp4", "video", 1)]
        found = {name: [item[0] for item in items if fits(item)] for name, fits in picks(items).items()}
        self.assertEqual(found, {"All": ["a.jpg", "trip/b.jpg", "trip/c.mp4"], "Photos": ["a.jpg", "trip/b.jpg"],
                                 "Videos": ["trip/c.mp4"], "trip/": ["trip/b.jpg", "trip/c.mp4"]})
        self.assertEqual(list(picks(items[:1])), ["All"])

    def test_says_when_the_window_is_older_than_its_files(self):
        self.assertIn(VERSION, self.root.title())
        self.assertEqual((installed_version(), self.app.version_line["text"]), (VERSION, f"Version {VERSION}"))
        newer = self.homes[0] / "version.py"
        newer.write_text('VERSION = "99.1"\n')
        real, app_module.VERSION_FILE = app_module.VERSION_FILE, newer
        self.addCleanup(setattr, app_module, "VERSION_FILE", real)
        self.app.next_look = 0
        self.app.look_for_newer()
        self.assertIn("99.1 is installed: close", self.app.version_line["text"])

    def test_other_device_has_another_version(self):
        app, (mine, other) = self.app, self.sessions
        save_peers(mine.home, {"other": other.meet.mine.hex()})
        save_peers(other.home, {"window": mine.meet.mine.hex()})
        app.go("device", "other")
        app.parts["connect"].invoke()
        other.connect("window")
        self.until(lambda: mine.their_version == VERSION)
        self.assertNotIn("Update", app.where["text"])
        mine.link.streams._later(mine.link.streams._their_version, b"")
        self.until(lambda: "other has version older than 1.3" in app.where["text"])

    def test_nobody_answers(self):
        old, session_module.CALL_FOR = session_module.CALL_FOR, 0.5
        self.addCleanup(setattr, session_module, "CALL_FOR", old)
        save_peers(self.app.session.home, {"other": self.sessions[1].meet.mine.hex()})
        self.app.go("device", "other")
        self.app.parts["connect"].invoke()
        self.until(lambda: self.app.session.phase == "ended")
        self.until(lambda: "did not answer" in self.app.where["text"])


if __name__ == "__main__":
    unittest.main()
