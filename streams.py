"""Web servers of one device, opened on the other, through the encrypted link.

The offering device connects only to itself (127.0.0.1 or ::1), and only to
ports its owner offered to this one peer. The visiting device listens only on
127.0.0.1, so nobody else on its network can use the tunnel.

Every browser connection is one stream. The link may lose packets, so a stream
numbers its bytes, the receiver says what arrived, and the rest is sent again.
One thread owns everything here; other threads leave it notes (`_later`).
"""
import collections
import errno
import json
import random
import re
import selectors
import socket
import struct
import sys
import threading
import time

from version import VERSION

OPEN, SEGMENT, ARRIVED, RESET, ASK, OFFERS = 10, 11, 12, 13, 14, 15
KINDS = (OPEN, SEGMENT, ARRIVED, RESET, ASK, OFFERS)

SEGMENT_SIZE = 1100
WINDOW = 512 * 1024      # bytes a receiver takes before its local program reads them
SEND_BUFFER = 512 * 1024
MAX_STREAMS = 64
MAX_RANGES = 32
MAX_OFFERS = 20
RATE_MIN, RATE_MAX = 4, 256  # packets on the way, all streams together
REORDER = 8              # a packet is lost when one sent this much later has arrived
OPEN_FOR = 15
ASK_EVERY = 5

END = 1                  # flag: the sender has nothing more


class Stream:
    def __init__(self, number, sock, port, ours):
        self.number, self.sock, self.port, self.ours = number, sock, port, ours
        self.ready = False          # the local connection stands
        self.accepted = not ours    # the peer has answered our OPEN
        self.born = self.last_open = 0.0
        self.addresses = []
        # sending
        self.unsent, self.next, self.limit = bytearray(), 0, 0
        self.waiting = {}           # offset -> [data, ends, time sent, order, sent again]
        self.lost = []
        self.local_end = self.end_sent = self.end_arrived = False
        self.unarrived = 0
        self.last_probe = 0.0
        # receiving
        self.expected, self.early, self.outbox = 0, {}, bytearray()
        self.end_at, self.closed_out, self.dirty, self.told_limit = None, False, False, 0

    @property
    def done(self):
        return self.end_arrived and self.closed_out


