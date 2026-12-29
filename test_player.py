"""Videos inside the window, with the real VLC where there is one, and how a video is read."""
import socket
import struct
import threading
import time
import tkinter as tk
import unittest

import test_media
from media import Reader
from player import ERROR, ENDED, PAUSED, PLAYING, VLC, Player
from test_punch import Connected, until


def film(seconds=6, width=64, height=48, rate=10):
    """A small AVI without compression, so the tests need no other program."""
    def chunk(name, data):
        return name + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)

    count, size = seconds * rate, width * height * 3
    main = struct.pack("<14I", 1_000_000 // rate, size * rate, 0, 0x10, count, 0, 1, size, width, height, 0, 0, 0, 0)
    stream = b"vidsDIB " + struct.pack("<10I4H", 0, 0, 0, 1, rate, 0, count, size, 0, size, 0, 0, width, height)
    bitmap = struct.pack("<IiiHHIIiiII", 40, width, height, 1, 24, 0, size, 0, 0, 0, 0)
    head = chunk(b"LIST", b"hdrl" + chunk(b"avih", main)
                 + chunk(b"LIST", b"strl" + chunk(b"strh", stream) + chunk(b"strf", bitmap)))
    frames = b"".join(chunk(b"00db", bytes((i * 4 % 256, 80, 200)) * (width * height)) for i in range(count))
    index = b"".join(b"00db" + struct.pack("<3I", 0x10, 4 + i * (size + 8), size) for i in range(count))
    return chunk(b"RIFF", b"AVI " + head + chunk(b"LIST", b"movi" + frames) + chunk(b"idx1", index))


class Memory:
    """What Player needs of a Reader."""

    def __init__(self, data):
        self.data, self.size, self.place, self.closed = data, len(data), 0, False

    def seek(self, place):
        self.place = place
        return not self.closed

    def read(self, length):
        if self.closed:
            raise OSError
        data = self.data[self.place:self.place + length]
        self.place += len(data)
        return data

    def close(self):
        self.closed = True


class ReaderTest(Connected):
    share = test_media.MediaTest.share  # a video of 3 MB between two devices

    def reader(self):
        reader = Reader(self.player, self.film)
        self.addCleanup(reader.close)
        return reader

    def all(self, reader):
        got = b""
        while data := reader.read(100_000):
            got += data
        return got

    def test_read_and_seek(self):
        self.share()
        reader = self.reader()
        self.assertEqual((reader.size, self.all(reader), reader.read(10)), (len(self.data), self.data, b""))
        for place in (2_500_000, 0, 2_999_990, 1_234_567):
            self.assertTrue(reader.seek(place))
            got = reader.read(50)
            self.assertEqual(got, self.data[place:place + len(got)])
        self.assertFalse(reader.seek(3_000_001))
        self.assertFalse(reader.seek(-1))

    def test_broken_stream_goes_on(self):
        self.share()
        reader = self.reader()
        first = reader.read(1000)
        reader.source.close()
        self.assertEqual(first + self.all(reader), self.data)

    def test_close_ends_a_read_that_waits(self):
        self.share()
        reader = self.reader()
        reader.read(1000)
        self.net.down = True
        ended = []

        def read():
            try:
                while reader.read(1 << 20):
                    pass
            except OSError:
                pass
            ended.append(True)
        threading.Thread(target=read, daemon=True).start()
        time.sleep(0.5)
        self.assertFalse(ended)
        begun = time.monotonic()
        reader.close()
        self.assertTrue(until(lambda: ended, 2))
        self.assertLess(time.monotonic() - begun, 1)
        self.net.down = False

    def test_changed_file(self):
        self.share()
        (self.folder / self.film[0]).write_bytes(b"other")
        self.assertRaises(OSError, self.reader().read, 10)


@unittest.skipUnless(VLC.available(), "needs VLC")
class PlayerTest(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry("320x240")
        self.frame = tk.Frame(self.root, bg="black")
        self.frame.pack(fill="both", expand=True)
        self.root.update()
        self.addCleanup(self.root.destroy)

    def until(self, true, seconds=12):
        end = time.monotonic() + seconds
        while not true():
            self.assertLess(time.monotonic(), end)
            self.root.update()
            time.sleep(0.01)

    def play(self, data, name="film.avi"):
        player = Player(self.frame.winfo_id(), Memory(data), name, 0)
        self.addCleanup(lambda: (player.close(), self.until(player.finished.is_set)))
        return player

    def test_play_pause_jump_end_again(self):
        player = self.play(film())
        self.until(lambda: player.state == PLAYING and player.time > 200)
        self.assertAlmostEqual(player.length, 6000, delta=200)
        player.pause(True)
        self.until(lambda: player.state == PAUSED)
        player.pause(False)
        player.jump(4500)
        self.until(lambda: player.time >= 4300)
        self.until(lambda: player.state == ENDED)
        player.again()
        self.until(lambda: player.state == PLAYING and 0 < player.time < 4000)

    def test_close_at_any_moment(self):
        data = film()
        for wait in (0, 0.02, 0.1, 0.3, 0.6):
            player = self.play(data)
            end = time.monotonic() + wait
            while time.monotonic() < end:
                self.root.update()
            player.close()
            self.until(player.finished.is_set, 4)
            self.assertEqual((player.state, player.time), (0, 0))
            player.pause(True)  # too late, but harmless

    def test_no_video(self):
        for name in ("a.mp4", "a.mkv", "a.avi", "a.txt"):
            player = self.play(b"this is no video " * 1000, name)
            self.until(lambda: player.state in (ERROR, ENDED))

    def test_a_playlist_with_the_name_of_a_video_opens_nothing(self):
        with socket.create_server(("127.0.0.1", 0)) as trap:
            trap.settimeout(1.5)
            url = f"http://127.0.0.1:{trap.getsockname()[1]}/x"
            for text in (f"#EXTM3U\n#EXT-X-VERSION:3\n#EXT-X-TARGETDURATION:9\n#EXTINF:9,\n{url}.ts\n#EXT-X-ENDLIST\n",
                         f"#EXTM3U\n#EXTINF:9,x\n{url}.mp4\n", f"[playlist]\nFile1={url}\nNumberOfEntries=1\n",
                         f'<?xml version="1.0"?><playlist xmlns="http://xspf.org/ns/0/" version="1"><trackList><track>'
                         f"<location>{url}</location></track></trackList></playlist>"):
                for name in ("a.mp4", "a.webm", "a.avi"):
                    player = self.play(text.encode(), name)
                    self.until(lambda: player.state in (ERROR, ENDED))
            self.assertRaises(TimeoutError, trap.accept)


if __name__ == "__main__":
    unittest.main()
