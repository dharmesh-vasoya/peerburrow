"""Runs inside the app on a simulator, called by EngineTests.swift."""
import hashlib
import io
import json
import os
import pathlib
import ssl
import sys
import tempfile
import time
import unittest

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

import phone
from meet import Meet
from session import Session
from test_meet import Server
from test_punch import pub, until, watch_threads
from vault import VaultProblem


def run(text):
    """Runs test modules. Gives a report as JSON."""
    out = io.StringIO()
    suite = unittest.defaultTestLoader.loadTestsFromNames(json.loads(text)["modules"])
    result = unittest.TextTestRunner(out, verbosity=2).run(suite)
    return json.dumps({"ok": result.wasSuccessful(), "ran": result.testsRun, "report": out.getvalue(),
                       "skipped": [f"{test}: {why}" for test, why in result.skipped]}).encode()


class CryptoTest(unittest.TestCase):
    """Fixed numbers from the standards."""

    def test_x25519_rfc_7748(self):
        ours = X25519PrivateKey.from_private_bytes(bytes.fromhex(
            "77076d0a7318a57d3c16c17251b26645df4c2f87ebc0992ab177fba51db92c2a"))
        theirs = X25519PrivateKey.from_private_bytes(bytes.fromhex(
            "5dab087e624a8a4b79e17f8b83800ee66f3bb1292618b6fd1c2f8b27ff88e0eb"))
        self.assertEqual(pub(ours).hex(), "8520f0098930a754748b7ddcb43ef75a0dbf3a0d26381af4eba4a98eaa9b4e6a")
        self.assertEqual(pub(theirs).hex(), "de9edb7d7b7dc1b4d35b61c2ece435373f8343c85b78674dadfc7e146f882b4f")
        for private, public in ((ours, theirs), (theirs, ours)):
            shared = private.exchange(X25519PublicKey.from_public_bytes(pub(public)))
            self.assertEqual(shared.hex(), "4a5d9d5ba4ce2de1728e3bf480350f25e07e21c947d19e3376f09b3c1e161742")
        self.assertRaises(ValueError, ours.exchange, X25519PublicKey.from_public_bytes(bytes(32)))

    def test_chacha20_poly1305_rfc_8439(self):
        cipher = ChaCha20Poly1305(bytes(range(0x80, 0xA0)))
        nonce, context = bytes.fromhex("070000004041424344454647"), bytes.fromhex("50515253c0c1c2c3c4c5c6c7")
        plain = (b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip for the future, "
                 b"sunscreen would be it.")
        sealed = cipher.encrypt(nonce, plain, context)
        self.assertEqual(sealed.hex(),
                         "d31a8d34648e60db7b86afbc53ef7ec2a4aded51296e08fea9e2b5a736ee62d6"
                         "3dbea45e8ca9671282fafb69da92728b1a71de0a9e060b2905d6a5b67ecd3b36"
                         "92ddbd7f2d778b8c9803aee328091b58fab324e4fad675945585808b4831d7bc"
                         "3ff4def08e4b7a9de576d26586cec64b61161ae10b594f09e26a7e902ecbd0600691")
        self.assertEqual(cipher.decrypt(nonce, sealed, context), plain)
        self.assertRaises(InvalidTag, cipher.decrypt, nonce, sealed[:-1] + bytes([sealed[-1] ^ 1]), context)
        self.assertRaises(InvalidTag, cipher.decrypt, nonce, sealed, b"other")

    def test_blake2s_rfc_7693(self):
        self.assertEqual(hashlib.blake2s(b"abc").hexdigest(),
                         "508c5e8c327c14e2e1a72ba34eeb452f37458b209ed63a294d999b4c86675982")


class SystemTest(unittest.TestCase):
    def test_it_is_ios(self):
        self.assertEqual(sys.platform, "ios")

    def test_vault_in_the_keychain(self):
        vault = phone.PhoneVault()
        kept = vault.protect(b"k" * 32, b"wake one")
        self.assertEqual(phone.PhoneVault().unprotect(kept, b"wake one"), b"k" * 32)
        self.assertRaises(VaultProblem, vault.unprotect, kept, b"wake two")
        self.assertNotEqual(kept, vault.protect(b"k" * 32, b"wake one"))

    def test_certificates(self):
        self.assertGreater(ssl.create_default_context().cert_store_stats()["x509_ca"], 100)

    def test_real_helper_servers(self):
        """The one test that needs the internet: TLS with checked certificates."""
        meet = Meet(X25519PrivateKey.generate(), print, lambda text: print(text))
        self.addCleanup(meet.watch, {})
        meet.watch({"nobody": pub(X25519PrivateKey.generate())})
        self.assertTrue(until(lambda: meet.online, 30))
        time.sleep(3)
        print("Helper servers reached:", meet.online)


