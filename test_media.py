"""Playing videos over the link: any place in the file, losses, and requests that mean harm."""
import hashlib
import http.client
import os
import pathlib
import socket
import tempfile
import threading
import time
import unittest

import media as media_module
from media import MEDIA_PORT, MediaServer, MediaShare
from streams import Streams
from test_punch import Connected, Net, Side, until


class MediaTest(Connected):
    def share(self, size=3_000_000, **net):
        folders = []
        for _ in range(2):
            temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
            self.addCleanup(temporary.cleanup)
            folders.append(pathlib.Path(temporary.name).resolve())
        self.data = os.urandom(size)
        (folders[0] / "sub").mkdir()
        (folders[0] / "sub" / "my film \u0928.mp4").write_bytes(self.data)
        (folders[0] / "note.txt").write_bytes(b"private text")
        self.net, self.events, self.folder = Net(**net), [], folders[0]
        self.sides = [Side(self.net, f"8.0.0.{i + 1}", "cone", folder=f) for i, f in enumerate(folders)]
        self.far, self.near = (Streams(side.link, lambda *e: self.events.append(e)) for side in self.sides)
        self.far.media = MediaShare(self.sides[0].link.files, lambda *e: self.events.append(e))
        self.assertTrue(self.connect(*self.sides, 15))
        self.files = self.sides[1].link.files
        self.listed = {file[0]: file for file in self.files.list()[1]}
        self.film = self.listed["sub/my film \u0928.mp4"]
        self.player = MediaServer(self.files, self.near)
        self.addCleanup(self.player.close)
        self.path = self.player.address(self.film).partition(self.player.host)[2]

    def ask(self, path=None, method="GET", timeout=20, **headers):
        connection = http.client.HTTPConnection(self.player.host, timeout=timeout)
        self.addCleanup(connection.close)
        connection.request(method, path or self.path, headers=headers)
        self.connection = connection
        return connection.getresponse()

    def test_whole_and_parts(self):
        self.share()
        answer = self.ask()
        self.assertEqual((answer.status, answer.getheader("Content-Type"), answer.getheader("Accept-Ranges")),
                         (200, "video/mp4", "bytes"))
        self.assertEqual(answer.getheader("X-Content-Type-Options"), "nosniff")
        self.assertEqual(answer.read(), self.data)
        for wanted, start, stop in (("0-0", 0, 1), ("1000-1999", 1000, 2000), ("2999999-", 2_999_999, 3_000_000),
                                    ("-500", 2_999_500, 3_000_000), ("2500000-9999999", 2_500_000, 3_000_000)):
            answer = self.ask(Range=f"bytes={wanted}")
            self.assertEqual((answer.status, answer.getheader("Content-Range")),
                             (206, f"bytes {start}-{stop - 1}/3000000"), wanted)
            self.assertEqual(answer.read(), self.data[start:stop], wanted)
        self.assertEqual(self.ask(Range="bytes=3000000-").status, 416)
        answer = self.ask(method="HEAD")
        self.assertEqual((answer.getheader("Content-Length"), answer.read()), ("3000000", b""))
        self.assertEqual([v for k, v in self.events if "playing" in str(v)],
                         ["the other side is playing sub/my film \u0928.mp4"])

    def test_with_loss_and_a_drop(self):
        self.share(1_500_000, loss=0.03)
        answer = self.ask()
        got = answer.read(200_000)
        self.net.down = True
        self.assertTrue(until(lambda: self.sides[0].link.state == self.sides[1].link.state == "reconnecting"))
        time.sleep(0.3)
        self.net.down = False
        got += answer.read()
        self.assertEqual(hashlib.sha256(got).digest(), hashlib.sha256(self.data).digest())

    def test_jumping_around_leaves_nothing_behind(self):
        self.share(20_000_000)
        for i in range(25):
            start = i * 700_000
            answer = self.ask(Range=f"bytes={start}-")
            self.assertEqual(answer.read(5000), self.data[start:start + 5000])
            self.connection.sock.close()  # like a player that jumps on
            answer.close()
        self.assertTrue(until(lambda: not self.near.streams and not self.far.streams, 8))
        self.assertTrue(until(lambda: self.far.media.places._value == media_module.MAX_PLAYING))

    def test_while_the_list_changes(self):
        self.share()
        (self.folder / "another.txt").write_bytes(b"x")
        self.sides[0].link.files.share.scan()  # our list is an old one now
        threading.Timer(0.5, self.files.list).start()
        self.assertEqual(self.ask(Range="bytes=5-9").read(), self.data[5:10])

    def test_paused_player_does_not_fill_the_memory(self):
        self.share(8_000_000)
        answer = self.ask()
        answer.read(1000)
        time.sleep(1)
        self.assertTrue(all(len(s.unsent) + s.unarrived < 2_000_000 for s in self.far.streams.values()))
        self.assertEqual(len(answer.read()), 8_000_000 - 1000)

    def test_who_may_ask_the_player_address(self):
        self.share()
        key = self.path.split("/")[1]
        for path in ("/", "/x/y", "/" + key[:-1] + "/film.mp4", f"/{key}", f"/{key}/../note.txt/x", "//"):
            self.assertEqual(self.ask(path).status, 404, path)
        self.assertEqual(self.ask(Host="evil.example").status, 404)
        self.assertEqual(self.player.server.server_address[0], "127.0.0.1")
        self.player.close()
        self.assertTrue(until(lambda: self.refused()))

    def refused(self):
        try:
            return self.ask(timeout=1).status == 404
        except OSError:
            return True

    def test_only_listed_videos(self):
        self.share()
        number, listed = self.files.current
        note, film = (listed.index(self.listed[n]) for n in ("note.txt", self.film[0]))
        for request, answer in ((f"{number} {note} 0 5\n", b"N"), (f"{number} {film} 0 3000001\n", b"N"),
                                (f"{number} {film} 3000000 1\n", b"N"), (f"{number ^ 1} {film} 0 1\n", b"O"),
                                (f"{number} 999 0 1\n", b"O"), ("../note.txt\n", b""), ("-1 0 0 0\n", b""),
                                ("9" * 500, b""), (f"{number} {film} 0 1\n", b"Y" + self.data[:1])):
            sock = self.near.connect(MEDIA_PORT)
            sock.settimeout(8)
            got = b""
            try:
                sock.sendall(request.encode())
                while new := sock.recv(100):
                    got += new
            except ConnectionError:
                pass
            sock.close()
            self.assertEqual(got, answer, request[:40])
        (self.folder / self.film[0]).write_bytes(b"changed")
        self.assertEqual(self.ask().status, 502)

    def test_no_more_than_a_few_at_once(self):
        self.share()
        number, listed = self.files.current
        socks = [self.near.connect(MEDIA_PORT) for _ in range(20)]
        for sock in socks:
            sock.sendall(b"%d %d 0 3000000\n" % (number, listed.index(self.film)))
        time.sleep(1)
        self.assertEqual(self.far.media.places._value, 0)
        self.assertEqual(sum(self.first(sock) == b"B" for sock in socks), 20 - media_module.MAX_PLAYING)
        # a player that asks now waits a moment for its turn
        threading.Timer(1, lambda: [sock.close() for sock in socks]).start()
        self.assertEqual(self.ask(Range="bytes=0-9").read(), self.data[:10])
        self.assertTrue(until(lambda: self.far.media.places._value == media_module.MAX_PLAYING))
        self.assertEqual(self.ask(Range="bytes=0-9").read(), self.data[:10])

    def first(self, sock):
        sock.settimeout(0.2)
        try:
            return sock.recv(1)
        except OSError:
            return b""

    def test_port_zero_without_media(self):
        self.share()
        self.far.media = None
        self.assertEqual(self.ask().status, 502)


if __name__ == "__main__":
    unittest.main()
