"""Real local web connections, through two simulated routers."""
import hashlib
import json
import os
import random
import socket
import struct
import threading
import time
import unittest

import streams as streams_module
from streams import ARRIVED, END, OFFERS, OPEN, RESET, SEGMENT, Streams
from version import VERSION
from test_punch import Connected, Net, until


class LocalServer:
    """Answers "GET n" with n bytes, or repeats what it gets after "ECHO"."""

    def __init__(self, family=socket.AF_INET):
        self.listener = socket.create_server(("::1" if family == socket.AF_INET6 else "127.0.0.1", 0), family=family)
        self.port = self.listener.getsockname()[1]
        self.data = os.urandom(3_000_000)
        self.connections = 0
        threading.Thread(target=self.accept, daemon=True).start()

    def stop(self):
        try:  # on Linux close() alone lets one more visitor in while accept() waits
            self.listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.listener.close()

    def accept(self):
        while True:
            try:
                sock = self.listener.accept()[0]
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self.serve, args=(sock,), daemon=True).start()

    def serve(self, sock):
        try:
            with sock:
                line = b""
                while not line.endswith(b"\n"):
                    if not (new := sock.recv(1)):
                        return  # the visitor left without a word
                    line += new
                if line.startswith(b"GET"):
                    sock.sendall(self.data[:int(line[4:])])
                while line.startswith(b"ECHO") and (new := sock.recv(65536)):
                    sock.sendall(new)
        except OSError:
            pass


