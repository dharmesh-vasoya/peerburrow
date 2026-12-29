"""Finding each other and remote wake, with a spying MQTT server of our own."""
import os
import pathlib
import random
import socket
import struct
import tempfile
import threading
import time
import unittest

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

import link as link_module
import meet as meet_module
import session as session_module
from keys import save_peers
from link import local_addresses
from meet import Meet, Pair, password_key, wake_proof
from mqtt import packet, split_packets
from secure import Rejected
from session import Problem, Session
from test_punch import pub, until, watch_threads
from test_vault import FakeKeyring

PASSWORD = "correct horse"


class Server:
    """Passes messages on, and keeps a copy of each like a curious owner would."""

    def __init__(self):
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.address = self.listener.getsockname()
        self.lock, self.clients, self.seen, self.visits = threading.RLock(), {}, [], 0
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                sock = self.listener.accept()[0]
            except OSError:
                return
            self.visits += 1
            threading.Thread(target=self.serve, args=(sock,), daemon=True).start()

    def serve(self, sock):
        data, topics = b"", set()
        with self.lock:
            self.clients[sock] = topics
        try:
            while new := sock.recv(4096):
                packets, data = split_packets(data + new)
                for first, body in packets:
                    if first == 0x10:
                        sock.sendall(packet(0x20, b"\0\0"))
                    elif first == 0x82:
                        topics.add(body[4:4 + struct.unpack("!H", body[2:4])[0]])
                    elif first == 0xA2:
                        topics.discard(body[4:])
                    elif first == 0x30:
                        size = struct.unpack("!H", body[:2])[0]
                        self.seen.append((body[2:2 + size], body[2 + size:]))
                        self.send(*self.seen[-1])
        except OSError:
            pass
        with self.lock:
            del self.clients[sock]
        sock.close()

    def send(self, topic, payload):
        with self.lock:
            for sock, topics in self.clients.items():
                if topic in topics:
                    sock.sendall(packet(0x30, struct.pack("!H", len(topic)) + topic + payload))

    def topics(self):
        with self.lock:
            return set().union(*self.clients.values())


