"""Sharing one folder, read only, over the encrypted link.

The peer never sends us a path. It gets a numbered list and asks for "part of
file 7", so it cannot name anything outside the folder. Paths that the peer
sends in ITS list are checked before we save anything.

An unfinished download stays in hidden files next to the finished ones, with a
note of how far it got, and continues from there.
"""
import hashlib
import json
import os
import pathlib
import queue
import shutil
import struct
import threading
import time

LIST, LISTED, READ, PART, REFUSED = 5, 6, 7, 8, 9
PEEK, PEEKED, NO_PEEK = 16, 17, 18  # previews.py
PREVIEW_KINDS = (PEEK, PEEKED, NO_PEEK)
KINDS = (LIST, LISTED, READ, PART, REFUSED, *PREVIEW_KINDS)

PART_SIZE = 1100         # fits in one internet packet together with our headers
PAGE_SIZE = 1100
MAX_FILES = 10_000
MAX_NAME = 900           # bytes
RECEIVED = "received-from-"
UNFINISHED = ".unfinished-"
WANTED = ".unfinished-list.json"
SILENCE = 60             # seconds without an answer, on a working link, before giving up
NOTE_EVERY = 2           # seconds between notes of how far a download got
WINDOW_MIN, WINDOW_MAX = 4, 256

RESERVED = {"con", "prn", "aux", "nul", "conin$", "conout$",
            *(f"{device}{n}" for device in ("com", "lpt") for n in "0123456789\u00b9\u00b2\u00b3")}


class TransferError(Exception):
    pass


class NoAnswer(TransferError):
    pass


class Interrupted(TransferError):
    """The session is over. What we have is kept for the next one."""


def clean(text):
    """Hides control characters, so the peer cannot take over the terminal."""
    return "".join(c if c.isprintable() else "\N{REPLACEMENT CHARACTER}" for c in text)


def safe_name(name):
    """True if this relative path from the peer may be created, on any system."""
    if not name or len(name.encode("utf-8", "replace")) > MAX_NAME:
        return False
    for part in name.split("/"):
        if (not part or len(part) > 200 or part[0] in ". " or part[-1] in ". "
                or not part.isprintable() or any(c in '\\:*?"<>|' for c in part)
                or part.split(".")[0].rstrip().lower() in RESERVED):
            return False
    return True


def why_not_share(folder, key_home):
    """A reason not to share this folder, or None."""
    folder, key_home = folder.resolve(), key_home.resolve()
    if folder == pathlib.Path(folder.anchor):
        return "it is a whole drive"
    if folder == pathlib.Path.home().resolve() or folder in pathlib.Path.home().resolve().parents:
        return "it is your home folder, or contains it"
    if folder == key_home or folder in key_home.parents or key_home in folder.parents:
        return "it holds the secret key of this device"
    return None


class Share:
    """What we offer. Left out: hidden files, links, and what we received."""

    def __init__(self, root):
        self.root = root.resolve() if root else None
        self.number, self.files = int.from_bytes(os.urandom(4)), []
        self.opened = None  # (index, file object)

    def scan(self):
        """A new list for the peer. Numbers in the old one stop working."""
        self.close()
        self.number = (self.number + 1) % 2 ** 32
        self.files = self.look()
        return self.files

    def look(self):
        found = []
        folders = [""] if self.root else []
        while folders and len(found) < MAX_FILES:
            inside = folders.pop()
            try:
                entries = sorted(os.scandir(self.root / inside), key=lambda e: e.name)
            except OSError:
                continue
            for entry in entries:
                name = inside + entry.name
                if (entry.is_symlink() or getattr(entry, "is_junction", lambda: False)()
                        or name.startswith(RECEIVED) or not safe_name(name)):
                    continue
                try:
                    if entry.is_dir(follow_symlinks=False):
                        folders.append(name + "/")
                    elif entry.is_file(follow_symlinks=False) and len(found) < MAX_FILES:
                        info = os.stat(entry.path, follow_symlinks=False)
                        found.append((name, info.st_size, info.st_mtime_ns))
                except OSError:
                    continue
        return found

    def page(self, start):
        """number of this list, total, then as many (size, changed, name) as fit."""
        out = struct.pack("!II", self.number, len(self.files))
        for name, size, changed in self.files[start:]:
            data = name.encode()
            if len(out) + 18 + len(data) > PAGE_SIZE:
                break
            out += struct.pack("!QqH", size, changed, len(data)) + data
        return out

    def read(self, number, index, offset):
        """Bytes of a listed file, or None if it is gone, changed or unknown."""
        if number != self.number or index >= len(self.files):
            return None
        name, size, changed = self.files[index]
        if offset >= size:
            return None
        try:
            if not self.opened or self.opened[0] != index:
                self.close()
                self.opened = index, self.open(name)
            file = self.opened[1]
            if not self.same(file, size, changed):
                return None
            file.seek(offset)
            return file.read(min(PART_SIZE, size - offset))
        except OSError:
            self.close()
            return None

    def open(self, name):
        path = self.root / name
        if path.resolve() != path:
            raise OSError("it became a link after the scan")
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0) \
            | getattr(os, "O_NONBLOCK", 0)
        return os.fdopen(os.open(path, flags), "rb")

    def preview(self, name, size, changed, big):
        """A JPEG of a listed photo, or nothing."""
        from previews import make_preview
        with self.open(name) as file:
            return make_preview(file, big) if self.same(file, size, changed) else b""

    def open_whole(self, name, size, changed):
        """A listed file for somebody who reads it alone, or None if it changed."""
        file = self.open(name)
        if self.same(file, size, changed):
            return file
        file.close()
        return None

    def same(self, file, size, changed):
        info = os.fstat(file.fileno())
        return (info.st_size, info.st_mtime_ns) == (size, changed)

    def close(self):
        if self.opened:
            self.opened[1].close()
            self.opened = None


