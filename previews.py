"""Small pictures of the photos in a shared folder, for a gallery.

The device that shares makes them, so nobody has to download whole photos just
to look at them. A preview is always a new JPEG: the place, the camera and
other details inside the original do not go along. The device that looks keeps
previews only in memory.

On a computer this needs Pillow. Without it everything else still works.
"""
import collections
import io
import queue
import struct
import threading

from files import NO_PEEK, PART_SIZE, PEEK, PEEKED, Puller, TransferError, clean

SMALL, BIG = 320, 1600       # a square for the grid, the longest side for one photo
MAX_PREVIEW = 3 * 2 ** 20    # bytes
MAX_PHOTO = 200 * 2 ** 20    # bytes; larger files get no preview
MAX_PIXELS = 60_000_000      # JPEG may have more, it is read at a smaller size
MAX_PIXELS_JPEG = 250_000_000
MAX_WAITING = 32
KEEP = 24
QUIET = 15                   # seconds without an answer; older versions never answer

PHOTOS = {"jpg", "jpeg", "jfif", "png", "gif", "webp", "bmp", "tif", "tiff", "heic", "heif", "avif", "dng"}
VIDEOS = {"mp4", "mov", "m4v", "mkv", "webm", "avi", "3gp"}
FORMATS = ("JPEG", "PNG", "GIF", "WEBP", "BMP", "TIFF")


def media_kind(name):
    """'photo', 'video' or '', by the end of the name. Only a good guess for the
    screen: whoever makes a preview looks at the content."""
    end = name.rpartition(".")[2].lower() if "." in name else ""
    return "photo" if end in PHOTOS else "video" if end in VIDEOS else ""


def pillow():
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return None
    Image.init()  # otherwise it knows some formats only later
    return Image, ImageOps


def make_preview(file, big):
    """A JPEG of an open picture file, or nothing if it is none we can read."""
    tools = pillow()
    if not tools:
        return b""
    Image, ImageOps = tools
    try:
        image = Image.open(file, formats=FORMATS)
        jpeg = image.format in ("JPEG", "MPO")
        if image.width * image.height > (MAX_PIXELS_JPEG if jpeg else MAX_PIXELS):
            return b""
        size = (BIG, BIG) if big else (SMALL, SMALL)
        if jpeg:  # reads it at 1/2, 1/4 or 1/8, much faster
            image.draft("RGB", size if big else (2 * SMALL, 2 * SMALL))
        image = ImageOps.exif_transpose(image)  # turned the way it was taken
        if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
            image.thumbnail((2 * BIG, 2 * BIG))
            image = image.convert("RGBA")
            image = Image.alpha_composite(Image.new("RGBA", image.size, "white"), image)
        image = image.convert("RGB")
        if big:
            image.thumbnail(size)
        else:
            image = ImageOps.fit(image, size)
        out = io.BytesIO()
        image.info = {}
        image.save(out, "JPEG", quality=82 if big else 72)
        return out.getvalue()
    except Exception:  # a broken picture can fail in any way; it only has no preview
        return b""


def read_preview(data, box, crop=False, zoom=1, middle=(0.5, 0.5)):
    """What came from the peer, as PPM for the window, or None. It must be a
    JPEG of a size we would have made ourselves. zoom: how much larger than the
    box, showing the part around middle (0 to 1, across and down)."""
    tools = pillow()
    if not tools:
        return None
    Image, ImageOps = tools
    try:
        image = Image.open(io.BytesIO(data), formats=("JPEG",))
        if max(image.size) > BIG or min(image.size) < 1:
            return None
        image = image.convert("RGB")
        if crop:
            image = ImageOps.fit(image, box)
        elif zoom > 1:
            scale = min(1, box[0] / image.width, box[1] / image.height) * zoom
            part = [min(side, room / scale) for side, room in zip(image.size, box)]
            left, top = (min(max(0, at * side - seen / 2), side - seen)
                         for at, side, seen in zip(middle, image.size, part))
            image = image.resize([max(1, round(seen * scale)) for seen in part],
                                 box=(left, top, left + part[0], top + part[1]))
        else:
            image.thumbnail(box)
        return b"P6 %d %d 255\n" % image.size + image.tobytes()
    except Exception:
        return None


