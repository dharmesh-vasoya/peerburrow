"""A very small MQTT 3.1.1 client over TLS: subscribe, publish, nothing else.

The server is not trusted. It only carries sealed messages (see meet.py).
"""
import os
import select
import socket
import ssl
import struct
import threading
import time

MAX_PACKET = 4096
PING_EVERY = 45


def _text(value):
    data = value.encode()
    return struct.pack("!H", len(data)) + data


def packet(kind, body):
    length, out = len(body), bytes([kind])
    while True:
        length, digit = length >> 7, length & 127
        out += bytes([digit | (128 if length else 0)])
        if not length:
            return out + body


def split_packets(data):
    """Returns (complete packets as (first byte, body), the rest). Raises on nonsense."""
    found = []
    while len(data) >= 2:
        length = shift = 0
        at = 1
        while True:
            if at > 4:
                raise ValueError("bad length")
            if at >= len(data):
                return found, data
            digit = data[at]
            length |= (digit & 127) << shift
            shift, at = shift + 7, at + 1
            if not digit & 128:
                break
        if length > MAX_PACKET:
            raise ValueError("too large")
        if len(data) < at + length:
            break
        found.append((data[0], data[at:at + length]))
        data = data[at + length:]
    return found, data


class Broker(threading.Thread):
    """Stays connected to one server until stop(); waits longer after each failure."""

    def __init__(self, host, port, topics, on_message, on_state, tls=True):
        super().__init__(daemon=True)
        self.host, self.port, self.tls = host, port, tls
        self.topics, self.on_message, self.on_state = set(topics), on_message, on_state
        self.lock, self.outbox, self.stopped = threading.Lock(), [], False
        self.online = False
        self._bell_out, self._bell = socket.socketpair()
        self._bell.setblocking(False)
        self._bell_out.setblocking(False)
        self._number = 0

    def _ring(self):
        try:
            self._bell_out.send(b"x")
        except OSError:
            pass

    def publish(self, topic, payload):
        with self.lock:
            if not self.online:
                return
            self.outbox.append(packet(0x30, _text(topic) + payload))
            del self.outbox[:-20]
        self._ring()

    def set_topics(self, topics):
        with self.lock:
            self.topics = set(topics)
        self._ring()

    def stop(self):
        self.stopped = True
        self._ring()

    def run(self):
        wait = 2
        while not self.stopped:
            started = time.monotonic()
            try:
                self._serve()
            except (OSError, ValueError, struct.error):
                pass
            self._state(False)
            wait = 2 if time.monotonic() - started > 60 else min(wait * 2, 300)
            end = time.monotonic() + wait
            while not self.stopped and time.monotonic() < end:
                select.select([self._bell], [], [], max(0, end - time.monotonic()))
                self._drain()
        self._bell.close()
        self._bell_out.close()

    def _drain(self):
        try:
            while self._bell.recv(64):
                pass
        except OSError:
            pass

    def _state(self, online):
        with self.lock:
            changed, self.online = online != self.online, online
            self.outbox.clear()
        if changed:
            self.on_state(self.host, online)

    def _connect(self):
        raw = socket.create_connection((self.host, self.port), timeout=10)
        if not self.tls:
            return raw
        try:
            context = ssl.create_default_context()  # checks the certificate and the name
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            return context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise

    def _serve(self):
        with self._connect() as sock:
            # A new random name each time, no user, nothing remembered by the server.
            sock.sendall(packet(0x10, _text("MQTT") + bytes([4, 2]) + struct.pack("!H", PING_EVERY * 2)
                                + _text(os.urandom(8).hex())))
            data, subscribed, ready = b"", set(), False
            last_sent = last_heard = time.monotonic()
            while not self.stopped:
                if ready:
                    with self.lock:
                        wanted, sending = set(self.topics), self.outbox[:]
                        self.outbox.clear()
                    for kind, topics in (0x82, wanted - subscribed), (0xA2, subscribed - wanted):
                        for topic in sorted(topics):
                            self._number = self._number % 65535 + 1
                            sending.insert(0, packet(kind, struct.pack("!H", self._number) + _text(topic)
                                                     + (b"\x00" if kind == 0x82 else b"")))
                    subscribed = wanted
                    if time.monotonic() - last_sent > PING_EVERY:
                        sending.append(packet(0xC0, b""))
                    if sending:
                        sock.sendall(b"".join(sending))
                        last_sent = time.monotonic()
                if time.monotonic() - last_heard > PING_EVERY * 2:
                    raise OSError("silent")
                waiting = self.tls and sock.pending()
                readable = [sock] if waiting else select.select(
                    [sock, self._bell], [], [], PING_EVERY / 3 if ready else 10)[0]
                if self._bell in readable:
                    self._drain()
                if sock not in readable:
                    if not ready and not readable:
                        raise OSError("no answer")
                    continue
                new = sock.recv(4096)
                if not new:
                    raise OSError("closed")
                last_heard = time.monotonic()
                packets, data = split_packets(data + new)
                for first, body in packets:
                    if not ready:
                        if first != 0x20 or len(body) != 2 or body[1]:
                            raise OSError("refused")
                        ready = True
                        self._state(True)
                    elif first >> 4 == 3:
                        self._message(first, body)
            sock.sendall(packet(0xE0, b""))

    def _message(self, first, body):
        size = struct.unpack("!H", body[:2])[0]
        topic = body[2:2 + size].decode("ascii", "replace")
        if first & 0x06:  # we only ask for level 0, which has no packet number
            return
        self.on_message(topic, body[2 + size:])