class Puller:
    """Asks the peer for numbered pieces and puts up with lost packets."""
    ANSWERS, REFUSAL, SILENCE = (LISTED, PART, REFUSED), REFUSED, 60

    def __init__(self, on_event):
        self.on_event = on_event
        self.answers = queue.Queue(4096)
        self.first, self.count = 0, 0  # ids of the requests we are waiting for

    def _answered(self, kind, body):
        """From the link's thread: an answer, if it is one we wait for."""
        if kind in self.ANSWERS and len(body) >= 4:
            position = (struct.unpack("!I", body[:4])[0] - self.first) % 2 ** 32
            if position < self.count:
                try:
                    self.answers.put_nowait((position, kind, body[4:]))
                except queue.Full:
                    pass  # it will be asked for again

    def _reply(self, kind, body):
        with self.link.lock:
            self.link._send(bytes([kind]) + body)

    def _refused(self, body):
        return TransferError("it changed or is no longer there, look at /ls again")

    def _pull(self, count, make, expected, handle, patient):
        """Asks for `count` things, several at once, again when one is lost.

        We set the pace: fewer at once after a loss, more while all is well.
        patient: wait while the link reconnects, instead of failing.
        """
        with self.link.lock:
            session = self.link.session
            self.first, self.count = (self.first + self.count) % 2 ** 32, count
            while not self.answers.empty():
                self.answers.get_nowait()
        pending, following, done = {}, 0, 0
        window, round_trip, last_cut = 16.0, 0.1, 0.0
        heard = next_check = time.monotonic()
        try:
            while done < count:
                now = time.monotonic()
                if self.link.session != session or self.link.state not in ("connected", "reconnecting"):
                    raise Interrupted("the connection ended")
                if self.link.state == "reconnecting":
                    if not patient:
                        raise TransferError("the link is reconnecting, try again soon")
                    time.sleep(0.05)
                    window, heard = 16.0, time.monotonic()
                    pending = {i: (0, True) for i in pending}  # ask for all of them again
                    continue
                if now - heard > self.SILENCE:
                    raise NoAnswer("the other side is not answering")
                send = []
                while following < count and len(pending) + len(send) < window:
                    send.append(following)
                    following += 1
                if now >= next_check:
                    next_check = now + 0.03
                    limit = min(2, max(0.15, 4 * round_trip))
                    late = [i for i, (sent, _) in pending.items() if now - sent > limit]
                    if late and now - last_cut > round_trip:
                        window, last_cut = max(WINDOW_MIN, window / 2), now
                    send += late[:int(window)]
                for i in send:
                    kind, body = make(i)
                    request = struct.pack("!I", (self.first + i) % 2 ** 32)
                    pending[i] = (now, i in pending)
                    with self.link.lock:
                        if self.link.state == "connected":
                            self.link._send(bytes([kind]) + request + body)
                try:
                    i, kind, body = self.answers.get(timeout=0.03)
                except queue.Empty:
                    continue
                if i not in pending:
                    continue  # a second copy
                if kind == self.REFUSAL:
                    raise self._refused(body)
                if kind != expected:
                    continue
                handle(i, body)
                heard = time.monotonic()
                sent, repeated = pending.pop(i)
                if not repeated:
                    round_trip += (heard - sent - round_trip) / 8
                window = min(WINDOW_MAX, window + 1 / window)
                done += 1
        finally:
            with self.link.lock:
                self.first, self.count = (self.first + self.count) % 2 ** 32, 0


