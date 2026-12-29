"""python -m unittest -v     No internet needed: routers are simulated."""
import os
import pathlib
import queue
import random
import struct
import tempfile
import threading
import time
import unittest

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

import link as link_module
from files import Files, Share, TransferError, safe_name, why_not_share
from link import Link, STUN_COOKIE, parse_stun
from punch import clean
from secure import (Channel, Gate, Handshake, Rejected, make_code, read_code, safety_number)

STUN = [("9.9.9.1", 3478), ("9.9.9.2", 3478)]


def new_key():
    return X25519PrivateKey.generate()


def pub(key):
    return key.public_key().public_bytes_raw()


def watch_threads(test):
    """A crash in a background thread fails the test instead of going unseen."""
    crashes, real = [], threading.excepthook

    def crashed(what):
        crashes.append(what.exc_value)
        real(what)

    def check():
        threading.excepthook = real
        test.assertEqual(crashes, [])
    threading.excepthook = crashed
    test.addCleanup(check)


class Net:
    """A tiny internet: open hosts, STUN servers and routers. Can lose, copy, watch."""

    def __init__(self, loss=0.0, copies=1):
        self.lock, self.hosts, self.log = threading.RLock(), {}, []
        self.loss, self.copies, self.random = loss, copies, random.Random(7)
        self.tamper, self.down = None, False

    def send(self, packet, source, target):
        with self.lock:
            self.log.append((packet, source, target))
            if target in STUN:
                ip = struct.unpack("!I", bytes(map(int, source[0].split("."))))[0] ^ STUN_COOKIE
                value = struct.pack("!BBHI", 0, 1, source[1] ^ STUN_COOKIE >> 16, ip)
                answer = struct.pack("!HHI", 0x0101, 12, STUN_COOKIE) + packet[8:20] \
                    + struct.pack("!HH", 0x20, 8) + value
                self.deliver(answer, target, source)
                return
            if self.down or self.random.random() < self.loss:
                return
            if self.tamper:
                packet = self.tamper(packet)
            for _ in range(self.copies):
                self.deliver(packet, source, target)

    def deliver(self, packet, source, target):
        host = self.hosts.get(target[0])
        if host:
            host.arrive(packet, source, target[1])


class Router:
    """kind: 'cone' (port restricted, the usual home router), 'open' cone or 'symmetric'."""

    def __init__(self, net, ip, kind):
        self.net, self.ip, self.kind = net, ip, kind
        self.out, self.back, self.allowed, self.port = {}, {}, set(), random.randint(20000, 40000)
        self.blocked = 0
        net.hosts[ip] = self

    def send(self, packet, sock, target):
        with self.net.lock:
            key = (sock, target) if self.kind == "symmetric" else sock
            if key not in self.out:
                self.port += random.randint(1, 50)
                self.out[key] = self.port
                self.back[self.port] = sock
            port = self.out[key]
            self.allowed.add((port, target))
            self.net.send(packet, (self.ip, port), target)

    def restart(self):
        """Forgets every hole and gives out new ports."""
        with self.net.lock:
            self.out, self.back, self.allowed = {}, {}, set()

    def arrive(self, packet, source, port):
        if port in self.back and (self.kind == "open" or (port, source) in self.allowed):
            self.back[port].inbox.put((packet, source))
        else:
            self.blocked += 1


class Socket:
    def __init__(self, router):
        self.router, self.inbox = router, queue.Queue()

    def settimeout(self, _):
        pass

    def getsockname(self):
        return "0.0.0.0", 5555

    def sendto(self, packet, target):
        self.router.send(packet, self, target)

    def recvfrom(self, _):
        try:
            return self.inbox.get(timeout=0.01)
        except queue.Empty:
            raise TimeoutError from None

    def close(self):
        pass


class Side:
    def __init__(self, net, ip, kind, key=None, folder=None):
        self.router, self.events = Router(net, ip, kind), []
        self.sock = Socket(self.router)
        self.link = Link(self.sock, key or new_key(), STUN, [], lambda *e: self.events.append(e),
                         Files(folder, folder / "received-from-x", lambda *e: self.events.append(e))
                         if folder else None)
        self.code, _ = self.link.gather()

    def texts(self):
        return [value for kind, value in self.events if kind == "text"]


