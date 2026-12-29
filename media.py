"""Plays videos of a shared folder while they arrive, without downloading them.

The device that shares reads the file from any place on request, so jumping
works. The other device gives its player an address on 127.0.0.1 that carries a
random key. Both ends use a stream of streams.py with a port number that no
real port has; the request names a file by its number in the list, never by path.
"""
import http.server
import re
import secrets
import socket
import threading
import time
import urllib.parse

from files import clean
from previews import media_kind

MEDIA_PORT = 0
MAX_PLAYING = 8          # requests at the same time; a player uses one or two
BLOCK = 65536
TYPES = {"mp4": "video/mp4", "m4v": "video/mp4", "mov": "video/mp4", "webm": "video/webm",
         "mkv": "video/x-matroska", "avi": "video/x-msvideo", "3gp": "video/3gpp"}
YES, OLD_LIST, NO, BUSY = b"Y", b"O", b"N", b"B"


def _line(sock):
    line = b""
    while not line.endswith(b"\n"):
        new = sock.recv(1)
        if not new or len(line) > 80:
            raise OSError("no request")
        line += new
    return line


class MediaShare:
    """The side that shares. serve() gets a socket for each request."""

    def __init__(self, files, on_event):
        self.files, self.on_event = files, on_event
        self.places = threading.BoundedSemaphore(MAX_PLAYING)
        self.told = None

    def serve(self, sock):
        threading.Thread(target=self._serve, args=(sock,), daemon=True).start()

    def _serve(self, sock):
        place = False
        try:
            with sock:
                sock.settimeout(15)
                asked = re.fullmatch(rb"(\d{1,10}) (\d{1,6}) (\d{1,18}) (\d{1,18})\n", _line(sock))
                if not asked:
                    return
                # Only now: an answer to a request that nobody has read could get lost.
                place = self.places.acquire(blocking=False)
                if not place:
                    sock.sendall(BUSY)
                    return
                number, index, start, length = map(int, asked.groups())
                share = self.files.share
                files = share.files
                if number != share.number or index >= len(files):
                    sock.sendall(OLD_LIST)
                    return
                name, size, changed = files[index]
                file = share.open_whole(name, size, changed) \
                    if media_kind(name) == "video" and start + length <= size else None
                if not file:
                    sock.sendall(NO)
                    return
                if self.told != name:
                    self.told = name
                    self.on_event("log", f"the other side is playing {clean(name)}")
                with file:
                    file.seek(start)
                    sock.settimeout(None)  # a paused player may take its time
                    sock.sendall(YES)
                    while length:
                        data = file.read(min(BLOCK, length))
                        if not data:
                            return
                        sock.sendall(data)
                        length -= len(data)
        except (OSError, KeyError, ValueError):
            pass  # the player stopped, or the file is gone
        finally:
            if place:
                self.places.release()


class Reader:
    """A video of the peer like a file, for a player in this program. One thread
    reads and seeks; close() may come from another and ends a read that waits."""

    def __init__(self, server, file):
        self.server, self.file, self.size = server, file, file[1]
        self.place, self.source, self.closed = 0, None, False

    def _keep(self, sock):
        self.source = sock
        if self.closed:
            self._drop()
        return not self.closed

    def _drop(self):
        source, self.source = self.source, None
        if source:
            try:
                source.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            source.close()

    def seek(self, place):
        if self.closed or not 0 <= place <= self.size:
            return False
        if place != self.place:
            self._drop()
            self.place = place
        return True

    def read(self, length):
        """Some bytes, or none at the end."""
        length = min(length, self.size - self.place)
        for _ in range(3):  # a stream that broke is asked for again from here
            if self.closed or not length:
                break
            source = self.source or self.server.open(self.file, self.place, self.size - self.place, self._keep)
            if not source:
                break
            try:
                data = source.recv(length)
            except OSError:
                data = b""
            if data:
                self.place += len(data)
                return data
            self._drop()
        if length:
            raise OSError("the video does not arrive")
        return b""

    def close(self):
        self.closed = True
        self._drop()


