"""Finds our public address, punches the hole and keeps the link alive.

One thread owns the socket. Nothing a packet contains can make this code run a
command or reply to a stranger. Files: see files.py.
"""
import ipaddress
import os
import socket
import struct
import threading
import time

from files import KINDS as FILE_KINDS
from streams import KINDS as STREAM_KINDS
from secure import (Channel, Gate, Handshake, Rejected, make_code, new_nonce,
                    read_code, usable_address)

# Public STUN servers: they only tell us "your address looks like X".
STUN_SERVERS = [("stun.cloudflare.com", 3478), ("stun.l.google.com", 19302)]
STUN_COOKIE = 0x2112A442

PUNCH, HELLO, REPLY, DATA = b"\x50", b"\x51", b"\x52", b"\x53"
ALIVE, TEXT, ACK, BYE, PROBE = 0, 1, 2, 3, 4  # 5 to 9: files.py, 10 to 15: streams.py, 16 to 18: previews.py

MAX_TEXT = 1000          # bytes, fits in one packet everywhere
RETRY = 0.4              # seconds between punches and resends
KEEPALIVE = 5            # most routers forget a silent UDP hole after 30 s or more
LOST_AFTER = 15          # seconds of silence before we punch again
RECONNECT_FOR = 60       # then we stop, and a person has to press Connect
MOVE_AFTER = 3           # the peer's old address must be silent this long before we follow it
STUN_REFRESH = 15
MAX_LEARNED = 8          # extra addresses learned from genuine packets
RECEIVE_WINDOW = 256