def until(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.01)
    return False


class Connected(unittest.TestCase):
    def setUp(self):
        watch_threads(self)
        self.sides = []
        for name, value in ("RETRY", 0.05), ("LOST_AFTER", 0.6), ("KEEPALIVE", 0.2), ("MOVE_AFTER", 0.3):
            self.addCleanup(setattr, link_module, name, getattr(link_module, name))
            setattr(link_module, name, value)

    def tearDown(self):
        for side in self.sides:
            side.link._end("test over")
            side.link.thread.join(1)
        self.sides = []

    def pair(self, net, a="cone", b="cone", keys=(None, None)):
        self.sides = [Side(net, "8.0.0.1", a, keys[0]), Side(net, "8.0.0.2", b, keys[1])]
        return self.sides

    def connect(self, one, two, seconds=5):
        one.link.start(two.code)
        time.sleep(0.1)  # people never press Enter at the same moment
        two.link.start(one.code)
        return until(lambda: one.link.state == two.link.state == "connected", seconds)


class NetworkTest(Connected):
    def test_two_home_routers(self):
        for _ in range(4):  # random keys, so both role orders are covered
            net = Net()
            one, two = self.pair(net)
            self.assertTrue(self.connect(one, two))
            self.assertGreater(one.router.blocked + two.router.blocked, 0, "routers did filter")
            one.link.send_text("hello")
            two.link.send_text("namaste \u0928")
            self.assertTrue(until(lambda: two.texts() == ["hello"] and one.texts() == ["namaste \u0928"]))
            self.assertFalse(any(b"hello" in packet for packet, _, _ in net.log))
            self.tearDown()

    def test_symmetric_with_open_router_works_by_learning_the_port(self):
        for kinds in (("symmetric", "open"), ("open", "symmetric")):
            one, two = self.pair(Net(), *kinds)
            self.assertTrue(self.connect(one, two))
            self.tearDown()

    def test_symmetric_nat_is_noticed_and_fails_honestly(self):
        one, two = self.pair(Net(), "symmetric", "symmetric")
        self.assertTrue(one.link.symmetric_nat)
        self.assertFalse(self.connect(one, two, 1))

    def test_lost_and_copied_packets_keep_messages_whole_and_in_order(self):
        one, two = self.pair(Net(loss=0.4, copies=2))
        self.assertTrue(self.connect(one, two, 15))
        want = [str(i) for i in range(40)]
        for text in want:
            one.link.send_text(text)
        self.assertTrue(until(lambda: len(two.texts()) >= 40, 15))
        self.assertEqual(two.texts(), want)

    def test_replaying_everything_from_a_stranger_changes_nothing(self):
        net = Net()
        one, two = self.pair(net)
        self.assertTrue(self.connect(one, two))
        one.link.send_text("pay 100")
        self.assertTrue(until(lambda: two.texts() == ["pay 100"]))
        peers = one.link.peer, two.link.peer
        for packet, _, _ in list(net.log):
            for side in self.sides:
                side.sock.inbox.put((packet, ("6.6.6.6", 666)))
        for side in self.sides:
            self.assertTrue(until(side.sock.inbox.empty))
        time.sleep(0.1)
        self.assertEqual(two.texts(), ["pay 100"])
        self.assertEqual((one.link.peer, two.link.peer), peers)
        self.assertEqual({one.link.state, two.link.state}, {"connected"})

    def test_junk_is_never_answered(self):
        net = Net()
        one, two = self.pair(net)
        one.link.start(two.code)
        stranger = ("6.6.6.6", 666)
        for i in range(3000):
            one.sock.inbox.put((bytes([0x50 + i % 4]) + os.urandom(random.randint(0, 200)), stranger))
        self.assertTrue(until(one.sock.inbox.empty, 10))
        self.assertFalse(any(target == stranger for _, _, target in net.log))
        two.link.start(one.code)
        self.assertTrue(until(lambda: one.link.state == two.link.state == "connected"))

    def test_changed_packets_do_not_connect(self):
        net = Net()
        one, two = self.pair(net)
        net.tamper = lambda packet: packet[:-1] + bytes([packet[-1] ^ 1])
        self.assertFalse(self.connect(one, two, 0.7))

    def test_a_third_device_cannot_join(self):
        net = Net()
        one, two = self.pair(net)
        thief = Side(net, "8.0.0.3", "open")
        self.sides.append(thief)
        thief.link.start(one.code)          # knows the code of one
        one.link.start(two.code)            # but one expects two
        self.assertFalse(until(lambda: "connected" in (one.link.state, thief.link.state), 0.7))

    def test_old_code_is_useless(self):
        net = Net()
        keys = new_key(), new_key()
        one, two = self.pair(net, keys=keys)
        old = one.code
        self.tearDown()
        one, two = self.pair(net, keys=keys)
        two.link.start(old)
        one.link.start(two.code)
        self.assertFalse(until(lambda: one.link.state == "connected", 0.7))

    def test_goodbye(self):
        one, two = self.pair(Net())
        self.assertTrue(self.connect(one, two))
        one.link.close()
        self.assertTrue(until(lambda: two.link.reason == "the other side left"))