class MediaServer:
    """The side that looks: a small web server for the player on this device."""

    def __init__(self, files, streams):
        self.files, self.streams = files, streams
        self.names, self.closed = {}, False    # key -> (name, size, changed)
        media = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 60

            def do_GET(self):
                media._answer(self, True)

            def do_HEAD(self):
                media._answer(self, False)

            def log_message(self, *_):
                pass

        class Server(http.server.ThreadingHTTPServer):
            daemon_threads = True

            def handle_error(self, *_):
                pass  # the player went away
        self.server = Server(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def address(self, file):
        key = next((key for key, known in self.names.items() if known == file), None)
        if not key:
            key = secrets.token_urlsafe(24)
            self.names[key] = file
        return f"http://{self.host}/{key}/{urllib.parse.quote(file[0].rpartition('/')[2])}"

    def close(self):
        if not self.closed:
            self.closed = True
            self.names.clear()
            threading.Thread(target=lambda: (self.server.shutdown(), self.server.server_close()), daemon=True).start()

    def open(self, file, start, length, keep=lambda sock: True):
        """A socket that brings these bytes, or None. keep(sock) hears of it before
        the first wait, and says whether anybody still wants it."""
        end = time.monotonic() + 8
        while time.monotonic() < end and not self.closed:
            number, listed = self.files.current
            if file not in listed:
                return None
            sock = self.streams.connect(MEDIA_PORT)
            if not keep(sock):
                return None
            try:
                sock.settimeout(90)  # longer than the link needs to come back
                sock.sendall(b"%d %d %d %d\n" % (number, listed.index(file), start, length))
                answer = sock.recv(1)
            except OSError:
                answer = b""
            if answer == YES:
                return sock
            sock.close()
            if answer not in (OLD_LIST, BUSY):
                return None
            time.sleep(0.3)  # a new list is on its way, or the player's last request is just ending
        return None

    def _answer(self, request, body):
        file = self.names.get(request.path.split("/")[1] if request.path.count("/") == 2 else "")
        # The host is checked, so no web page can get here under a name of its own.
        if not file or request.headers.get("Host") != self.host:
            request.send_error(404)
            return
        size, start, code = file[1], 0, 200
        stop = size
        wanted = re.fullmatch(r"bytes=(\d{0,18})-(\d{0,18})", request.headers.get("Range", ""), re.ASCII)
        if wanted and any(wanted.groups()):
            first, last = wanted.groups()
            start = int(first) if first else max(0, size - int(last))
            stop = min(size, int(last) + 1) if first and last else size
            code = 206
            if start >= stop:
                request.send_response(416)
                request.send_header("Content-Range", f"bytes */{size}")
                request.send_header("Content-Length", "0")
                request.end_headers()
                return
        source = self.open(file, start, stop - start) if body and size else None
        if body and size and not source:
            request.send_error(502)
            return
        request.send_response(code)
        request.send_header("Content-Type", TYPES.get(file[0].rpartition(".")[2].lower(), "application/octet-stream"))
        request.send_header("Content-Length", str(stop - start))
        request.send_header("Accept-Ranges", "bytes")
        if code == 206:
            request.send_header("Content-Range", f"bytes {start}-{stop - 1}/{size}")
        # Whatever the file really is, a browser treats it as a video and nothing else.
        request.send_header("X-Content-Type-Options", "nosniff")
        request.send_header("Content-Security-Policy", "default-src 'none'; media-src 'self'; style-src 'unsafe-inline'")
        request.send_header("Cross-Origin-Resource-Policy", "same-origin")
        request.send_header("Cache-Control", "no-store")
        request.end_headers()
        if not source:
            return
        with source:
            left = stop - start
            request.connection.settimeout(None)  # paused
            while left:
                data = source.recv(min(BLOCK, left))
                if not data:
                    request.close_connection = True  # the player notices and asks again from there
                    return
                request.wfile.write(data)
                left -= len(data)
            request.connection.settimeout(request.timeout)
