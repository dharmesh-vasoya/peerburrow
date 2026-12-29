"""The system's own encryption for saved wake passwords. Uses the real one."""
import os
import pathlib
import sys
import tempfile
import threading
import unittest

import vault
from keys import change_settings, load_settings
from vault import KeyringVault, VaultProblem, WindowsVault, system_vault


class FakeKeyring(KeyringVault):
    """The same code with a keyring in memory."""

    def __init__(self, stored):
        super().__init__()
        self.stored = stored

    def _run(self, *arguments, input=None):
        if arguments[0] == "store":
            self.stored["key"] = input
            return 0, b""
        return (0, self.stored["key"]) if "key" in self.stored else (1, b"")


class VaultTest(unittest.TestCase):
    def check(self, one, two):
        secret = os.urandom(32)
        text = one.protect(secret, b"wake phone")
        self.assertNotIn(secret.hex(), text)
        self.assertNotEqual(text, one.protect(secret, b"wake phone"))
        self.assertEqual(two.unprotect(text, b"wake phone"), secret)  # also after a restart
        self.assertRaises(VaultProblem, two.unprotect, text, b"wake laptop")
        changed = text[:60] + ("A" if text[60] != "A" else "B") + text[61:]
        for bad in (changed, "", "AAAA"):
            self.assertRaises(VaultProblem, two.unprotect, bad, b"wake phone")

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_windows(self):
        self.assertIsInstance(system_vault(), WindowsVault)
        self.check(WindowsVault(), WindowsVault())

    def test_keyring(self):
        stored = {}
        self.check(FakeKeyring(stored), FakeKeyring(stored))
        self.assertRaises(VaultProblem, FakeKeyring({}).unprotect, "AAAA", b"x")

    def test_settings_changed_by_many_threads(self):
        with tempfile.TemporaryDirectory() as folder:
            home, problems = pathlib.Path(folder), []

            def work(name):
                try:
                    for i in range(20):
                        with change_settings(home) as settings:
                            settings[f"{name}-{i}"] = i
                        load_settings(home)
                except OSError as problem:
                    problems.append(problem)
            threads = [threading.Thread(target=work, args=(name,)) for name in range(6)]
            [thread.start() for thread in threads]
            [thread.join() for thread in threads]
            self.assertEqual((problems, len(load_settings(home))), ([], 120))

    def test_keyring_that_does_not_keep(self):
        broken = FakeKeyring({})
        broken._run = lambda *arguments, input=None: (1, b"")
        self.assertRaises(VaultProblem, broken.protect, b"x", b"y")

    def test_without_a_keyring_nothing_is_saved(self):
        real = vault.sys.platform, vault.shutil.which
        self.addCleanup(lambda: (setattr(vault.sys, "platform", real[0]), setattr(vault.shutil, "which", real[1])))
        vault.sys.platform, vault.shutil.which = "linux", lambda _: None
        self.assertIsNone(system_vault())


if __name__ == "__main__":
    unittest.main()