class FilesTest(Connected):
    def share_pair(self, **net):
        folders = []
        for _ in range(2):
            temporary = tempfile.TemporaryDirectory()
            self.addCleanup(temporary.cleanup)
            folders.append(pathlib.Path(temporary.name).resolve() / "share")  # nobody else writes next to it
            folders[-1].mkdir()
        net = Net(**net)
        self.sides = [Side(net, f"8.0.0.{i + 1}", "cone", folder=folder) for i, folder in enumerate(folders)]
        self.assertTrue(self.connect(*self.sides, 15))
        return (*self.sides, *folders)

    def test_both_ways_with_loss(self):
        one, two, a, b = self.share_pair(loss=0.05, copies=2)
        big = os.urandom(300_001)
        (a / "sub").mkdir()
        (a / "sub" / "big \u0928.bin").write_bytes(big)
        (a / "empty.txt").write_bytes(b"")
        (b / "exact.bin").write_bytes(big[:2200])
        two.link.files.get("*")
        one.link.files.get("1")
        self.assertEqual((b / "received-from-x/sub/big \u0928.bin").read_bytes(), big)
        self.assertEqual((b / "received-from-x/empty.txt").read_bytes(), b"")
        self.assertEqual((a / "received-from-x/exact.bin").read_bytes(), big[:2200])
        self.assertEqual([p.name for p in (b / "received-from-x").iterdir() if p.is_file()], ["empty.txt"])
        # what was received is not offered back, and never overwritten
        self.assertEqual([file[0] for file in one.link.files.list()[1]], ["exact.bin"])
        (b / "received-from-x/empty.txt").write_bytes(b"mine now")
        two.link.files.get("empty.txt")
        self.assertEqual((b / "received-from-x/empty.txt").read_bytes(), b"mine now")

    def test_many_files_need_many_pages(self):
        one, two, a, _ = self.share_pair()
        for i in range(150):
            (a / f"file number {i:03}.txt").write_text(str(i))
        self.assertEqual(len(two.link.files.list()[1]), 150)
        self.assertRaises(TransferError, two.link.files.get, "../secret")

    def test_hostile_peer_cannot_write_outside(self):
        one, two, a, b = self.share_pair()
        (a / "x").write_bytes(b"evil")
        share = one.link.files.share
        real = share.scan

        def lie():
            real()
            size, changed = share.files[0][1:]
            share.files = [(name, size, changed) for name in
                           ("../out", "/abs", "C:/abs", "a/../../out", "..\\out", ".bashrc", "nul.txt", "a:b")]
        share.scan = lie
        before = sorted(b.parent.iterdir())
        two.link.files.get("*")
        self.assertEqual(sorted(b.parent.iterdir()), before)
        self.assertEqual([p for p in b.rglob("*") if p.is_file()], [])
        refused = [text for kind, text in two.events if kind == "log" and "REFUSED" in text]
        self.assertEqual(len(refused), 8)

    def test_file_changed_during_the_transfer_is_not_saved(self):
        one, two, a, b = self.share_pair()
        (a / "x").write_bytes(b"1" * 5000)
        share = one.link.files.share
        real = share.read

        def change(number, index, offset):
            if offset:
                (a / "x").write_bytes(b"2" * 6000)
            return real(number, index, offset)
        share.read = change
        two.link.files.get("x")
        self.assertFalse((b / "received-from-x/x").exists())


    def slow(self, side, pause=0.002):
        """Makes this side answer slowly, and counts what it is asked for."""
        real, asked = side.link.files.share.read, []

        def read(*what):
            asked.append(what)
            time.sleep(pause)
            return real(*what)
        side.link.files.share.read = read
        return asked

    def test_download_goes_on_after_a_drop(self):
        one, two, a, b = self.share_pair()
        big = os.urandom(600_000)
        (a / "big").write_bytes(big)
        asked = self.slow(one)
        worker = threading.Thread(target=two.link.files.get, args=("big",))
        worker.start()
        self.assertTrue(until(lambda: len(asked) > 100))
        one.router.net.down = True
        self.assertTrue(until(lambda: two.link.state == "reconnecting"))
        time.sleep(0.5)
        self.assertTrue(worker.is_alive())
        self.assertRaises(TransferError, two.link.files.list)  # busy, and does not hang
        one.router.net.down = False
        worker.join(10)
        self.assertEqual((b / "received-from-x/big").read_bytes(), big)
        self.assertLess(len(asked), 546 + 300)
        self.assertEqual([p.name for p in (b / "received-from-x").iterdir()], ["big"])

    def test_download_goes_on_after_a_restart(self):
        one, two, a, b = self.share_pair()
        big = os.urandom(600_000)
        (a / "big").write_bytes(big)
        (a / "second").write_bytes(b"2")
        asked = self.slow(one)
        failed = []

        def work():
            try:
                two.link.files.get("*")
            except TransferError as error:
                failed.append(error)
        worker = threading.Thread(target=work)
        worker.start()
        self.assertTrue(until(lambda: len(asked) > 300))
        two.link._end("killed")
        worker.join(5)
        self.assertEqual(len(failed), 1)
        # the program of `two` starts again with the same key; `one` kept running
        again = Side(one.router.net, "8.0.0.2", "cone", two.link.identity, b)
        self.sides.append(again)
        again.link.start(one.link.my_code)
        self.assertTrue(one.link.use_code(again.code))
        self.assertTrue(until(lambda: one.link.state == again.link.state == "connected"))
        before = len(asked)
        again.link.files.resume()
        self.assertEqual((b / "received-from-x/big").read_bytes(), big)
        self.assertEqual((b / "received-from-x/second").read_bytes(), b"2")
        self.assertLess(len(asked) - before, 400)  # 546 parts in all
        self.assertEqual(len(list((b / "received-from-x").iterdir())), 2)

    def test_file_changed_between_sessions_starts_over(self):
        one, two, a, b = self.share_pair()
        (a / "x").write_bytes(b"1" * 5000)
        _, [(name, size, changed)] = two.link.files.list()
        inbox = b / "received-from-x"
        inbox.mkdir()
        data, note, have = two.link.files._unfinished(inbox, name, size, changed)
        self.assertEqual(have, 0)
        data.write_bytes(b"1" * 4400)
        note.write_bytes(b"4")
        self.assertEqual(two.link.files._unfinished(inbox, name, size, changed)[2], 4)
        note.write_bytes(b"5")  # a note ahead of the data is not believed
        self.assertEqual(two.link.files._unfinished(inbox, name, size, changed)[2], 0)
        note.write_bytes(b"4")
        (a / "x").write_bytes(b"2" * 5001)
        two.link.files.get("x")
        self.assertEqual((inbox / "x").read_bytes(), b"2" * 5001)
        self.assertEqual(len(list(inbox.iterdir())), 1)


