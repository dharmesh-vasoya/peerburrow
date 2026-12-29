"""This device's secret key, and the keys of the devices we trust."""
import contextlib
import json
import os
import re
import threading

from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

NAME = re.compile(r"[A-Za-z0-9_-]{1,32}")  # what a device may be called


_settings = threading.RLock()  # threads of this program change them one after the other


class KeyProblem(Exception):
    pass


def load_identity(home):
    """This device's long-term key. It never leaves this folder."""
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = home / "identity.key"
    try:
        handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        if os.name == "posix" and path.stat().st_mode & 0o077:
            raise KeyProblem(f"Other users can read {path}. Fix it with: chmod 600 {path}")
        data = path.read_bytes()
        if len(data) != 32:
            raise KeyProblem(f"{path} is damaged. Delete it to make a new identity.")
        return X25519PrivateKey.from_private_bytes(data)
    key = X25519PrivateKey.generate()
    with os.fdopen(handle, "wb") as file:
        file.write(key.private_bytes_raw())
    return key


def load_peers(home):
    path = home / "peers.json"
    return json.loads(path.read_text("utf-8")) if path.exists() else {}


def save_peers(home, peers):
    _save(home / "peers.json", peers)


def load_settings(home):
    path = home / "settings.json"
    with _settings:
        return json.loads(path.read_text("utf-8")) if path.exists() else {}


@contextlib.contextmanager
def change_settings(home):
    """Gives the settings and saves them at the end, unless something went wrong.
    Take no other lock inside."""
    with _settings:
        settings = load_settings(home)
        yield settings
        _save(home / "settings.json", settings)


def _save(path, data):
    """All or nothing, and readable only by this user."""
    temporary = path.with_name(path.name + ".new")
    temporary.unlink(missing_ok=True)
    with os.fdopen(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
        json.dump(data, file, indent=2)
    os.replace(temporary, path)