@unittest.skipUnless(local_addresses(), "needs a network")
class WakeTest(unittest.TestCase):
    def setUp(self):
        watch_threads(self)
        for module, name, value in ((session_module, "CALL_EVERY", 0.1), (session_module, "CALL_FOR", 6),
                                    (link_module, "RETRY", 0.05), (link_module, "LOST_AFTER", 0.6),
                                    (link_module, "KEEPALIVE", 0.2)):
            self.addCleanup(setattr, module, name, getattr(module, name))
            setattr(module, name, value)
        self.server = Server()
        self.addCleanup(self.server.listener.close)
        with socket.create_server(("127.0.0.1", 0)) as closed:
            dead = closed.getsockname()  # the first server is down: the second must do
        self.brokers = [dead, self.server.address]
        self.keyring = {}
        self.homes, self.apps = [], []
        for name in ("here", "there"):
            temporary = tempfile.TemporaryDirectory()
            self.addCleanup(temporary.cleanup)
            self.homes.append(pathlib.Path(temporary.name))
            (self.homes[-1] / "share").mkdir()
            (self.homes[-1] / "share" / f"from-{name}.txt").write_text(name)
            self.apps.append(self.app(self.homes[-1]))
        here, there = self.apps
        save_peers(here.home, {"there": pub(there.identity).hex()})
        save_peers(there.home, {"here": pub(here.identity).hex()})
        self.addCleanup(lambda: [app.shut_down() for app in self.apps])

    def app(self, home):
        return Session(home / "keys", stun=[], brokers=self.brokers, tls=False, vault=lambda: FakeKeyring(self.keyring))

    def allow(self):
        there = self.apps[1]
        there.set_wake_password(PASSWORD, str(self.homes[1] / "share"))
        there.allow_wake("here", True)
        self.assertTrue(until(lambda: there.meet.online))

    def connected(self, seconds=6):
        return until(lambda: all(app.phase == "connected" for app in self.apps[:2]), seconds)

    def said(self, app):
        return "\n".join(entry["text"] for entry in app.log)

    def test_both_press_connect(self):
        here, there = self.apps
        here.connect("there")
        time.sleep(0.5)
        there.connect("here")
        self.assertTrue(self.connected(), [app.state() for app in self.apps])
        self.assertFalse(there.woken)
        # connected: no reason to stay on the helper servers
        self.assertTrue(until(lambda: not self.server.clients))

    def remembered(self):
        return self.apps[0].wake_settings()["remembered"]

    def test_saved_password(self):
        self.allow()
        here, there = self.apps
        here.connect("there")                                  # nothing saved: it only calls
        self.assertTrue(until(lambda: here.phase == "calling"))
        self.assertFalse(here.state()["wake_sent"])
        here.wake_now(PASSWORD, True)
        self.assertTrue(self.connected())
        self.assertTrue(until(lambda: self.remembered() == ["there"]))
        kept = (here.home / "settings.json").read_text()
        key = password_key(PASSWORD, pub(there.identity)).hex()
        self.assertFalse(PASSWORD in kept or key in kept)
        self.assertFalse(PASSWORD in self.said(here))
        here.disconnect()
        self.assertTrue(until(lambda: there.phase == "ended"))
        # the next time, also after a restart, one press is enough
        here.shut_down()
        here = self.apps[0] = self.app(self.homes[0])
        here.connect("there")
        self.assertTrue(self.connected())
        self.assertTrue(here.state()["saved_key_used"] and there.woken)
        here.disconnect()
        self.assertTrue(until(lambda: there.phase == "ended"))
        # deleted: back to only calling
        here.forget_wake_password("there")
        self.assertEqual(self.remembered(), [])
        here.connect("there")
        self.assertTrue(until(lambda: here.phase == "calling"))
        self.assertFalse(here.state()["wake_sent"])

    def test_password_is_saved_only_if_wanted_and_right(self):
        self.allow()
        here, there = self.apps
        here.connect("there")
        self.assertTrue(until(lambda: here.phase == "calling"))
        here.wake_now("not the password", True)
        self.assertTrue(until(lambda: "wrong wake password" in self.said(there)))
        here.disconnect()
        here.connect("there")
        self.assertTrue(until(lambda: here.phase == "calling"))
        here.wake_now(PASSWORD)
        self.assertTrue(self.connected())
        time.sleep(0.3)
        self.assertEqual(self.remembered(), [])

    def test_saved_password_is_for_one_key_only(self):
        here, there = self.apps
        here._save_key("there", b"k" * 32)
        public = pub(there.identity).hex()
        self.assertEqual(here._saved_key("there", public), b"k" * 32)
        self.assertIsNone(here._saved_key("there", "00" * 32))  # paired again with another key
        self.assertEqual(self.remembered(), [])
        here._save_key("there", b"k" * 32)
        self.keyring["key"] = b"A" * 43 + b"="                  # the keyring was emptied
        here.vault.key = None
        self.assertIsNone(here._saved_key("there", public))
        self.assertIn("type it again", self.said(here))
        here._save_key("there", b"k" * 32)
        here.forget("there")
        self.assertEqual(self.remembered(), [])

    def test_wake_with_password(self):
        here, there = self.apps
        self.allow()
        self.assertEqual(there.phase, "idle")
        here.connect("there", str(self.homes[0] / "share"), PASSWORD)
        self.assertTrue(self.connected(), [app.state() for app in self.apps])
        self.assertTrue(there.woken)
        self.assertTrue(until(lambda: [f["name"] for f in here.remote_files()] == ["from-there.txt"]))
        self.assertIn("woke this device", self.said(there))
        # and again after it ended
        here.disconnect()
        self.assertTrue(until(lambda: there.phase == "ended"))
        here.connect("there", None, PASSWORD)
        self.assertTrue(self.connected())

    def refused(self, password, seconds=1.0):
        here, there = self.apps
        here.connect("there", None, password)
        self.assertTrue(until(lambda: here.phase == "calling" and here.meet.online))
        time.sleep(seconds)
        self.assertIn(there.phase, ("idle", "ended"))
        here.disconnect()

    def test_wrong_password_then_a_pause_even_for_the_right_one(self):
        self.allow()
        there = self.apps[1]
        for tries in range(1, session_module.WRONG_LIMIT + 1):
            self.refused("wrong horse", 0.4)  # sent several times, counted once
            self.assertEqual(self.said(there).count("REFUSED"), tries)
        self.refused(PASSWORD)

    def test_one_typing_mistake_does_not_lock_out(self):
        self.allow()
        self.refused("wrong horse")
        self.apps[0].connect("there", None, PASSWORD)
        self.assertTrue(self.connected())

    def test_without_password(self):
        self.allow()
        self.refused("")
        self.assertEqual(self.said(self.apps[1]).count("calling without"), 1)

    def test_off_by_default_and_silent(self):
        here, there = self.apps
        self.assertEqual(there.wake_settings(), {"password_set": False, "folder": "", "devices": [], "remembered": []})
        self.assertRaises(Problem, there.allow_wake, "here", True)
        self.assertRaises(Problem, there.set_wake_password, "short")
        self.assertRaises(Problem, there.set_wake_password, PASSWORD, str(pathlib.Path.home()))
        time.sleep(0.3)
        self.assertEqual(self.server.visits, 0)
        there.set_wake_password(PASSWORD)          # a password alone allows nobody
        time.sleep(0.3)
        self.assertEqual(self.server.visits, 0)
        self.refused(PASSWORD)

    def test_taking_the_right_away(self):
        self.allow()
        there = self.apps[1]
        there.allow_wake("here", False)
        self.assertTrue(until(lambda: not self.server.clients))
        self.refused(PASSWORD)
        there.allow_wake("here", True)
        there.forget("here")
        self.assertEqual(there.wake_settings()["devices"], [])
        self.refused(PASSWORD)

    def test_gives_up_and_then_is_quiet(self):
        session_module.CALL_FOR = 0.8
        here = self.apps[0]
        here.connect("there")
        self.assertTrue(until(lambda: here.phase == "ended", 4))
        self.assertIn("did not answer", here.reason)
        self.assertTrue(until(lambda: not self.server.clients))
        count = len(self.server.seen)
        time.sleep(0.5)
        self.assertEqual(len(self.server.seen), count)

    def test_replayed_and_changed_notes_wake_nobody(self):
        here, there = self.apps
        self.allow()
        here.connect("there", None, PASSWORD)
        self.assertTrue(self.connected())
        here.disconnect()
        self.assertTrue(until(lambda: there.phase == "ended"))
        time.sleep(0.2)
        for topic, payload in list(self.server.seen):
            changed = bytearray(payload)
            changed[random.randrange(len(changed))] ^= 1
            for bad in (payload, bytes(changed), os.urandom(len(payload)), b"", payload + b"x"):
                for target in self.server.topics() | {topic}:
                    self.server.send(target, bad)
        time.sleep(0.5)
        self.assertEqual(there.phase, "ended")
        self.assertTrue(there.meet.online)

    def test_what_the_server_sees(self):
        here, there = self.apps
        self.allow()
        here.connect("there", None, PASSWORD)
        self.assertTrue(self.connected())
        self.assertEqual({len(payload) for _, payload in self.server.seen},
                         {meet_module.NOTE_SIZE + meet_module.SALT + 16})
        everything = b"".join(topic + payload for topic, payload in self.server.seen)
        for secret in (b"here", b"there", b"UP1-", b"192.168", PASSWORD.encode(), pub(here.identity)):
            self.assertNotIn(secret, everything)
        self.assertEqual(len({payload for _, payload in self.server.seen}), len(self.server.seen))

    def test_restarted_app_calls_while_the_other_still_reconnects(self):
        here, there = self.apps
        here.connect("there")
        there.connect("here")
        self.assertTrue(self.connected())
        here.link._end("killed")  # no goodbye
        again = self.app(self.homes[0])
        self.apps.append(again)
        self.apps[0] = again
        again.connect("there")
        self.assertTrue(self.connected(), [app.state() for app in self.apps])

    def test_password_is_not_saved_readable(self):
        self.allow()
        for path in self.homes[1].joinpath("keys").iterdir():
            self.assertNotIn(PASSWORD.encode(), path.read_bytes())
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o077, 0, path)


