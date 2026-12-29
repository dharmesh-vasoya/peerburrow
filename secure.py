"""Cryptography for the UDP link. No network code here.

Handshake: Noise_KK_25519_ChaChaPoly_BLAKE2s (https://noiseprotocol.org).
"KK" means each side already knows the other's long-term public key, so a
stranger cannot complete, or even start, a handshake.
"""
import base64
import hashlib
import hmac
import ipaddress
import os
import struct

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

NOISE_NAME = b"Noise_KK_25519_ChaChaPoly_BLAKE2s"
CODE_PREFIX = "UP1-"
MAX_CANDIDATES = 8


class Rejected(Exception):
    """The input is not genuine, or is malformed. Drop it."""


# ---------------------------------------------------------------- small tools

def _hash(data):
    return hashlib.blake2s(data).digest()


def _hmac(key, data):
    return hmac.new(key, data, hashlib.blake2s).digest()


def _hkdf2(chaining_key, material):
    temp = _hmac(chaining_key, material)
    one = _hmac(temp, b"\x01")
    return one, _hmac(temp, one + b"\x02")


def dh(private, public_bytes):
    try:
        return private.exchange(X25519PublicKey.from_public_bytes(public_bytes))
    except ValueError as error:  # low-order point
        raise Rejected("bad public key") from error


def _nonce(counter):
    return b"\x00" * 4 + struct.pack("<Q", counter)


# ------------------------------------------------------------ connection codes

def usable_address(ip, port):
    """Only ordinary unicast addresses: a code must not aim us at odd targets."""
    a = ipaddress.IPv4Address(ip)
    return port > 0 and not (a.is_multicast or a.is_loopback or a.is_unspecified
                             or a.is_link_local or a.is_reserved)


def make_code(public_key, nonce, candidates):
    """Returns (raw bytes, text to copy). The code is not secret."""
    assert len(public_key) == 32 and len(nonce) == 16 and len(candidates) <= MAX_CANDIDATES
    raw = public_key + nonce + bytes([len(candidates)])
    for ip, port in candidates:
        raw += ipaddress.IPv4Address(ip).packed + struct.pack("!H", port)
    checksum = hashlib.sha256(raw).digest()[:4]  # catches copying mistakes only
    return raw, CODE_PREFIX + base64.urlsafe_b64encode(raw + checksum).decode().rstrip("=")


def read_code(text):
    """Returns (raw bytes, public key, candidates)."""
    text = "".join(text.split())
    if not text.startswith(CODE_PREFIX) or len(text) > 400:
        raise Rejected("this is not a connection code")
    body = text[len(CODE_PREFIX):]
    try:
        data = base64.b64decode(body + "=" * (-len(body) % 4), altchars=b"-_", validate=True)
    except ValueError as error:
        raise Rejected("the code is damaged, copy it again") from error
    raw, checksum = data[:-4], data[-4:]
    if len(raw) < 49 or hashlib.sha256(raw).digest()[:4] != checksum:
        raise Rejected("the code is incomplete or damaged, copy it again")
    count = raw[48]
    if count > MAX_CANDIDATES or len(raw) != 49 + 6 * count:
        raise Rejected("the code is malformed")
    candidates = []
    for i in range(count):
        part = raw[49 + 6 * i:55 + 6 * i]
        ip, port = str(ipaddress.IPv4Address(part[:4])), struct.unpack("!H", part[4:])[0]
        if usable_address(ip, port):
            candidates.append((ip, port))
    return raw, raw[:32], candidates


def safety_number(key_a, key_b):
    """The same on both devices only if nobody swapped a key on the way.

    160 bits, because someone in the middle could search for a collision.
    """
    digest = hashlib.sha256(b"udp-punch safety v1" + b"".join(sorted((key_a, key_b)))).digest()
    text = base64.b32encode(digest[:20]).decode()
    return " ".join(text[i:i + 4] for i in range(0, 32, 4))


# ------------------------------------------------------------- Noise handshake

