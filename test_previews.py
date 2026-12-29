"""The gallery: previews through simulated routers, and pictures that mean harm."""
import io
import os
import pathlib
import struct
import tempfile
import time
import unittest

import previews
from files import NO_PEEK, PEEK, PEEKED, Files, NoAnswer
from previews import BIG, MAX_WAITING, SMALL, NoPreview, Previews, Stale, make_preview, media_kind, read_preview
from test_punch import Connected, Net, Side, until

try:
    from PIL import Image
except ImportError:
    Image = None


def photo(width=1200, height=800, form="JPEG", **options):
    image = Image.linear_gradient("L").resize((width, height)).convert("RGB")
    image.paste((255, 0, 0), (0, 0, width // 4, height // 4))  # the red corner shows how it is turned
    out = io.BytesIO()
    image.save(out, form, **options)
    return out.getvalue()


def opened(data):
    return Image.open(io.BytesIO(data))


@unittest.skipUnless(Image, "needs Pillow")
class PictureTest(unittest.TestCase):
    def test_sizes_and_formats(self):
        for form in ("JPEG", "PNG", "GIF", "WEBP", "BMP", "TIFF"):
            data = photo(form=form)
            self.assertEqual(opened(make_preview(io.BytesIO(data), False)).size, (SMALL, SMALL), form)
            self.assertEqual(opened(make_preview(io.BytesIO(data), True)).size, (1200, 800), form)
        self.assertEqual(opened(make_preview(io.BytesIO(photo(4000, 1000)), True)).size, (BIG, 400))

    def test_turned_and_without_private_details(self):
        exif = Image.Exif()
        exif[0x0112], exif[0x010F] = 6, "SecretCamera"        # turn right; maker
        exif.get_ifd(0x8825)[1] = "N"                         # GPS
        data = photo(exif=exif, comment=b"SecretComment")
        self.assertIn(b"SecretCamera", data)
        for big in (False, True):
            small = make_preview(io.BytesIO(data), big)
            self.assertFalse(b"Secret" in small or b"Exif" in small)
            self.assertFalse(opened(small).getexif())
        self.assertEqual(opened(small).size, (800, 1200))
        self.assertGreater(opened(small).getpixel((790, 10))[0], 200)  # the red corner is on the right now

    def test_transparent_becomes_white(self):
        out = io.BytesIO()
        Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(out, "PNG")
        self.assertGreater(min(opened(make_preview(out, True)).getpixel((5, 5))), 250)

    def test_broken_and_hostile_files_have_no_preview(self):
        good = photo()
        bomb = photo(10, 10, "PNG")
        bomb = bomb[:16] + struct.pack("!II", 60000, 60000) + bomb[24:]
        for bad in (b"", b"text", os.urandom(5000), good[:300], bomb, b"%!PS-Adobe-3.0 EPSF-3.0\n",
                    b"<svg xmlns='http://www.w3.org/2000/svg'/>"):
            self.assertEqual(make_preview(io.BytesIO(bad), False), b"", bad[:20])

    def test_what_the_peer_sends_is_checked(self):
        good = photo(300, 200)
        self.assertTrue(read_preview(good, (100, 100)).startswith(b"P6 100 67 255\n"))
        self.assertTrue(read_preview(good, (90, 90), True).startswith(b"P6 90 90 255\n"))
        self.assertTrue(read_preview(good, (100, 100), zoom=1.2).startswith(b"P6 100 80 255\n"))
        for middle in ((0, 0), (1, 1), (-5, 9)):
            self.assertTrue(read_preview(good, (100, 100), zoom=4, middle=middle).startswith(b"P6 100 100 255\n"))
        for bad in (b"", b"x", photo(form="PNG"), photo(BIG + 1, 10), good[:200], os.urandom(3000)):
            self.assertIsNone(read_preview(bad, (100, 100)))

    def test_kinds(self):
        self.assertEqual([media_kind(n) for n in ("a.JPG", "b/c.heic", "x.mp4", "a.txt", "jpg", "a.jpg.exe")],
                         ["photo", "photo", "video", "", "", ""])


class PreviewsTest(Connected):
    def share(self, content, **net):
        folders = []
        for _ in range(2):
            temporary = tempfile.TemporaryDirectory()
            self.addCleanup(temporary.cleanup)
            folders.append(pathlib.Path(temporary.name).resolve())
        for name, data in content.items():
            (folders[0] / name).write_bytes(data)
        self.net = Net(**net)
        self.sides = [Side(self.net, f"8.0.0.{i + 1}", "cone", folder=f) for i, f in enumerate(folders)]
        self.folder = folders[0]
        self.near, self.far = (Previews(side.link.files) for side in self.sides)
        self.assertTrue(self.connect(*self.sides, 15))
        self.files = self.sides[1].link.files
        self.number, listed = self.files.list()
        self.at = {file[0]: i for i, file in enumerate(listed)}

    @unittest.skipUnless(Image, "needs Pillow")
    def test_through_the_link_with_loss(self):
        self.share({"a.jpg": photo(3000, 2000), "b.png": photo(form="PNG")}, loss=0.05, copies=2)
        for name in self.at:
            self.assertEqual(opened(self.far.fetch(self.number, self.at[name], False)).size, (SMALL, SMALL))
        self.assertEqual(opened(self.far.fetch(self.number, self.at["a.jpg"], True)).size, (1600, 1067))
        self.assertEqual(self.near.worker is not None, True)

    @unittest.skipUnless(Image, "needs Pillow")
    def test_while_a_download_runs(self):
        big = os.urandom(5_000_000)
        self.share({"a.jpg": photo(), "big.bin": big})
        import threading
        download = threading.Thread(target=self.files.get, args=("big.bin",))
        download.start()
        self.assertTrue(until(lambda: self.files.current[0] != self.number))
        self.assertRaises(Stale, self.far.fetch, self.number, self.at["a.jpg"], False)
        self.assertTrue(self.far.fetch(self.files.current[0], self.at["a.jpg"], False))
        download.join(20)
        self.assertEqual((self.sides[1].link.files.inbox / "big.bin").read_bytes(), big)

    def test_only_listed_photos(self):
        self.share({"note.txt": b"private text", "fake.jpg": b"private text"})
        for name in self.at:
            self.assertRaises(NoPreview, self.far.fetch, self.number, self.at[name], True)
        self.assertRaises(Stale, self.far.fetch, self.number, 99, False)
        self.assertRaises(Stale, self.far.fetch, self.number ^ 1, 0, False)

    @unittest.skipUnless(Image, "needs Pillow")
    def test_changed_after_the_list(self):
        self.share({"a.jpg": photo()})
        (self.folder / "a.jpg").write_bytes(photo(10, 10))
        self.assertRaises(NoPreview, self.far.fetch, self.number, 0, False)

    def test_old_version_never_answers(self):
        self.share({"a.jpg": b"x"})
        self.sides[0].link.files.previews = None
        real, Previews.SILENCE = Previews.SILENCE, 1
        self.addCleanup(setattr, Previews, "SILENCE", real)
        self.assertRaises(NoAnswer, self.far.fetch, self.number, 0, False)

    def test_hostile_requests(self):
        self.share({f"{i}.jpg": b"x" for i in range(100)})
        self.near.worker = True  # nobody works, so the line grows
        for i in range(100):
            self.near.receive(PEEK, struct.pack("!IIIBI", i, self.near.files.share.number, i, 0, 0))
        self.assertEqual((len(self.near.asked), self.near.work.qsize()), (MAX_WAITING, MAX_WAITING))
        for _ in range(3000):
            self.near.receive(PEEK, os.urandom(ord(os.urandom(1)) % 40))
        self.assertLessEqual(self.near.work.qsize(), MAX_WAITING)

    def test_hostile_answers(self):
        self.share({"a.jpg": b"x"})
        for answer in (b"", b"\0\0\0\0x", struct.pack("!I", 2 ** 32 - 1) + b"x" * 1100, struct.pack("!I", 5000) + b"x"):
            self.near.receive = lambda kind, body: self.near._reply(PEEKED, body[:4] + answer)
            self.assertRaises(NoPreview, self.far.fetch, self.number, 0, False)
        self.near.receive = lambda kind, body: self.near._reply(NO_PEEK, body[:4])
        self.assertRaises(NoPreview, self.far.fetch, self.number, 0, False)


if __name__ == "__main__":
    unittest.main()