class ReconnectTest(Connected):
    def drop(self, net, *sides):
        net.down = True
        self.assertTrue(until(lambda: all(s.link.state == "reconnecting" for s in sides)))

    def linked(self):
        return until(lambda: all(s.link.state == "connected" for s in self.sides))

    def test_back_by_itself_and_waiting_messages_arrive_once(self):
        net = Net()
        one, two = self.pair(net)
        self.assertTrue(self.connect(one, two))
        self.drop(net, one, two)
        one.link.send_text("while down 1")
        one.link.send_text("while down 2")
        time.sleep(0.5)
        net.down = False
        self.assertTrue(self.linked())
        self.assertTrue(until(lambda: len(two.texts()) == 2))
        self.assertEqual(two.texts(), ["while down 1", "while down 2"])
        self.assertIn("back", [kind for kind, _ in one.events])
        self.assertNotIn("newcode", [kind for kind, _ in one.events + two.events])

    def test_changed_address_needs_the_new_code_on_the_other_side_only(self):
        for changed in (0, 1):
            net = Net()
            sides = self.pair(net)
            self.assertTrue(self.connect(*sides))
            self.drop(net, *sides)
            moved, stayed = sides[changed], sides[1 - changed]
            moved.router.restart()
            net.down = False
            self.assertTrue(until(lambda: any(kind == "newcode" for kind, _ in moved.events), 8))
            time.sleep(0.3)
            self.assertEqual(moved.link.state, "reconnecting")
            code = [value for kind, value in moved.events if kind == "newcode"][-1]
            self.assertFalse(stayed.link.use_code(code))
            self.assertTrue(self.linked())
            moved.link.send_text("moved")
            self.assertTrue(until(lambda: stayed.texts() == ["moved"]))
            self.tearDown()

    def test_wrong_and_old_codes_are_refused(self):
        net = Net()
        one, two = self.pair(net)
        self.assertTrue(self.connect(one, two))
        stranger = Side(net, "8.0.0.3", "cone")
        self.sides.append(stranger)
        self.assertRaises(Rejected, one.link.use_code, stranger.code)
        self.assertRaises(Rejected, one.link.use_code, one.code)
        one.link.peer_nonce = b"n" * 16  # as if `two` had been restarted since
        self.assertRaises(Rejected, one.link.use_code, two.code)
        self.assertEqual(one.link.state, "connected")

    def test_replay_while_reconnecting_does_not_fool_us(self):
        net = Net()
        one, two = self.pair(net)
        self.assertTrue(self.connect(one, two))
        one.link.send_text("once")
        self.assertTrue(until(lambda: two.texts() == ["once"]))
        self.drop(net, one, two)
        sent = len(net.log)
        for packet, _, _ in net.log[:sent]:
            for side in (one, two):
                if packet[:1] != b"\x53" or side.link.channel is None:
                    side.sock.inbox.put((packet, ("6.6.6.6", 666)))
        # only what each side already received, or would be receiving back from itself
        received = [p for p, _, target in net.log[:sent] if target[0] == "8.0.0.2" and p[:1] == b"\x53"]
        highest = two.link.channel._highest
        for packet in received:
            if struct.unpack("<Q", packet[1:9])[0] <= highest:
                two.sock.inbox.put((packet, ("6.6.6.6", 666)))
        self.assertTrue(until(lambda: one.sock.inbox.empty() and two.sock.inbox.empty()))
        time.sleep(0.1)
        self.assertEqual({one.link.state, two.link.state}, {"reconnecting"})
        self.assertFalse(any(target == ("6.6.6.6", 666) for _, _, target in net.log))
        self.assertEqual(two.texts(), ["once"])