class TwoDevicesTest(unittest.TestCase):
    """Two sessions as the app makes them, first with codes, then through a helper server."""

    def setUp(self):
        watch_threads(self)
        self.server = Server()
        self.addCleanup(self.server.listener.close)
        self.apps, self.roots = [], []
        for name in ("one", "two"):
            temporary = tempfile.TemporaryDirectory()
            self.addCleanup(temporary.cleanup)
            root = pathlib.Path(temporary.name)
            (root / "keys").mkdir(mode=0o700)
            (root / "share").mkdir()
            self.roots.append(root)
            self.apps.append(phone.make_session(root / "keys", root / "received", stun=[], tls=False,
                                                brokers=[self.server.address]))
        self.addCleanup(lambda: [app.shut_down() for app in self.apps])

    def phase(self, phase):
        self.assertTrue(until(lambda: all(app.phase == phase for app in self.apps), 20),
                        [app.state() for app in self.apps])

    def test_pair_transfer_and_connect_again(self):
        one, two = self.apps
        data = os.urandom(5_000_000)
        one.begin("two")
        two.begin("one")
        self.phase("code")
        codes = one.code, two.code
        one.submit_code(codes[1])
        two.submit_code(codes[0])
        self.phase("confirm")
        self.assertEqual(one.safety, two.safety)
        one.confirm(True)
        two.confirm(True)
        self.phase("connected")
        one.say("hello")
        self.assertTrue(until(lambda: [m["text"] for m in two.messages] == ["hello"]))
        one.disconnect()
        self.phase("ended")

        # no codes any more; now with a folder to share
        folder = self.roots[1] / "share"
        (folder / "big.bin").write_bytes(data)
        two.make_files = lambda _, device, on_event: (
            phone.PhoneFiles(folder, self.roots[1] / "received", device, on_event), "share")
        one.connect("two")
        two.connect("one")
        self.phase("connected")
        self.assertTrue(until(lambda: one.remote_files()))
        started = time.monotonic()
        one.get("big.bin")
        self.assertTrue(until(lambda: one.downloads["big.bin"]["status"] == "saved", 60), one.state())
        got = (self.roots[0] / "received/two/big.bin").read_bytes()
        self.assertEqual(hashlib.sha256(got).hexdigest(), hashlib.sha256(data).hexdigest())
        self.assertEqual(one.downloads["big.bin"]["note"], "PeerBurrow/two/big.bin")
        print(f"5 MB in {time.monotonic() - started:.1f} s")

    def test_downloads_are_not_shared(self):
        root = self.roots[0] / "share"
        (root / "received/two").mkdir(parents=True)
        (root / "received/two/theirs.txt").write_text("x")
        (root / "ours.txt").write_text("x")
        names = [file[0] for file in phone.PhoneShare(root, root / "received").look()]
        self.assertEqual(names, ["ours.txt"])


# ------------------ another device, for the test of the whole way through Swift

other = None


def begin_other(text):
    """Starts a second device that shares `folder`. Gives its code."""
    global other
    asked = json.loads(text)
    home = pathlib.Path(asked["home"])
    home.mkdir(mode=0o700, parents=True)

    def make_files(folder, device, on_event):
        return phone.PhoneFiles(pathlib.Path(folder), home / "received", device, on_event), folder
    other = Session(home / "keys", make_files, stun=[], brokers=[], vault=lambda: None)
    other.begin("phone", asked["folder"])
    assert until(lambda: other.phase == "code", 10)
    return other.code.encode()


def other_does(text):
    """Runs a method of the second device. Gives its phase, or what `read` names, as JSON."""
    asked = json.loads(text)
    if asked.get("method"):
        getattr(other, asked["method"])(*asked.get("arguments", []))
    return json.dumps(getattr(other, asked.get("read", "phase"))).encode()


def other_preview(text):
    asked = json.loads(text)
    return other.preview(asked["name"], asked["big"])


def is_paused(_):
    return b"yes" if phone.session.closing else b"no"