class Files(Puller):
    """Answers the peer's requests, and makes ours. One download at a time.

    The phone app replaces `share`, `have` and `finish`, because Android gives
    out folders without giving their paths.
    """

    def __init__(self, root, inbox, on_event):
        super().__init__(on_event)
        self.share, self.inbox = Share(root), inbox
        self.link = self.previews = None
        self.current = None, []  # number and files of the newest list we got
        self.busy = threading.Lock()
        self.told = None

    # ---------------------------------------- socket thread, only genuine packets

    def receive(self, kind, body):
        if kind in PREVIEW_KINDS:
            if self.previews:
                self.previews.receive(kind, body)
            return
        if len(body) < 4:
            return
        request = body[:4]
        if kind == LIST and len(body) == 8:
            start = struct.unpack("!I", body[4:])[0]
            if start == 0:
                self.share.scan()
                self.told = None
            self._reply(LISTED, request + self.share.page(start))
        elif kind == READ and len(body) == 20:
            number, index, offset = struct.unpack("!IIQ", body[4:])
            data = self.share.read(number, index, offset)
            if data is None:
                self._reply(REFUSED, request)
                return
            if self.told != index:
                self.told = index
                name = clean(self.share.files[index][0])
                self.on_event("log", f"the other side is downloading {name}")
            self._reply(PART, request + data)
        else:
            self._answered(kind, body)

    # ------------------------------------------------------------- caller's thread

    def list(self):
        """The peer's files: (list number, [(name, size, time of change)])."""
        self._reserve()
        try:
            return self._list(patient=False)
        finally:
            self.busy.release()

    def _reserve(self):
        if not self.busy.acquire(blocking=False):
            raise TransferError("a download is running, wait until it is done")

    def _list(self, patient=True):
        files, number, total = [], None, 1
        while len(files) < total:
            page = []
            self._pull(1, lambda _: (LIST, struct.pack("!I", len(files))), LISTED,
                       lambda _, body: page.append(body), patient)
            body = page[0]
            try:
                this, total = struct.unpack("!II", body[:8])
                at, before = 8, len(files)
                while at < len(body):
                    size, changed, length = struct.unpack("!QqH", body[at:at + 18])
                    name = body[at + 18:at + 18 + length]
                    if len(name) != length:
                        raise ValueError
                    files.append((name.decode(), size, changed))
                    at += 18 + length
            except (struct.error, ValueError) as error:
                raise TransferError("the other side sent a broken list") from error
            if number is None:
                number = this
            if this != number:
                raise TransferError("the list changed meanwhile, try again")
            if total > MAX_FILES or len(files) > total or (len(files) == before and total > before):
                raise TransferError("the other side sent a broken list")
        self.current = number, files
        return number, files

    def get(self, wanted):
        """Downloads one file by name or number, or all with '*'."""
        self._reserve()
        try:
            number, files = self._list()
            names = [file[0] for file in files]
            if wanted == "*":
                chosen = names
            elif wanted in names:
                chosen = [wanted]
            elif wanted.isascii() and wanted.isdigit() and len(wanted) < 9 and 1 <= int(wanted) <= len(files):
                chosen = [names[int(wanted) - 1]]
            else:
                raise TransferError("no such file, look at /ls")
            self._get_all(number, files, chosen)
        finally:
            self.busy.release()

    def resume(self):
        """Continues what an earlier session did not finish."""
        with self.busy:
            try:
                wanted = json.loads((self.inbox / WANTED).read_text("utf-8"))
                assert isinstance(wanted, list)
            except (OSError, ValueError, AssertionError):
                return
            left = [name for name in wanted if isinstance(name, str) and safe_name(name)
                    and not self.have(name)]
            if left:
                self.on_event("log", f"continuing {len(left)} unfinished downloads")
            self._get_all(*self._list(), left)

    def have(self, name):
        return os.path.lexists(self.inbox / name)

    def finish(self, data_file, name):
        """Gives a complete download its real name. Returns where it is."""
        target = self.inbox.resolve() / name
        if not target.parent.resolve().is_relative_to(self.inbox.resolve()):
            raise TransferError("REFUSED, it would land outside the folder")
        target.parent.mkdir(parents=True, exist_ok=True)
        if os.path.lexists(target):
            raise TransferError("you already have it, delete your copy to get it again")
        os.rename(data_file, target)
        return str(target)

    def _failed(self, name, reason):
        self.on_event("failed", (name, reason))
        self.on_event("log", f"not saved: {clean(name)}: {reason}")

    def _get_all(self, number, files, chosen):
        self.inbox.mkdir(parents=True, exist_ok=True)
        # Written down first, so that a new session knows what is still missing.
        self._write(self.inbox / WANTED, json.dumps(chosen).encode())
        index = {file[0]: i for i, file in enumerate(files)}
        for name in chosen:
            try:
                if name not in index:
                    raise TransferError("the other side no longer has it")
                self._download(number, index[name], *files[index[name]])
            except Interrupted:
                self.on_event("log", f"interrupted: {clean(name)}, it continues after the next connection")
                raise
            except TransferError as error:
                self._failed(name, str(error))
            except OSError as error:
                self._failed(name, error.strerror or "disk problem")
        (self.inbox / WANTED).unlink(missing_ok=True)

    @staticmethod
    def _write(path, data):
        """All or nothing, so a crash leaves the old or the new note, never half."""
        temporary = path.with_name(path.name + ".new")
        temporary.write_bytes(data)
        os.replace(temporary, path)

    def _unfinished(self, root, name, size, changed):
        """(data file, note file, parts we already have) for this exact version."""
        def short(text):
            return hashlib.sha256(text.encode()).hexdigest()[:20]
        start = UNFINISHED + short(name) + "-"
        data = root / (start + short(f"{size} {changed} {PART_SIZE}"))
        note = data.with_name(data.name + ".parts")
        for old in root.glob(start + "*"):  # an older version of this file is no use
            if old not in (data, note):
                old.unlink()
        try:
            parts = int(note.read_bytes())
            if data.is_symlink() or not 0 <= parts * PART_SIZE <= data.stat().st_size:
                parts = 0
        except (OSError, ValueError):
            parts = 0
        return data, note, parts

    def _download(self, number, index, name, size, changed):
        if not safe_name(name):
            raise TransferError("REFUSED, its name is not safe")
        root = self.inbox.resolve()
        if self.have(name):
            raise TransferError("you already have it, delete your copy to get it again")
        data_file, note, have = self._unfinished(root, name, size, changed)
        if size - have * PART_SIZE > shutil.disk_usage(root).free - 100 * 2 ** 20:
            raise TransferError("not enough free space on this disk")
        count = -(-size // PART_SIZE)
        if have:
            self.on_event("log", f"{clean(name)}: continuing at {100 * have // count}%")
        else:
            data_file.unlink(missing_ok=True)
        started = noted = told = time.monotonic()
        self.on_event("progress", (name, 100 * have // max(count, 1)))
        first, early = have, set()  # parts [0, have) are complete; early: later ones
        with open(data_file, "r+b" if have else "xb") as file:
            def note_progress():
                file.flush()
                os.fsync(file.fileno())  # the note must never be ahead of the data
                self._write(note, str(have).encode())

            def save(i, data):
                nonlocal have, noted, told
                part = first + i
                if len(data) != min(PART_SIZE, size - part * PART_SIZE):
                    raise TransferError("the other side sent a wrong part")
                file.seek(part * PART_SIZE)
                file.write(data)
                early.add(part)
                while have in early:
                    early.remove(have)
                    have += 1
                now = time.monotonic()
                if now - told > 0.3:
                    told = now
                    self.on_event("progress", (name, 100 * have // count))
                if now - noted > NOTE_EVERY:
                    note_progress()
                    noted = now
            try:
                self._pull(count - first,
                           lambda i: (READ, struct.pack("!IIQ", number, index, (first + i) * PART_SIZE)),
                           PART, save, True)
            except TransferError:
                note_progress()
                raise
        place = self.finish(data_file, name)
        note.unlink(missing_ok=True)
        seconds = max(time.monotonic() - started, 0.001)
        speed = (size - first * PART_SIZE) / seconds / 1e6
        self.on_event("saved", (name, place))
        self.on_event("log", f"saved {place} ({size:,} bytes, {speed:.1f} MB/s)")