class ShareTest(unittest.TestCase):
    def test_what_is_offered(self):
        with tempfile.TemporaryDirectory() as name:
            root = pathlib.Path(name).resolve()
            for inside in ("in", ".git", "received-from-linux-pc"):
                (root / inside).mkdir()
                (root / inside / "f").write_bytes(b"x")
            (root / ".env").write_bytes(b"secret")
            outside = root.parent / (root.name + "-outside")
            outside.mkdir()
            self.addCleanup(outside.rmdir)
            try:
                os.symlink(outside, root / "link")
            except OSError:
                pass  # Windows without the right to make links
            share = Share(root)
            self.assertEqual([f[0] for f in share.scan()], ["in/f"])
            self.assertEqual(share.read(share.number, 0, 0), b"x")
            self.assertIsNone(share.read(share.number, 0, 1))
            self.assertIsNone(share.read(share.number, 1, 0))
            self.assertIsNone(share.read(share.number + 1, 0, 0))
            share.close()
            self.assertEqual(Share(None).scan(), [])

    def test_folders_that_are_never_shared(self):
        home = pathlib.Path.home()
        keys = home / ".udp-punch"
        for folder in (home, home.parent, pathlib.Path(home.anchor), keys):
            self.assertTrue(why_not_share(folder, keys))
        self.assertIsNone(why_not_share(home / "some-folder", keys))

    def test_names(self):
        for good in ("a", "a/b c.txt", "\u0928.txt", "a..b"):
            self.assertTrue(safe_name(good), good)
        for bad in ("", "/a", "a//b", "a/", "..", "a/..", "a\\b", "a:b", "COM1", "aux.txt", "a.", "a ", "\x1b[2J",
                    "x" * 201, "a/" * 500 + "a", "\u202etxt.exe"):
            self.assertFalse(safe_name(bad), bad)