def main_address():
    """Our local address used for the internet, as a list; empty when offline."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # sends nothing, only picks a route
            ip = probe.getsockname()[0]
    except OSError:
        return []
    return [ip] if usable_address(ip, 1) and ipaddress.IPv4Address(ip).is_private else []


def local_addresses():
    """Our own IPv4 addresses, the one used for the internet first."""
    found = main_address()
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    good = [ip for ip in dict.fromkeys(found)
            if usable_address(ip, 1) and ipaddress.IPv4Address(ip).is_private]
    return good[:4]


def resolve(servers):
    out = []
    for host, port in servers:
        try:
            out.append(socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)[0][4])
        except OSError:
            pass
    return out


def parse_stun(data, transaction):
    """Returns the (ip, port) in a STUN answer to our own question, or None."""
    if len(data) < 20:
        return None
    kind, length, cookie = struct.unpack("!HHI", data[:8])
    if kind != 0x0101 or cookie != STUN_COOKIE or data[8:20] != transaction or length != len(data) - 20:
        return None
    at = 20
    while at + 4 <= len(data):
        attribute, size = struct.unpack("!HH", data[at:at + 4])
        value = data[at + 4:at + 4 + size]
        if attribute == 0x0020 and size == 8 and len(value) == 8 and value[1] == 1:
            port = struct.unpack("!H", value[2:4])[0] ^ (STUN_COOKIE >> 16)
            ip = str(ipaddress.IPv4Address(struct.unpack("!I", value[4:8])[0] ^ STUN_COOKIE))
            return (ip, port) if usable_address(ip, port) else None
        at += 4 + size + (-size % 4)
    return None


class Link:
    """States: gathering -> punching -> connected <-> reconnecting; any -> closed.

    While reconnecting both sides keep their session keys and only open the hole
    again, so a drop adds no handshake that somebody could replay or disturb.
    """

    def __init__(self, sock, identity, stun, lan_ips, on_event, files=None, find_lan=lambda: []):
        self.sock, self.identity, self.stun = sock, identity, stun
        self.lan_ips, self.on_event, self.find_lan = list(lan_ips), on_event, find_lan
        self.nonce = new_nonce()
        self.initiator = False  # decided by the keys in start()
        self.session = 0     # goes up with every new handshake
        self.peer_public = self.peer_nonce = None
        self.used = set()    # one-time parts of the peer's earlier codes
        self.files = files
        self.streams = None  # set by Streams(link)
        if files:
            files.link = self
        self.public = identity.public_key().public_bytes_raw()
        self.state = "gathering"
        self.reason = None
        self.lock = threading.RLock()
        self.asked = {}      # STUN server -> transaction id
        self.mapped = {}     # STUN server -> our address as it sees it
        self.next_stun = 0
        self.my_raw = None
        self.published = set()
        self.channel = None
        self.peer = None
        self.dropped = 0     # packets that were not genuine
        sock.settimeout(0.05)
        self.thread = threading.Thread(target=self._run, daemon=True)

    # ---------------------------------------------------------- for the caller

    def gather(self, wait=3):
        """Learns our public address and returns the code to give the peer."""
        self.thread.start()
        end = time.monotonic() + wait
        while time.monotonic() < end and len(self.mapped) < len(self.stun):
            time.sleep(0.02)
        with self.lock:
            candidates = self._make_code()
            return self.my_code, candidates

    def _make_code(self):
        port = self.sock.getsockname()[1]
        candidates = [(ip, port) for ip in self.lan_ips] + list(self.mapped.values())
        candidates = list(dict.fromkeys(candidates))[:8]
        self.published = set(self.mapped.values())
        self.my_raw, self.my_code = make_code(self.public, self.nonce, candidates)
        return candidates

    @property
    def symmetric_nat(self):
        """The router uses a new port per destination: punching often fails."""
        return len(set(self.mapped.values())) > 1

    def use_code(self, peer_code):
        """A newer code of the same device, during a session.

        Same run of its program: only its addresses are new. Otherwise it was
        restarted and has no keys any more, so a new handshake is needed.
        Returns True if there is a new handshake.
        """
        raw, peer_public, candidates = read_code(peer_code)
        with self.lock:
            if self.state == "closed":
                raise Rejected("the link has ended")
            if peer_public != self.peer_public:
                raise Rejected("this code is from a different device")
            if raw[32:48] == self.peer_nonce:
                old = [self.peer] if self.peer else self.targets
                self.targets = list(dict.fromkeys(candidates + old))
                self.next_send = 0
                return False
            if raw[32:48] in self.used:
                raise Rejected("this code is from an earlier run, copy the newest one")
            self.start(peer_code, RECONNECT_FOR)
            return True

    def start(self, peer_code, give_up=180):
        raw, peer_public, candidates = read_code(peer_code)
        if peer_public == self.public:
            raise Rejected("that is this device's own code")
        with self.lock:
            # Both roles follow from the keys, so there is nothing to agree on.
            self.initiator = self.public < peer_public
            pair = (self.my_raw, raw) if self.initiator else (raw, self.my_raw)
            # The key and one-time part of both codes go in, so packets of an older
            # session are junk here. Addresses do not: they may change.
            prologue = b"udp-punch v2" + b"".join(p[:48] for p in pair)
            self.session += 1
            self.peer_public, self.peer_nonce = peer_public, raw[32:48]
            self.used.add(self.peer_nonce)
            self.channel = self.peer = None
            self.gate = Gate(self.identity, peer_public, prologue)
            self.handshake = Handshake(self.initiator, self.identity, peer_public, prologue)
            self.targets = list(candidates)
            self.learned, self.heard = 0, set()
            self.hello = self.gate.wrap(HELLO, self.handshake.write()) if self.initiator else None
            self.accepted_hello = self.reply = None
            self.next_send = 0
            self.deadline = time.monotonic() + give_up
            self.out_id, self.unacked = 0, {}
            self.in_id, self.waiting = 0, {}
            self.round, self.next_report = 0, time.monotonic() + 5
            self.state = "punching"
            self._log("we start the handshake, the peer answers" if self.initiator
                      else "the peer starts the handshake, we answer")
            for ip, port in self.targets:
                self._log(f"will punch towards {ip}:{port} "
                          + ("(local network)" if ipaddress.IPv4Address(ip).is_private else "(internet)"))

    def send_text(self, text):
        data = text.encode("utf-8", "replace")
        if len(data) > MAX_TEXT:
            raise ValueError(f"too long, the limit is {MAX_TEXT} bytes")
        with self.lock:
            if self.state not in ("connected", "reconnecting"):
                raise ValueError("not connected")
            if len(self.unacked) >= RECEIVE_WINDOW:
                raise ValueError("the other side is not answering, try again soon")
            body = struct.pack("!BI", TEXT, self.out_id) + data
            self.unacked[self.out_id] = [body, time.monotonic() + RETRY]
            self.out_id += 1
            if self.state == "connected":  # otherwise it goes out after reconnecting
                self._send(body)

    def close(self, reason="closed by you"):
        end = time.monotonic() + 2  # let the last messages arrive
        while self.state == "connected" and self.unacked and time.monotonic() < end:
            time.sleep(0.02)
        with self.lock:
            if self.state in ("connected", "reconnecting"):
                for _ in range(3):  # if all are lost, the peer keeps trying to reconnect
                    self._send(bytes([BYE]))
        self._end(reason)

    # ------------------------------------------------------------ socket thread

    def _log(self, text):
        """Progress for the user. Never keys, and never once per packet."""
        self.on_event("log", text)

    def _run(self):
        while self.state != "closed":
            try:
                packet, source = self.sock.recvfrom(2048)
            except (TimeoutError, ConnectionResetError):
                packet = None  # Windows reports "port closed" from ICMP this way
            except OSError:
                if self.state != "closed":
                    self._end("the network socket failed")
                break
            with self.lock:
                if packet and self.state != "closed":
                    try:
                        self._receive(packet, source)
                    except Rejected:
                        self.dropped += 1  # no answer: a stranger learns nothing
                self._tick(time.monotonic())
        self.sock.close()
        if self.files:
            self.files.share.close()

    def _raw_send(self, packet, address):
        try:
            self.sock.sendto(packet, address)
        except OSError:
            pass  # unreachable address; another one may work

    def _send(self, body):
        self._raw_send(self.channel.seal(DATA, body), self.peer)
        self.last_sent = time.monotonic()

    def _end(self, reason):
        with self.lock:
            if self.state == "closed":
                return
            self.state, self.reason = "closed", reason
        self.on_event("closed", reason)

    def _tick(self, now):
        if self.state in ("gathering", "punching", "reconnecting") and now >= self.next_stun:
            for server in self.stun:
                transaction = self.asked.setdefault(server, os.urandom(12))
                self._raw_send(struct.pack("!HHI", 1, 0, STUN_COOKIE) + transaction, server)
            complete = len(self.mapped) == len(self.stun)
            self.next_stun = now + (0.5 if not self.my_raw else 5 if not complete or
                                    self.state == "reconnecting" else STUN_REFRESH)
            if self.state == "reconnecting":
                new = [ip for ip in self.find_lan() if ip not in self.lan_ips]
                if new:
                    self.lan_ips = (new + self.lan_ips)[:4]
                    self._address_changed()
        if self.state == "punching":
            if now > self.deadline:
                self._end("no hole could be opened in time")
            elif now >= self.next_send:
                self.next_send = now + RETRY
                self.round += 1
                if self.round == 1:
                    self._log("sending the first packets, this opens our own router")
                elif now >= self.next_report:
                    self.next_report = now + 5
                    self._log(f"still trying: round {self.round}, {len(self.targets)} addresses, "
                              f"{self.dropped} unknown packets ignored, "
                              f"{self.deadline - now:.0f} s left")
                packet = self.hello or self.gate.wrap(PUNCH)
                for address in self.targets:
                    self._raw_send(packet, address)
        elif self.state == "connected":
            if now - self.last_heard > LOST_AFTER:
                self.state = "reconnecting"
                self.targets = list(dict.fromkeys([self.peer, *self.targets]))[:2 * MAX_LEARNED]
                self.lost_at, self.next_send, self.next_stun = now, 0, 0
                self.next_report = now + 20
                self.on_event("lost", "")
                return
            for item in list(self.unacked.values())[:32]:
                if now >= item[1]:
                    item[1] = now + RETRY
                    self._send(item[0])
            if now - self.last_sent > KEEPALIVE:
                self._send(bytes([ALIVE]))
        elif self.state == "reconnecting":
            if now - self.lost_at > RECONNECT_FOR:
                self._end("the other side did not come back")
            elif now >= self.next_send:
                self.next_send = now + RETRY
                for address in self.targets:
                    self._raw_send(self.channel.seal(DATA, bytes([PROBE])), address)
                if now >= self.next_report:
                    self.next_report = now + 20
                    self._log(f"still trying to reconnect, {now - self.lost_at:.0f} s so far")

    def _address_changed(self):
        self._make_code()
        self.on_event("newcode", self.my_code)

    # ---------------------------------------------------------- packets coming in

    def _receive(self, packet, source):
        if source in self.asked:
            address = parse_stun(packet, self.asked[source])
            if address:
                del self.asked[source]
                if self.mapped.get(source) != address:
                    self._log(f"STUN server {source[0]} sees us as {address[0]}:{address[1]}")
                self.mapped[source] = address
                if self.my_raw and address not in self.published:
                    if self.state == "reconnecting":
                        self._address_changed()
                    elif self.state == "gathering":
                        self.published.add(address)
                        self.on_event("warning", "the router changed our public port; if connecting "
                                                 "fails, restart both sides with new codes")
            return
        kind = packet[:1]
        if self.state == "punching" and kind in (PUNCH, HELLO, REPLY):
            self._handshake_packet(kind, self.gate.unwrap(packet), source)
        elif self.state == "connected" and kind == PUNCH and self.initiator:
            # The peer is still punching: our first encrypted packet was lost.
            # Sent to the known peer, not to the source, so a replay gains nothing.
            self.gate.unwrap(packet)
            if time.monotonic() - self.last_sent > RETRY / 2:
                self._send(bytes([ALIVE]))
        elif kind == DATA and self.channel:
            plain, newest = self.channel.open(packet)
            now = time.monotonic()
            if self.state == "punching":
                self._connected(source)
            elif self.state == "reconnecting" and newest:
                self.peer, self.state = source, "connected"
                self.last_heard = now
                self.on_event("back", source)
            elif newest and source != self.peer and now - self.peer_heard > MOVE_AFTER:
                self.peer = source  # follows a router that changes its port
            self.last_heard = now
            if source == self.peer:
                self.peer_heard = now
            if plain[:1] == bytes([PROBE]) and newest:
                # They lost us: answer the way it came, the old way may be shut.
                self._raw_send(self.channel.seal(DATA, bytes([ALIVE])), source)
            self._message(plain)

    def _handshake_packet(self, kind, body, source):
        if source not in self.heard and len(self.heard) < 16:
            self.heard.add(source)
            self._log(f"HOLE OPEN: genuine packet from {source[0]}:{source[1]}")
        if source not in self.targets and self.learned < MAX_LEARNED and usable_address(*source):
            self.learned += 1
            self.targets.append(source)  # genuine, from an address the code did not have
            self._raw_send(self.hello or self.gate.wrap(PUNCH), source)
        if kind == HELLO and not self.initiator:
            if self.accepted_hello is None:
                self.handshake.read(body)
                self.reply = self.gate.wrap(REPLY, self.handshake.write())
                self.accepted_hello = body
                self.channel = Channel(*self.handshake.split())
                self.handshake = None  # one-time keys are no longer needed
                self._log("handshake request is genuine, answering, waiting for proof of the keys")
            if body == self.accepted_hello:
                self._raw_send(self.reply, source)
        elif kind == REPLY and self.initiator:
            self.handshake.read(body)
            self.channel = Channel(*self.handshake.split())
            self.handshake = None
            self._log("handshake answer is genuine, session keys ready")
            self._connected(source)
            self._send(bytes([ALIVE]))  # proves to the other side that we hold the keys

    def _connected(self, source):
        self.peer = source
        self.last_heard = self.last_sent = self.peer_heard = time.monotonic()
        self.state = "connected"
        self.on_event("connected", source)

    def _message(self, plain):
        kind = plain[0] if plain else None
        if kind == BYE:
            self._end("the other side left")
        elif kind == ACK and len(plain) == 5:
            self.unacked.pop(struct.unpack("!I", plain[1:])[0], None)
        elif kind in FILE_KINDS and self.files:
            self.files.receive(kind, plain[1:])
        elif kind in STREAM_KINDS and self.streams:
            self.streams.receive(kind, plain[1:])
        elif kind == TEXT and 5 <= len(plain) <= 5 + MAX_TEXT:
            number = struct.unpack("!I", plain[1:5])[0]
            if number >= self.in_id + RECEIVE_WINDOW:
                return
            self._send(struct.pack("!BI", ACK, number))
            if number >= self.in_id:
                self.waiting[number] = plain[5:]
            while self.in_id in self.waiting:  # in order, each one once
                text = self.waiting.pop(self.in_id).decode("utf-8", "replace")
                self.in_id += 1
                self.on_event("text", text)