class StreamsTest(Connected):
    def tunnel(self, offer=True, family=socket.AF_INET, **net):
        self.net = Net(**net)
        one, two = self.pair(self.net)
        self.server = LocalServer(family)
        self.addCleanup(self.server.stop)
        self.events = []
        self.here = Streams(one.link, lambda *e: self.events.append(e))
        self.there = Streams(two.link, lambda *e: self.events.append(e))
        self.assertTrue(self.connect(one, two, 15))
        if offer:
            self.there.set_offers({self.server.port: "Website"})
            self.assertTrue(until(lambda: self.there.offers))
        self.port = self.here.listen(self.server.port)

    def visit(self, timeout=20):
        return socket.create_connection(("127.0.0.1", self.port), timeout=timeout)

    def fetch(self, size, sock=None):
        with sock or self.visit() as sock:
            sock.sendall(b"GET %d\n" % size)
            parts = []
            while data := sock.recv(65536):
                parts.append(data)
        return b"".join(parts)

    def clean(self):
        self.assertTrue(until(lambda: not self.here.streams and not self.there.streams),
                        [vars(s) for s in (*self.here.streams.values(), *self.there.streams.values())])

    def test_pages_of_all_sizes(self):
        self.tunnel()
        for size in (0, 1, 1099, 1100, 1101, 2200, 70_000, 3_000_000):
            self.assertEqual(self.fetch(size), self.server.data[:size], size)
        self.clean()
        self.assertFalse(any(self.server.data[:40] in packet for packet, _, _ in self.net.log))

    def test_heavy_loss_and_copies(self):
        self.tunnel(loss=0.15, copies=2)
        self.assertEqual(hashlib.sha256(self.fetch(400_000)).digest(),
                         hashlib.sha256(self.server.data[:400_000]).digest())
        self.clean()

    def test_many_at_once_like_a_browser(self):
        self.tunnel(loss=0.02)
        results = {}

        def work(i):
            results[i] = self.fetch(20_000 + i) == self.server.data[:20_000 + i]
        workers = [threading.Thread(target=work, args=(i,)) for i in range(40)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(20)
        self.assertEqual(list(results.values()), [True] * 40)
        self.clean()

    def test_both_directions_and_half_closed(self):
        self.tunnel(loss=0.03)
        data = os.urandom(500_000)
        got = []
        with self.visit() as sock:
            def read():
                while new := sock.recv(65536):
                    got.append(new)
            reader = threading.Thread(target=read)
            reader.start()
            sock.sendall(b"ECHO\n" + data)
            sock.shutdown(socket.SHUT_WR)
            reader.join(20)
        self.assertEqual(b"".join(got), data)
        self.clean()

    def test_only_offered_ports(self):
        self.tunnel(offer=False)
        with self.visit() as sock:
            self.assertEqual(self.read_end(sock), b"")
        self.assertEqual(self.server.connections, 0)
        self.assertTrue(any("REFUSED" in str(value) for _, value in self.events))

    def read_end(self, sock):
        try:
            return sock.recv(10)
        except ConnectionError:
            return b""

    def test_taking_the_offer_back_ends_open_connections(self):
        self.tunnel()
        with self.visit() as sock:
            sock.sendall(b"ECHO\nhi")
            self.assertEqual(sock.recv(10), b"hi")
            self.there.set_offers({})
            self.assertEqual(self.read_end(sock), b"")
        self.clean()

    def test_peer_learns_the_offers(self):
        self.tunnel()
        self.assertTrue(until(lambda: ("offers", {self.server.port: "Website"}) in self.events, 7))

    def test_versions(self):
        self.tunnel(offer=False)
        self.assertTrue(until(lambda: self.events.count(("version", VERSION)) == 2, 7))
        for body, shown in ((b"", "older than 1.3"), (b"2.10", "2.10"), (b"1.4\x1b[2J", "older than 1.3"),
                            (b"9" * 500, "older than 1.3"), ("1.\u0663".encode(), "older than 1.3")):
            self.here._their_version(body)
            self.assertEqual(self.here.version, shown)

    def test_nothing_listens(self):
        self.tunnel()
        self.server.stop()
        with self.visit() as sock:
            self.assertEqual(self.read_end(sock), b"")
        self.assertTrue(any("nothing answers" in str(value) for _, value in self.events))

    @unittest.skipUnless(socket.has_ipv6, "no IPv6")
    def test_server_only_on_ipv6(self):
        real, listen = Streams.listen, []

        def elsewhere(streams, port):  # both devices are this computer: keep IPv4 of that port empty
            listen.append(socket.socket())
            listen[0].bind(("127.0.0.1", port))
            return real(streams, port)
        Streams.listen = elsewhere
        self.addCleanup(setattr, Streams, "listen", real)
        self.addCleanup(lambda: listen[0].close())
        self.tunnel(family=socket.AF_INET6)
        self.assertEqual(self.fetch(5000), self.server.data[:5000])

    def test_download_survives_a_drop(self):
        self.tunnel()
        with self.visit() as sock:
            sock.sendall(b"GET 3000000\n")
            got = sock.recv(1000)
            self.net.down = True
            self.assertTrue(until(lambda: self.sides[0].link.state == "reconnecting"
                                  and self.sides[1].link.state == "reconnecting"))
            time.sleep(0.3)
            self.net.down = False
            while new := sock.recv(65536):
                got += new
        self.assertEqual(got, self.server.data)

    def test_slow_reader_does_not_fill_the_memory(self):
        self.tunnel()
        with self.visit() as sock:
            sock.sendall(b"GET 3000000\n")
            time.sleep(1)
            stream = next(iter(self.here.streams.values()))
            far = next(iter(self.there.streams.values()))
            self.assertLessEqual(len(stream.outbox) + sum(map(len, stream.early.values())), streams_module.WINDOW)
            self.assertLessEqual(len(far.unsent) + far.unarrived, streams_module.SEND_BUFFER + 65536)
            got = b""
            while new := sock.recv(65536):
                got += new
            self.assertEqual(got, self.server.data)

    def test_listens_only_on_this_computer(self):
        self.tunnel()
        self.assertEqual({s.getsockname()[0] for s in self.here.listeners.values()}, {"127.0.0.1"})
        port = self.port
        self.sides[0].link.close()
        self.here.thread.join(3)
        self.assertFalse(self.here.thread.is_alive())
        self.assertRaises(OSError, socket.create_connection, ("127.0.0.1", port), 3)

    def test_hostile_peer(self):
        self.tunnel()
        with self.visit() as sock:
            sock.sendall(b"ECHO\nhi")
            self.assertEqual(sock.recv(10), b"hi")
            victim = self.there
            number = next(iter(victim.streams))
            rng = random.Random(5)
            head = struct.pack("!I", number)
            for _ in range(3000):
                victim.receive(rng.choice((OPEN, SEGMENT, ARRIVED, OFFERS, 99)),
                               rng.choice((b"", struct.pack("!I", rng.randrange(2 ** 32)))) + rng.randbytes(rng.randrange(40)))
                if not rng.randrange(300):
                    time.sleep(0.01)
            stream = victim.streams[number]
            for i in range(3000):  # many tiny early pieces
                victim.receive(SEGMENT, head + struct.pack("!QB", stream.expected + 5 + 2 * i, 0) + b"x")
                if not i % 500:
                    time.sleep(0.02)
            victim.receive(SEGMENT, head + struct.pack("!QB", 2 ** 63, 0) + b"x")
            self.assertTrue(until(lambda: not victim.inbox))
            self.assertLessEqual(len(stream.early), streams_module.WINDOW // 256)
            victim.receive(ARRIVED, head + struct.pack("!BQQ", END, 2 ** 40, 2 ** 40))  # bytes never sent
            self.assertEqual(self.read_end(sock), b"")
        for i in range(streams_module.MAX_STREAMS + 50):
            number = (0 if self.sides[1].link.initiator else 0x80000000) | 5000 + i
            victim.receive(OPEN, struct.pack("!IH", number, self.server.port))
        self.assertTrue(until(lambda: not victim.inbox))
        self.assertLessEqual(len(victim.streams), streams_module.MAX_STREAMS)
        for number in list(victim.streams):
            victim.receive(RESET, struct.pack("!I", number))
        self.assertTrue(until(lambda: not victim.streams))
        self.assertEqual(self.fetch(3000), self.server.data[:3000])

    def test_no_circle(self):
        self.tunnel(offer=False)
        port = self.there.listen(4)  # a tunnel end, offered back by mistake
        self.there.set_offers({port: "x"})
        self.assertTrue(until(lambda: self.there.offers))
        self.port = self.here.listen(port)
        with self.visit() as sock:
            self.assertEqual(self.read_end(sock), b"")
        self.clean()

    def test_a_ring_during_waking_up_is_not_lost(self):
        self.tunnel(offer=False)
        streams, real = self.here, self.here._bell

        class Bell:  # another thread rings at the worst moment
            def recv(self, size):
                streams._ring()
                return real.recv(size)

            def close(self):
                real.close()
        streams._bell = Bell()
        streams._ring()
        self.assertTrue(until(lambda: not streams.rung, 2), "it would never wake up in time again")

    def test_bad_offers_are_ignored(self):
        self.tunnel(offer=False)
        before = len(self.events)
        for bad in (b"", b"{}x", b"[1]", b'[["a","80"]]', b'[["a",0]]', b'[["a",true]]', b"[[1,80]]", b"\xff"):
            self.here._their_offers(bad)
        self.assertEqual(len([e for e in self.events[before:] if e[0] == "offers" and e[1]]), 0)
        self.here._their_offers(json.dumps([["a\x1b[2J" + "b" * 50, 80]]).encode())
        name = self.events[-1][1][80]
        self.assertEqual((len(name), "\x1b" in name), (32, False))


if __name__ == "__main__":
    unittest.main()