class Handshake:
    """One side of Noise KK: message 1 initiator->responder, message 2 back."""

    def __init__(self, initiator, static, peer_public, prologue, ephemeral=None):
        self.initiator = initiator
        self.static = static
        self.peer = peer_public
        self.ephemeral = ephemeral or X25519PrivateKey.generate()
        self.peer_ephemeral = None
        mine = static.public_key().public_bytes_raw()
        self.h = self.ck = _hash(NOISE_NAME)
        self.k, self.n = None, 0
        for part in (prologue, *((mine, peer_public) if initiator else (peer_public, mine))):
            self._mix_hash(part)

    def _mix_hash(self, data):
        self.h = _hash(self.h + data)

    def _mix_key(self, secret):
        self.ck, self.k = _hkdf2(self.ck, secret)
        self.n = 0

    def _seal(self, plain):
        sealed = ChaCha20Poly1305(self.k).encrypt(_nonce(self.n), plain, self.h)
        self.n += 1
        self._mix_hash(sealed)
        return sealed

    def _open(self, sealed):
        try:
            plain = ChaCha20Poly1305(self.k).decrypt(_nonce(self.n), sealed, self.h)
        except InvalidTag as error:
            raise Rejected("handshake not genuine") from error
        self.n += 1
        self._mix_hash(sealed)
        return plain

    def _keys_1(self):
        """es, ss"""
        self._mix_key(dh(self.ephemeral, self.peer) if self.initiator
                      else dh(self.static, self.peer_ephemeral))
        self._mix_key(dh(self.static, self.peer))

    def _keys_2(self):
        """ee, se"""
        self._mix_key(dh(self.ephemeral, self.peer_ephemeral))
        self._mix_key(dh(self.static, self.peer_ephemeral) if self.initiator
                      else dh(self.ephemeral, self.peer))

    def write(self, payload=b""):
        public = self.ephemeral.public_key().public_bytes_raw()
        self._mix_hash(public)
        self._keys_1() if self.initiator else self._keys_2()
        return public + self._seal(payload)

    def read(self, message):
        """On Rejected the state is put back, so a bad packet does no harm."""
        if len(message) < 48:
            raise Rejected("handshake too short")
        saved = self.h, self.ck, self.k, self.n
        try:
            self.peer_ephemeral = message[:32]
            self._mix_hash(message[:32])
            self._keys_2() if self.initiator else self._keys_1()
            return self._open(message[32:])
        except Rejected:
            self.h, self.ck, self.k, self.n = saved
            self.peer_ephemeral = None
            raise

    def split(self):
        """Returns (key for sending, key for receiving)."""
        one, two = _hkdf2(self.ck, b"")
        return (one, two) if self.initiator else (two, one)


# ------------------------------------------------------------ after handshake

class Channel:
    """Encrypts, authenticates, and refuses replayed packets."""
    WINDOW = 1024
    LIMIT = 2 ** 48  # far below any limit of the cipher; nonces never repeat

    def __init__(self, send_key, receive_key):
        self._out, self._in = ChaCha20Poly1305(send_key), ChaCha20Poly1305(receive_key)
        self._next = 0
        self._highest = -1
        self._seen = 0  # bit i = packet (highest - i) already received

    def seal(self, kind, plain):
        if self._next >= self.LIMIT:
            raise RuntimeError("session used up, connect again")
        header = kind + struct.pack("<Q", self._next)
        sealed = self._out.encrypt(_nonce(self._next), plain, header)
        self._next += 1
        return header + sealed

    def open(self, packet):
        """Returns (plain, newest): newest is False for a late packet."""
        if len(packet) < 25:
            raise Rejected("too short")
        counter = struct.unpack("<Q", packet[1:9])[0]
        age = self._highest - counter
        if counter >= self.LIMIT or age >= self.WINDOW or (age >= 0 and self._seen >> age & 1):
            raise Rejected("replayed or too old")
        try:
            plain = self._in.decrypt(_nonce(counter), packet[9:], packet[:9])
        except InvalidTag as error:
            raise Rejected("not genuine") from error
        # Only a genuine packet may move the window.
        if age < 0:
            shift = -age
            self._seen = 1 if shift >= self.WINDOW else (self._seen << shift | 1) & ((1 << self.WINDOW) - 1)
            self._highest = counter
        else:
            self._seen |= 1 << age
        return plain, age < 0


class Gate:
    """A cheap check in front of the handshake.

    Every packet before the session carries a MAC only the two devices can
    make, so floods of junk are dropped without costly public-key work, and
    we never answer a stranger.
    """

    def __init__(self, static, peer_public, prologue):
        self._key = _hmac(dh(static, peer_public), b"udp-punch gate v1" + _hash(prologue))

    def wrap(self, kind, body=b""):
        return kind + _hmac(self._key, kind + body)[:16] + body

    def unwrap(self, packet):
        kind, tag, body = packet[:1], packet[1:17], packet[17:]
        if not hmac.compare_digest(tag, _hmac(self._key, kind + body)[:16]):
            raise Rejected("not from our peer")
        return body


def new_nonce():
    return os.urandom(16)
