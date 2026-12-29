"""Keeps a small secret on this device, encrypted by the system.

Windows: DPAPI, only this Windows account can open it. Linux: a random key in
the desktop's keyring (through `secret-tool`). Android brings its own, see
phone.py. Without any of them nothing is kept: there is no weaker fallback.

`context` says what the secret is for; it opens only with the same context.
"""
import base64
import os
import shutil
import subprocess
import sys

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305


class VaultProblem(Exception):
    pass


class WindowsVault:
    def _call(self, name, data, context):
        import ctypes
        from ctypes import wintypes

        class Blob(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char))]

        def blob(content):
            return Blob(len(content), ctypes.cast(ctypes.create_string_buffer(content, len(content)),
                                                  ctypes.POINTER(ctypes.c_char)))
        crypt, kernel, out = ctypes.WinDLL("crypt32"), ctypes.WinDLL("kernel32"), Blob()
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        no_window = 1
        if not getattr(crypt, name)(ctypes.byref(blob(data)), None, ctypes.byref(blob(context)), None, None,
                                    no_window, ctypes.byref(out)):
            raise VaultProblem("Windows did not open the saved secret")
        try:
            return ctypes.string_at(out.data, out.size)
        finally:
            kernel.LocalFree(out.data)

    def protect(self, data, context):
        return base64.b64encode(self._call("CryptProtectData", data, context)).decode()

    def unprotect(self, text, context):
        return self._call("CryptUnprotectData", base64.b64decode(text), context)


class KeyringVault:
    NAME = ("application", "udp-punch", "purpose", "wake-passwords")

    def __init__(self):
        self.key = None

    def _run(self, *arguments, **options):
        try:
            done = subprocess.run(["secret-tool", *arguments], capture_output=True, timeout=30, **options)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise VaultProblem("the keyring does not answer") from error
        return done.returncode, done.stdout

    def _key(self, create):
        if not self.key:
            code, found = self._run("lookup", *self.NAME)
            if code or not found.strip():
                if not create:
                    raise VaultProblem("the key is not in the keyring")
                made = base64.b64encode(os.urandom(32))
                self._run("store", "--label=PeerBurrow", *self.NAME, input=made)
                found = self._run("lookup", *self.NAME)[1]
                if found.strip() != made:
                    raise VaultProblem("the keyring did not keep the key")
            self.key = base64.b64decode(found)
        return ChaCha20Poly1305(self.key)

    def protect(self, data, context):
        nonce = os.urandom(12)
        return base64.b64encode(nonce + self._key(True).encrypt(nonce, data, context)).decode()

    def unprotect(self, text, context):
        sealed = base64.b64decode(text)
        try:
            return self._key(False).decrypt(sealed[:12], sealed[12:], context)
        except (InvalidTag, ValueError) as error:
            raise VaultProblem("the saved secret is damaged") from error


def system_vault():
    """The one of this system, or None."""
    if sys.platform == "win32":
        return WindowsVault()
    if sys.platform == "linux" and shutil.which("secret-tool") and os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return KeyringVault()
    return None