class SecureTest(unittest.TestCase):
    def handshake(self):
        a, b = new_key(), new_key()
        one, two = Handshake(True, a, pub(b), b"p"), Handshake(False, b, pub(a), b"p")
        two.read(one.write())
        one.read(two.write())
        return Channel(*one.split()), Channel(*two.split())

    def test_channel_replay_window(self):
        one, two = self.handshake()
        packets = [one.seal(b"S", str(i).encode()) for i in range(1100)]
        self.assertEqual(two.open(packets[5]), (b"5", True))
        self.assertEqual(two.open(packets[3]), (b"3", False))
        for i in (3, 5):
            self.assertRaises(Rejected, two.open, packets[i])
        two.open(packets[1099])
        self.assertRaises(Rejected, two.open, packets[4])   # too old
        two.open(packets[1000])
        self.assertRaises(Rejected, two.open, packets[1000])

    def test_forged_packet_does_not_move_the_window(self):
        one, two = self.handshake()
        forged = b"S" + struct.pack("<Q", 2 ** 40) + os.urandom(40)
        self.assertRaises(Rejected, two.open, forged)
        self.assertEqual(two.open(one.seal(b"S", b"x")), (b"x", True))
        self.assertRaises(Rejected, one.open, one.seal(b"S", b"mirror"))

    def test_bad_handshake_leaves_state_usable(self):
        a, b = new_key(), new_key()
        one, two = Handshake(True, a, pub(b), b"p"), Handshake(False, b, pub(a), b"p")
        good = one.write()
        self.assertRaises(Rejected, two.read, good[:-1] + bytes([good[-1] ^ 1]))
        self.assertRaises(Rejected, two.read, bytes(48))  # low-order key
        two.read(good)
        one.read(two.write())
        self.assertEqual(one.split(), two.split()[::-1])

    def test_codes(self):
        key = pub(new_key())
        raw, text = make_code(key, bytes(16), [("8.8.4.4", 5), ("127.0.0.1", 5), ("224.0.0.1", 5)])
        self.assertEqual(read_code(f" {text[:20]}\n{text[20:]} "), (raw, key, [("8.8.4.4", 5)]))
        for bad in ("", "hello", text[:-1], text[:30] + "AAAA" + text[34:], text + "A" * 400, "UP1-\u0928"):
            self.assertRaises(Rejected, read_code, bad)

    def test_safety_number_changes_with_either_key(self):
        a, b, c = (pub(new_key()) for _ in range(3))
        self.assertEqual(safety_number(a, b), safety_number(b, a))
        self.assertNotEqual(safety_number(a, b), safety_number(a, c))

    def test_gate_belongs_to_one_session(self):
        a, b = new_key(), new_key()
        self.assertEqual(Gate(b, pub(a), b"1").unwrap(Gate(a, pub(b), b"1").wrap(b"P", b"x")), b"x")
        self.assertRaises(Rejected, Gate(b, pub(a), b"2").unwrap, Gate(a, pub(b), b"1").wrap(b"P"))

    def test_stun_junk(self):
        rng = random.Random(1)
        for _ in range(5000):
            head = struct.pack("!HHI", 0x0101, 40, STUN_COOKIE) + bytes(12)
            parse_stun(head + rng.randbytes(40), bytes(12))
        self.assertIsNone(parse_stun(head + bytes(40), b"x" * 12))

    def test_terminal_codes_are_hidden(self):
        self.assertNotIn("\x1b", clean("\x1b[2Jhi"))


if __name__ == "__main__":
    unittest.main()
