"""Two whole apps, without screens, talking over this computer's own network."""
import http.server
import pathlib
import tempfile
import threading
import time
import unittest
import urllib.request

from link import local_addresses
from session import Problem, Session
from test_punch import until, watch_threads


@unittest.skipUnless(local_addresses(), "needs a network")
class SessionTest(unittest.TestCase):
    def setUp(self):
        watch_threads(self)
        self.apps, self.folders = [], []
        for name in ("one", "two"):
            temporary = tempfile.TemporaryDirectory()
            self.addCleanup(temporary.cleanup)
            root = pathlib.Path(temporary.name)
            (root / "share").mkdir()
            (root / "share" / f"{name}.txt").write_text(name)
            self.folders.append(root / "share")
            self.apps.append(Session(root / "keys", stun=[]))
        self.addCleanup(lambda: [app.disconnect() for app in self.apps])

    def phase(self, phase, apps=None):
        self.assertTrue(until(lambda: all(app.phase == phase for app in apps or self.apps), 10),
                        [app.state() for app in self.apps])

    def begin(self):
        one, two = self.apps
        one.begin("two", str(self.folders[0]))
        two.begin("one", str(self.folders[1]))
        self.phase("code")
        codes = one.code, two.code
        one.submit_code(codes[1])
        two.submit_code(codes[0])

    def test_everything(self):
        one, two = self.apps
        self.begin()
        self.phase("confirm")
        self.assertEqual(one.safety, two.safety)
        one.confirm(True)
        two.confirm(True)
        self.phase("connected")
        self.assertTrue(until(lambda: [(f["name"], f["size"], f["kind"]) for f in one.remote_files()] == [("two.txt", 3, "")]))
        self.assertAlmostEqual(one.remote_files()[0]["time"], time.time(), delta=60)
        self.assertTrue(until(lambda: one.shared_count == 1))
        one.say(" hello ")
        self.assertTrue(until(lambda: [m["text"] for m in two.messages] == ["hello"]))
        one.get("*")
        self.assertTrue(until(lambda: one.downloads.get("two.txt", {}).get("status") == "saved"))
        self.assertEqual((self.folders[0] / "received-from-two/two.txt").read_text(), "two")
        one.get("two.txt")
        self.assertTrue(until(lambda: any("already have" in e["text"] for e in one.log)))
        log = "\n".join(entry["text"] for entry in two.log)
        self.assertIn("one is downloading two.txt", log)
        self.assertIn("one can read 1 files in", log)
        self.assertRaises(Problem, two.forget, "one")
        one.disconnect()
        self.phase("ended")
        self.assertEqual(two.reason, "the other side left")
        # the second time no question is asked
        self.begin()
        self.phase("connected")

    def test_web_server(self):
        one, two = self.apps
        page = b"<h1>two</h1>" * 5000

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)

            def log_message(self, *_):
                pass
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        port = server.server_port
        for bad in (("", port), ("x", "0"), ("x", "70000"), ("x", "8o"), ("x", "\u0663")):
            self.assertRaises(Problem, two.add_web_server, *bad)
        two.add_web_server("My site", f" {port} ")
        self.assertRaises(Problem, two.add_web_server, "again", port)
        self.assertRaises(Problem, two.allow_web, port, "one", True)  # not paired yet
        self.begin()
        self.phase("confirm")
        one.confirm(True)
        two.confirm(True)
        self.phase("connected")
        self.assertRaises(Problem, one.open_web, port)                # off by default
        two.allow_web(port, "one", True)
        self.assertTrue(until(lambda: one.offers == {port: "My site"}, 8))
        url = one.open_web(port)
        self.assertRegex(url, r"^http://two\.localhost:\d+/$")
        local = url.replace("two.localhost", "127.0.0.1")
        with urllib.request.urlopen(local, timeout=5) as answer:
            self.assertEqual(answer.read(), page)
        self.assertEqual(one.open_web(port), url)
        self.assertEqual(one.state()["offers"], [{"port": port, "name": "My site", "url": url}])
        self.assertTrue(until(lambda: any(e["text"].startswith("one is using our web server My site")
                                          for e in two.log)))
        two.allow_web(port, "one", False)
        time.sleep(0.4)
        with self.assertRaises(OSError):
            urllib.request.urlopen(local, timeout=5)
        self.assertTrue(any("REFUSED: one tried" in e["text"] for e in two.log), two.log)
        self.assertTrue(until(lambda: one.offers == {}, 8))
        two.allow_web_all(port, True)                                # all paired devices
        self.assertTrue(until(lambda: one.offers == {port: "My site"}, 8))
        self.assertEqual(two._offers_for("stranger"), {})
        two.allow_web_all(port, False)
        self.assertTrue(until(lambda: one.offers == {}, 8))
        two.allow_web(port, "one", True)
        two.allow_web_all(port, True)
        two.disconnect()
        two.forget("one")
        self.assertEqual(two.web_servers()[0]["devices"], [])
        self.assertEqual(two._offers_for("one"), {})                 # forgotten: "all" is not for it any more
        two.remove_web_server(port)
        self.assertEqual(two.web_servers(), [])

    def test_different_numbers_save_nothing(self):
        self.begin()
        self.phase("confirm")
        self.apps[0].confirm(False)
        self.assertEqual((self.apps[0].phase, self.apps[0].devices()), ("code", []))

    def test_changed_key_is_stopped(self):
        one, two = self.apps
        self.begin()
        self.phase("confirm")
        one.confirm(True)
        one.disconnect()
        two.disconnect()
        other = Session(self.folders[0].parent / "other", stun=[])
        self.apps.append(other)
        one.begin("two", None)
        other.begin("one", None)
        self.phase("code", [one, other])
        self.assertRaisesRegex(Problem, "STOPPED", one.submit_code, other.code)
        self.assertRaisesRegex(Problem, "own code", other.submit_code, other.code)
        self.assertEqual(one.phase, "code")
        one.disconnect()
        one.forget("two")
        self.assertEqual(one.devices(), [])

    def test_bad_input(self):
        one, _ = self.apps
        self.assertRaises(Problem, one.begin, "../x", None)
        self.assertRaises(Problem, one.begin, "x", str(pathlib.Path.home()))
        self.assertRaises(Problem, one.begin, "x", str(self.folders[0] / "missing"))
        self.assertRaises(Problem, one.submit_code, "x")
        self.assertRaises(Problem, one.say, "x")
        self.assertEqual(one.phase, "idle")


if __name__ == "__main__":
    unittest.main()