class NoPreview(TransferError):
    pass


class Stale(TransferError):
    """The other side has a newer list than the one we asked from."""


class Previews(Puller):
    ANSWERS, REFUSAL, SILENCE = (PEEKED, NO_PEEK), NO_PEEK, QUIET

    def __init__(self, files):
        super().__init__(files.on_event)
        self.files = files
        self.lock = threading.Lock()
        self.made = collections.OrderedDict()   # (list, index, big) -> JPEG or b""
        self.asked = {}                         # the same -> the request that waits for it
        self.work, self.worker = queue.Queue(), None
        self.told = None
        files.previews = self

    @property
    def link(self):
        return self.files.link

    # ----------------------------------- the side that shares (the link's thread)

    def receive(self, kind, body):
        if kind != PEEK:
            self._answered(kind, body)
            return
        if len(body) != 17:
            return
        request, (number, index, big, offset) = body[:4], struct.unpack("!IIBI", body[4:])
        share = self.files.share
        if number != share.number or index >= len(share.files) or big > 1:
            self._reply(NO_PEEK, request + b"\1")
            return
        key = number, index, big
        with self.lock:
            data = self.made.get(key)
            if data is None:
                if key in self.asked or len(self.asked) < MAX_WAITING:
                    if key not in self.asked:
                        self.work.put((key, share.files[index]))
                    self.asked[key] = request, offset
                if not self.worker:
                    self.worker = threading.Thread(target=self._make, daemon=True)
                    self.worker.start()
                return
            self.made.move_to_end(key)
        self._answer(request, offset, data)

    def _answer(self, request, offset, data):
        if offset >= len(data):
            self._reply(NO_PEEK, request + b"\0")
        else:
            self._reply(PEEKED, request + struct.pack("!I", len(data)) + data[offset:offset + PART_SIZE])

    def _make(self):
        """One picture at a time, away from the link's thread: it takes a while."""
        while self.link.state != "closed":
            try:
                key, (name, size, changed) = self.work.get(timeout=1)
            except queue.Empty:
                continue
            data = b""
            if media_kind(name) and 0 < size <= MAX_PHOTO:
                try:
                    data = self.files.share.preview(name, size, changed, bool(key[2]))
                except (OSError, KeyError):
                    pass
            if len(data) > MAX_PREVIEW:
                data = b""
            if data and self.told != (key[2] and name):
                self.told = key[2] and name
                self.on_event("log", f"the other side is viewing {clean(name)}" if key[2]
                              else "the other side is looking at previews of our photos")
            with self.lock:
                self.made[key] = data
                while len(self.made) > KEEP:
                    self.made.popitem(last=False)
                request, offset = self.asked.pop(key)
            self._answer(request, offset, data)

    # ------------------------------------------------------- the side that looks

    def _refused(self, body):
        return Stale("the list changed") if body == b"\1" else NoPreview("no preview")

    def fetch(self, number, index, big):
        """The JPEG of file `index` in the peer's list `number`."""
        parts, total = {}, None

        def ask(i):
            return PEEK, struct.pack("!IIBI", number, index, big, i * PART_SIZE)

        def take(i, body):
            nonlocal total
            size = struct.unpack("!I", body[:4])[0] if len(body) > 4 else 0
            if total is None and i == 0 and 0 < size <= MAX_PREVIEW:
                total = size
            if size != total or len(body) - 4 != min(PART_SIZE, total - i * PART_SIZE):
                raise NoPreview("the other side sent a wrong preview")
            parts[i] = body[4:]
        self._pull(1, ask, PEEKED, take, False)
        count = -(-total // PART_SIZE)
        if count > 1:
            self._pull(count - 1, lambda i: ask(i + 1), PEEKED, lambda i, body: take(i + 1, body), False)
        return b"".join(parts[i] for i in range(count))
