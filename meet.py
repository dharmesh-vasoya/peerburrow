"""How two paired devices find each other again: sealed notes on public servers.

Both already have each other's key from pairing. From these keys they work out
the same secret, and from the secret:
- a topic that looks random and is a different one every hour and direction,
- a key for each note, so that the servers carry only noise of a fixed size.
A server sees two network addresses and a time. It cannot read, forge or
usefully repeat a note, and it does not learn which devices we have.
"""
import hashlib
import hmac
import json
import os
import struct
import threading
import time
import unicodedata

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

from mqtt import Broker
from secure import Rejected, dh

# Free public servers, all used at once: one that works is enough.
BROKERS = [("broker.hivemq.com", 8883), ("broker.emqx.io", 8883), ("test.mosquitto.org", 8886)]

SLOT = 3600          # seconds a topic is used; the neighbouring ones are watched too
CLOCK_ERROR = 300    # seconds two clocks may differ
NOTE_SIZE = 768      # every note is padded to this
SALT = 32
MIN_PASSWORD = 8


def _mac(key, *parts):
    return hmac.new(key, b"".join(struct.pack("!H", len(p)) + p for p in parts), hashlib.sha256).digest()


def password_key(password, owner_public):
    """Slow on purpose. Both sides can work it out; the password is never sent."""
    text = unicodedata.normalize("NFC", password).encode()
    return hashlib.scrypt(text, salt=b"udp-punch wake v1" + owner_public, n=2 ** 15, r=8, p=1,
                          maxmem=2 ** 26, dklen=32)


def wake_proof(key, sender, receiver, moment, code):
    """Shows that the sender knows the password, for this one note only."""
    return _mac(key, b"wake", sender, receiver, struct.pack("!Q", moment), code.encode()).hex()


class Pair:
    """The secret of us and one other device."""

    def __init__(self, identity, mine, theirs):
        self.mine, self.theirs = mine, theirs
        self.secret = _mac(dh(identity, theirs), b"udp-punch meet v1", *sorted((mine, theirs)))

    def topic(self, receiver, slot):
        return _mac(self.secret, b"topic", receiver, struct.pack("!Q", slot)).hex()[:32]

    def _cipher(self, receiver, salt):
        return ChaCha20Poly1305(_mac(self.secret, b"note", receiver, salt))

    def seal(self, topic, note):
        plain = json.dumps(note).encode()
        if len(plain) > NOTE_SIZE:
            raise ValueError("note too long")
        salt = os.urandom(SALT)  # makes a new key for every note, so the nonce may be zero
        return salt + self._cipher(self.theirs, salt).encrypt(bytes(12), plain.ljust(NOTE_SIZE), topic.encode())

    def open(self, topic, data):
        if len(data) != SALT + NOTE_SIZE + 16:
            raise Rejected("wrong size")
        try:
            plain = self._cipher(self.mine, data[:SALT]).decrypt(bytes(12), data[SALT:], topic.encode())
        except InvalidTag as error:
            raise Rejected("not genuine") from error
        try:
            note = json.loads(plain)
            if not isinstance(note, dict) or type(note.get("t")) is not int or not 0 <= note["t"] < 2 ** 63 \
                    or not isinstance(note.get("code"), str) or not isinstance(note.get("proof", ""), str):
                raise ValueError
        except ValueError as error:
            raise Rejected("malformed") from error
        return note


class Meet:
    """Watches for notes of the given devices, and sends notes to them."""

    def __init__(self, identity, on_note, on_log, brokers=BROKERS, tls=True, clock=time.time):
        self.identity, self.on_note, self.on_log = identity, on_note, on_log
        self.servers, self.tls, self.clock = brokers, tls, clock
        self.mine = identity.public_key().public_bytes_raw()
        self.lock = threading.RLock()
        self.pairs, self.brokers = {}, []
        self.last_seen, self.last_sent = {}, 0
        self.complained = set()
        self.timer = None

    def watch(self, devices):
        """devices: {name: public key}. Empty: leave all servers."""
        with self.lock:
            if {name: pair.theirs for name, pair in self.pairs.items()} != devices:
                self.pairs = {name: Pair(self.identity, self.mine, key) for name, key in devices.items()}
            if not devices:
                for broker in self.brokers:
                    broker.stop()
                self.brokers = []
                if self.timer:
                    self.timer.cancel()
                    self.timer = None
            elif self.brokers:
                self._topics()
            else:
                self._topics()
                self.brokers = [Broker(host, port, self.by_topic, self._message, self._state, self.tls)
                                for host, port in self.servers]
                for broker in self.brokers:
                    broker.start()

    def _topics(self):
        slot = int(self.clock()) // SLOT
        self.by_topic = {pair.topic(self.mine, slot + near): name
                         for name, pair in self.pairs.items() for near in (-1, 0, 1)}
        for broker in self.brokers:
            broker.set_topics(self.by_topic)
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(SLOT / 6, self._turn)
        self.timer.daemon = True
        self.timer.start()

    def _turn(self):
        with self.lock:
            if self.pairs:
                self._topics()

    @property
    def online(self):
        return [broker.host for broker in self.brokers if broker.online]

    def moment(self):
        """Milliseconds, always more than the last time, so notes have an order."""
        with self.lock:
            self.last_sent = max(int(self.clock() * 1000), self.last_sent + 1)
            return self.last_sent

    def send(self, name, code, key=None):
        """key: from the wake password, if the person typed one."""
        with self.lock:
            pair, brokers = self.pairs.get(name), list(self.brokers)
        if not pair:
            return
        note = {"t": self.moment(), "code": code}
        if key:
            note["proof"] = wake_proof(key, self.mine, pair.theirs, note["t"], code)
        topic = pair.topic(pair.theirs, int(self.clock()) // SLOT)
        data = pair.seal(topic, note)
        for broker in brokers:
            broker.publish(topic, data)

    def _state(self, host, online):
        self.on_log(f"Helper server {host}: {'connected' if online else 'not connected'}")

    def _message(self, topic, data):
        with self.lock:
            name = self.by_topic.get(topic)
            pair = self.pairs.get(name)
            if not pair:
                return
            try:
                note = pair.open(topic, data)
            except Rejected:
                return
            error = note["t"] / 1000 - self.clock()
            if abs(error) > CLOCK_ERROR:
                if name not in self.complained:
                    self.complained.add(name)
                    self.on_log(f"Ignored a message of {name}: its clock and ours differ by "
                                f"{abs(error) / 60:.0f} minutes, or it is an old copy")
                return
            if note["t"] <= self.last_seen.get(pair.theirs, 0):
                return  # a copy from another server, or a replay
            self.last_seen[pair.theirs] = note["t"]
        self.on_note(name, pair.theirs, note)