class Streams:
    def __init__(self, link, on_event):
        self.link, self.on_event = link, on_event
        self.offers = {}        # port -> name, for this peer only
        self.streams, self.gone = {}, {}
        self.media = None       # MediaShare: answers streams to port 0, which no real server has
        self.listeners = {}     # port of the peer -> listening socket
        self.inbox, self.notes = collections.deque(), collections.deque()
        self.selector = selectors.DefaultSelector()
        self._bell, self._ringer = socket.socketpair()
        self._bell.setblocking(False)
        self._ringer.setblocking(False)
        self.selector.register(self._bell, selectors.EVENT_READ, None)
        self.rung = False
        self.session = None
        self.rate, self.slow_start, self.order, self.newest = 16.0, True, 0, -1
        self.round_trip, self.jitter, self.last_cut, self.patience = 0.1, 0.05, 0.0, 1
        self.next_ask, self.answered, self.told = 0.0, False, {}
        self.paused = False
        self.version = None  # of the peer's app
        link.streams = self
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    # -------------------------------------------------------- from other threads

    def _ring(self):
        if not self.rung:
            self.rung = True
            try:
                self._ringer.send(b"x")
            except OSError:
                pass

    def _later(self, work, *arguments):
        self.notes.append((work, arguments))
        self._ring()

    def receive(self, kind, body):
        """A genuine packet, from the link's thread."""
        if len(self.inbox) < 4096:  # if full it counts as lost and comes again
            self.inbox.append((kind, body))
            self._ring()

    def set_offers(self, offers):
        """{port: name} this peer may use. Connections to other ports end now."""
        self._later(self._set_offers, dict(offers))

    def listen(self, port):
        """Opens the peer's port here, for this computer only. Returns our port."""
        old = self.listeners.get(port)
        if old:
            return old.getsockname()[1]
        for candidate in ({80: 8080, 443: 8443}.get(port, port), 0):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if sys.platform == "win32":  # never share a port with another program
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", candidate))
                sock.listen(64)
                break
            except OSError:
                sock.close()
                if not candidate:
                    raise
        sock.setblocking(False)
        self.listeners[port] = sock
        self._later(self.selector.register, sock, selectors.EVENT_READ, port)
        return sock.getsockname()[1]

    def connect(self, port):
        """A socket to a port of the peer, for our own use. Closed at once if it cannot be."""
        ours, inner = socket.socketpair()
        self._later(self._begin, inner, port)
        return ours

    # ------------------------------------------------------------------ the loop

    def _run(self):
        try:
            while self.link.state != "closed":
                for key, mask in self.selector.select(self._wait()):
                    if key.data is None:
                        try:
                            self._bell.recv(64)
                        except OSError:
                            pass
                        self.rung = False  # only now: a ring before this is served below
                    elif isinstance(key.data, int):
                        self._visitor(key.fileobj, key.data)
                    elif key.data.number in self.streams:
                        self._local(key.data, mask)
                if self.link.session != self.session:  # new keys: the old streams are history
                    self.session = self.link.session
                    for stream in list(self.streams.values()):
                        self._drop(stream)
                    self.gone.clear()
                    self.answered, self.next_ask = False, 0.0
                    self.number = 0x80000000 if self.link.initiator else 0
                while self.notes:
                    work, arguments = self.notes.popleft()
                    work(*arguments)
                for _ in range(min(len(self.inbox), 256)):
                    self._packet(*self.inbox.popleft())
                now = time.monotonic()
                if self.link.state == "connected":
                    if self.paused:
                        self._after_pause(now)
                    self._timers(now)
                    self._transmit(now)
                    self._tell_arrived()
                else:
                    self.paused = True
                for stream in list(self.streams.values()):
                    self._watch(stream)
        finally:
            for stream in list(self.streams.values()):
                self._drop(stream)
            for sock in list(self.listeners.values()):
                sock.close()
            self.selector.close()
            self._bell.close()
            self._ringer.close()

    def _wait(self):
        if self.inbox or self.notes:
            return 0
        if any(s.waiting or not s.accepted for s in self.streams.values()):
            return 0.02
        return 0.25

    def _send(self, kind, body):
        with self.link.lock:
            if self.link.state == "connected":
                self.link._send(bytes([kind]) + body)

    # ------------------------------------------------------------- local programs

    def _visitor(self, listener, port):
        """A program on this computer, normally the browser, connects."""
        try:
            sock = listener.accept()[0]
        except OSError:
            return
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._begin(sock, port)

    def _begin(self, sock, port):
        if len(self.streams) >= MAX_STREAMS or self.link.state not in ("connected", "reconnecting"):
            sock.close()
            return
        sock.setblocking(False)
        self.number = (self.number & 0x80000000) | (self.number + 1 & 0x7FFFFFFF)
        stream = Stream(self.number, sock, port, True)
        stream.ready, stream.born = True, time.monotonic()
        self.streams[stream.number] = stream

    def _connect(self, stream):
        """To our own web server. Tries IPv4, then IPv6."""
        while stream.addresses:
            family, address = stream.addresses.pop(0)
            sock = socket.socket(family, socket.SOCK_STREAM)
            sock.setblocking(False)
            error = sock.connect_ex((address, stream.port))
            if error in (0, errno.EINPROGRESS, errno.EWOULDBLOCK, getattr(errno, "WSAEWOULDBLOCK", 0)):
                stream.sock = sock
                return
            sock.close()
        stream.sock = None
        self._tell_once(("empty", stream.port), "log",
                        f"nothing answers on our port {stream.port}: start the web server first")
        self._abort(stream)

    def _local(self, stream, mask):
        if not stream.ready:
            if stream.sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR):
                self._forget_socket(stream)
                self._connect(stream)
                return
            try:
                stream.sock.getpeername()
            except OSError:
                return  # not yet
            stream.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            stream.ready = True
        try:
            if mask & selectors.EVENT_READ and self._wants_read(stream):
                data = stream.sock.recv(65536)
                if data:
                    stream.unsent += data
                else:
                    stream.local_end = True
            if mask & selectors.EVENT_WRITE:
                self._write_out(stream)
        except (BlockingIOError, InterruptedError):
            pass
        except OSError:
            self._abort(stream)

    def _write_out(self, stream):
        if stream.outbox:
            sent = stream.sock.send(memoryview(stream.outbox)[:262144])
            del stream.outbox[:sent]
            if self._limit(stream) - stream.told_limit >= WINDOW // 4:
                stream.dirty = True
        if not stream.outbox and stream.end_at == stream.expected and not stream.closed_out:
            stream.closed_out = stream.dirty = True
            stream.sock.shutdown(socket.SHUT_WR)

    def _wants_read(self, stream):
        return stream.ready and stream.accepted and not stream.local_end \
            and len(stream.unsent) + stream.unarrived < SEND_BUFFER

    def _watch(self, stream):
        """Asks the system only for what we can use, otherwise it would wake us all the time."""
        if stream.number not in self.streams:
            return
        if stream.done:
            self._remember(stream)
            self._drop(stream)
            return
        events = 0
        if self._wants_read(stream):
            events |= selectors.EVENT_READ
        if not stream.ready or stream.outbox or (stream.end_at == stream.expected and not stream.closed_out):
            events |= selectors.EVENT_WRITE
        try:
            known = self.selector.get_key(stream.sock)
        except KeyError:
            if events:
                self.selector.register(stream.sock, events, stream)
            return
        if not events:
            self.selector.unregister(stream.sock)
        elif known.events != events:
            self.selector.modify(stream.sock, events, stream)

    def _forget_socket(self, stream):
        if stream.sock:
            try:
                self.selector.unregister(stream.sock)
            except (KeyError, ValueError):
                pass
            stream.sock.close()
            stream.sock = None

    def _drop(self, stream):
        self._forget_socket(stream)
        self.streams.pop(stream.number, None)

    def _abort(self, stream):
        for _ in range(2):
            self._send(RESET, struct.pack("!I", stream.number))
        self._drop(stream)

    # ------------------------------------------------------------ from the peer

    def _packet(self, kind, body):
        if kind == ASK:
            self._their_version(body)
            names = [[name, port] for port, name in sorted(self.offers.items())[:MAX_OFFERS]]
            self._send(OFFERS, json.dumps(names, ensure_ascii=False).encode())
        elif kind == OFFERS:
            self._their_offers(body)
        elif len(body) >= 4:
            number = struct.unpack("!I", body[:4])[0]
            stream = self.streams.get(number)
            if kind == OPEN:
                self._opened(number, stream, body)
            elif kind == RESET:
                if stream:
                    self._drop(stream)
            elif not stream:
                if number in self.gone:
                    if kind == SEGMENT:  # our last word got lost
                        self._send(ARRIVED, self.gone[number][0])
                else:
                    self._send(RESET, body[:4])
            elif kind == SEGMENT and len(body) >= 13:
                self._segment(stream, *struct.unpack("!QB", body[4:13]), body[13:])
            elif kind == ARRIVED and len(body) >= 21 and (len(body) - 21) % 16 == 0:
                self._arrived(stream, body)

    def _their_version(self, body):
        text = body[:16].decode("ascii", "replace")
        version = text if re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,2}", text, re.ASCII) else "older than 1.3"
        if version != self.version:
            self.version = version
            self.on_event("version", version)

    def _their_offers(self, body):
        try:
            offers = {}
            for name, port in json.loads(body)[:MAX_OFFERS]:
                if type(port) is not int or not 0 < port < 65536 or not isinstance(name, str):
                    raise ValueError
                offers[port] = "".join(c if c.isprintable() else "?" for c in name[:32])
        except (ValueError, TypeError, KeyError):
            return
        self.answered = True
        self.on_event("offers", offers)

    def _set_offers(self, offers):
        self.offers = offers
        for stream in list(self.streams.values()):
            if not stream.ours and stream.port and stream.port not in offers:
                self._abort(stream)

    def _opened(self, number, stream, body):
        if len(body) != 6 or number in self.gone:
            return
        if stream:
            if not stream.ours:
                stream.dirty = True  # our answer got lost
            return
        port = struct.unpack("!H", body[4:])[0]
        if bool(number & 0x80000000) == bool(self.link.initiator):
            return  # a number only we may give out
        if port == 0 and self.media and len(self.streams) < MAX_STREAMS:
            stream = self.streams[number] = Stream(number, None, port, False)
            stream.sock, theirs = socket.socketpair()
            stream.sock.setblocking(False)
            stream.ready = stream.dirty = True
            self.media.serve(theirs)
            return
        if port not in self.offers or len(self.streams) >= MAX_STREAMS:
            if port not in self.offers:
                self._tell_once(("refused", port), "log",
                                f"REFUSED: the peer tried our port {port}, which is not offered to it")
            self._send(RESET, body[:4])
            return
        stream = self.streams[number] = Stream(number, None, port, False)
        stream.dirty = True
        # Our own listener on that port would lead back to the peer, round and round.
        ours = any(sock.getsockname()[1] == port for sock in self.listeners.values())
        stream.addresses = [(socket.AF_INET, "127.0.0.1")] * (not ours) \
            + [(socket.AF_INET6, "::1")] * socket.has_ipv6
        self._tell_once(("visit", port), "log", f"the other side is using our web server "
                                                f"{self.offers[port]} (port {port})")
        self._connect(stream)

    def _tell_once(self, what, kind, text):
        """At most one line a minute for the same thing."""
        now = time.monotonic()
        if now - self.told.get(what, -60) >= 60:
            if len(self.told) > 100:
                self.told.clear()
            self.told[what] = now
            self.on_event(kind, text)

    def _limit(self, stream):
        """The offset up to which we have room."""
        return stream.expected - len(stream.outbox) + WINDOW

    def _segment(self, stream, offset, flags, data):
        stream.dirty = True
        end = offset + len(data)
        if len(data) > SEGMENT_SIZE or end > max(self._limit(stream), stream.told_limit):
            return
        if flags & END:
            if stream.end_at not in (None, end) or end < stream.expected:
                self._abort(stream)
                return
            stream.end_at = end
        if data and offset >= stream.expected and offset not in stream.early \
                and len(stream.early) < WINDOW // 256:
            stream.early[offset] = data
            while (piece := stream.early.pop(stream.expected, None)) is not None:
                stream.outbox += piece
                stream.expected += len(piece)
        if stream.end_at is not None and stream.expected > stream.end_at:
            self._abort(stream)

    def _summary(self, stream):
        stream.told_limit = max(stream.told_limit, self._limit(stream))
        ended = stream.end_at is not None and stream.expected == stream.end_at
        body = struct.pack("!IBQQ", stream.number, END if ended else 0, stream.expected, stream.told_limit)
        ranges = []
        for offset in sorted(stream.early):
            end = offset + len(stream.early[offset])
            if ranges and ranges[-1][1] == offset:
                ranges[-1][1] = end
            elif len(ranges) == MAX_RANGES:
                break
            else:
                ranges.append([offset, end])
        return body + b"".join(struct.pack("!QQ", *r) for r in ranges)

    def _tell_arrived(self):
        for stream in list(self.streams.values()):
            if stream.dirty:
                stream.dirty = False
                self._send(ARRIVED, self._summary(stream))

    def _remember(self, stream):
        """The peer may ask once more after we are finished."""
        now = time.monotonic()
        summary = self._summary(stream)
        self._send(ARRIVED, summary)
        self.gone[stream.number] = summary, now
        for number in [n for n, (_, then) in self.gone.items() if now - then > 30][:100]:
            del self.gone[number]

    # ----------------------------------------------------------------- sending

    def _arrived(self, stream, body):
        now = time.monotonic()
        flags, expected, limit = struct.unpack("!BQQ", body[4:21])
        if expected > stream.next:
            self._abort(stream)  # it claims bytes we never sent
            return
        stream.accepted = True
        stream.limit = max(stream.limit, limit)
        ranges = list(struct.iter_unpack("!QQ", body[21:]))[:MAX_RANGES]
        for offset, (data, ends, sent, order, again) in list(stream.waiting.items()):
            end = offset + len(data)
            if ends and not data:
                there = bool(flags & END)
            else:
                there = end <= expected or any(a <= offset and end <= b for a, b in ranges)
                there = there and (not ends or bool(flags & END) or end > expected)
            if not there:
                continue
            del stream.waiting[offset]
            stream.unarrived -= len(data)
            self.newest, self.patience = max(self.newest, order), 1
            if ends:
                stream.end_arrived = bool(flags & END)
                if not stream.end_arrived:  # the data is there, the end not yet read in order
                    stream.waiting[end] = [b"", True, now, order, True]
            if not again:
                sample = now - sent
                self.jitter += (abs(sample - self.round_trip) - self.jitter) / 4
                self.round_trip += (sample - self.round_trip) / 8
            if self.slow_start:
                self.rate = min(RATE_MAX, self.rate + 1)
            else:
                self.rate = min(RATE_MAX, self.rate + 1 / self.rate)

    def _slower(self, now, factor):
        """Once per round trip, however many packets of it were lost."""
        if now - self.last_cut > self.round_trip:
            self.last_cut, self.slow_start = now, False
            self.rate = max(RATE_MIN, self.rate * factor)

    def _timers(self, now):
        if now >= self.next_ask:
            self.next_ask = now + (ASK_EVERY if self.answered else 1)
            self._send(ASK, VERSION.encode())  # apps before 1.3 sent nothing here
        late = max(0.15, self.round_trip + 4 * self.jitter) * self.patience
        timed_out = False
        for stream in list(self.streams.values()):
            if not stream.accepted:
                if now - stream.born > OPEN_FOR:
                    self._abort(stream)
                elif now - stream.last_open > max(0.2, 2 * self.round_trip):
                    stream.last_open = now
                    self._send(OPEN, struct.pack("!IH", stream.number, stream.port))
                continue
            for offset, piece in stream.waiting.items():
                if offset in stream.lost:
                    continue
                if piece[3] < self.newest - REORDER:
                    stream.lost.append(offset)
                    self._slower(now, 0.7)
                elif now - piece[2] > late:
                    stream.lost.append(offset)
                    timed_out = True
            blocked = stream.unsent and stream.next >= stream.limit and not stream.waiting
            if blocked and now - stream.last_probe > 0.5:
                stream.last_probe = now  # "is there room again?"
                self._send(SEGMENT, struct.pack("!IQB", stream.number, stream.next, 0))
        if timed_out:
            self._slower(now, 0.5)
            self.patience = min(self.patience * 2, 8)

    def _after_pause(self, now):
        """The link is back: everything on the way is taken for lost."""
        self.paused = False
        self.rate, self.slow_start, self.patience = 16.0, True, 1
        for stream in self.streams.values():
            stream.lost = list(stream.waiting)
            stream.dirty = True
            stream.born = now

    def _transmit(self, now):
        room = int(self.rate) - sum(len(s.waiting) - len(s.lost) for s in self.streams.values())
        active = [s for s in self.streams.values() if s.accepted]
        random.shuffle(active)  # no stream is always first
        while room > 0 and active:
            for stream in list(active):
                if room <= 0:
                    break
                if stream.lost:
                    offset = stream.lost.pop(0)
                    piece = stream.waiting.get(offset)
                    if piece is None:
                        continue  # it arrived after all
                    piece[4] = True
                elif stream.unsent and stream.next < stream.limit:
                    size = min(SEGMENT_SIZE, stream.limit - stream.next)
                    data = bytes(stream.unsent[:size])
                    del stream.unsent[:size]
                    ends = stream.local_end and not stream.unsent
                    offset = stream.next
                    piece = stream.waiting[offset] = [data, ends, now, 0, False]
                    stream.next += len(data)
                    stream.unarrived += len(data)
                    stream.end_sent = ends
                elif stream.local_end and not stream.unsent and not stream.end_sent:
                    offset = stream.next
                    piece = stream.waiting[offset] = [b"", True, now, 0, False]
                    stream.end_sent = True
                else:
                    active.remove(stream)
                    continue
                self.order += 1
                piece[2], piece[3] = now, self.order
                self._send(SEGMENT, struct.pack("!IQB", stream.number, offset, END if piece[1] else 0) + piece[0])
                room -= 1