class NoteTest(unittest.TestCase):
    def setUp(self):
        self.keys = [X25519PrivateKey.generate() for _ in range(3)]
        a, b, c = self.keys
        self.a, self.b = Pair(a, pub(a), pub(b)), Pair(b, pub(b), pub(a))
        self.c = Pair(c, pub(c), pub(a))

    def test_only_the_right_device_reads_it(self):
        topic = self.a.topic(self.a.theirs, 5)
        self.assertEqual(topic, self.b.topic(self.b.mine, 5))
        data = self.a.seal(topic, {"t": 1, "code": "x"})
        self.assertEqual(self.b.open(topic, data), {"t": 1, "code": "x"})
        self.assertRaises(Rejected, self.a.open, topic, data)          # sent back to us
        self.assertRaises(Rejected, self.c.open, topic, data)
        self.assertRaises(Rejected, self.b.open, "another topic", data)

    def test_topics_look_unrelated(self):
        topics = {pair.topic(receiver, slot) for pair in (self.a, self.c) for slot in range(50)
                  for receiver in (pair.mine, pair.theirs)}
        self.assertEqual(len(topics), 200)

    def test_malformed_notes(self):
        for note in ([], {}, {"t": "1", "code": ""}, {"t": True, "code": ""}, {"t": 1, "code": 1},
                     {"t": -1, "code": ""}, {"t": 1, "code": "", "proof": 1}, {"t": 2 ** 70, "code": ""}):
            self.assertRaises(Rejected, self.b.open, "t", self.a.seal("t", note))

    def test_proof_fits_one_note_only(self):
        a, b = self.a.mine, self.a.theirs
        key = password_key("p\u00e9 12345", b)
        self.assertEqual(key, password_key("pe\u0301 12345", b))  # two ways to type the same letter
        self.assertNotEqual(key, password_key("p\u00e9 12345", a))
        proofs = {wake_proof(*what) for what in ((key, a, b, 1, "c"), (key, b, a, 1, "c"),
                                                 (key, a, b, 2, "c"), (key, a, b, 1, "d"))}
        self.assertEqual(len(proofs), 4)

    def test_clocks(self):
        got, logs, now = [], [], [1_000_000.0]
        a, b, _ = self.keys
        receiver = Meet(b, lambda *note: got.append(note), logs.append, [], clock=lambda: now[0])
        receiver.watch({"a": pub(a)})
        self.addCleanup(receiver.watch, {})
        topic = self.b.topic(self.b.mine, int(now[0]) // meet_module.SLOT)

        def send(moment):
            receiver._message(topic, self.a.seal(topic, {"t": int(moment * 1000), "code": ""}))
        send(now[0] - 290)
        send(now[0] + 290)
        self.assertEqual(len(got), 2)
        send(now[0])          # older than the newest one: a replay
        send(now[0] + 1000)
        send(now[0] - 1000)
        self.assertEqual(len(got), 2)
        self.assertEqual(len(logs), 1)
        self.assertIn("clock", logs[0])

    def test_server_nonsense(self):
        rng = random.Random(3)
        for _ in range(20000):
            try:
                split_packets(rng.randbytes(rng.randrange(12)))
            except ValueError:
                pass
        self.assertRaises(ValueError, split_packets, b"\x30\xff\xff\xff\x7f")
        whole = packet(0x30, b"x" * 300) + packet(0xD0, b"")
        for cut in range(len(whole)):
            first, rest = split_packets(whole[:cut])
            second, rest = split_packets(rest + whole[cut:])
            self.assertEqual((first + second, rest), ([(0x30, b"x" * 300), (0xD0, b"")], b""))


if __name__ == "__main__":
    unittest.main()
