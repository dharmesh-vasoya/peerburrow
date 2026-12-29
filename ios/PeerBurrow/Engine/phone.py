"""The engine on an iPhone. Like phone.py of the Android app: only what the system does differently."""
import json
import os
import pathlib
import re

import _ios  # python_host.c and Platform.swift
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

from files import Files, Share, why_not_share
from keys import KeyProblem
from previews import media_kind
from session import LIVE, REST, Problem, Session
from vault import KeyringVault, VaultProblem

session = None
opened = []  # folders that iOS lets us read until we give them back


class PhoneShare(Share):
    def __init__(self, root, received):
        super().__init__(root)
        # Somebody may share a folder that holds our downloads. Those stay out.
        received = received.resolve()
        self.left_out = f"{received.relative_to(self.root)}/" \
            if root and self.root in received.parents else None

    def look(self):
        return [file for file in super().look() if not self.left_out or not file[0].startswith(self.left_out)]

    def preview(self, name, size, changed, big):
        """iOS makes it. It also knows HEIC photos and videos."""
        with self.open(name) as file:
            if not self.same(file, size, changed):
                return b""
        return _ios.preview(str(self.root / name), media_kind(name) == "video", big)


class PhoneFiles(Files):
    """Downloads go to the app's own folder, which the Files app shows."""

    def __init__(self, root, received, device, on_event):
        super().__init__(None, received / device, on_event)
        self.share = PhoneShare(root, received)

    def finish(self, data_file, name):
        super().finish(data_file, name)
        return f"PeerBurrow/{self.inbox.name}/{name}"


class PhoneVault(KeyringVault):
    """The same as with a Linux keyring, but the key is in the Keychain and cannot leave this phone."""

    def _key(self, create):
        key = _ios.secret(create)
        if len(key) != 32:
            raise VaultProblem("the Keychain did not give the key")
        return ChaCha20Poly1305(key)


def make_session(home, received, **options):
    home, received = pathlib.Path(home), pathlib.Path(received)

    def make_files(folder, device, on_event):
        if not folder:
            return PhoneFiles(None, received, device, on_event), ""
        path = _ios.open_folder(folder)
        if path:
            opened.append(path)
        root = pathlib.Path(path)
        if not path or not root.is_dir():
            raise Problem("This folder is no longer available. Choose it again.")
        reason = why_not_share(root, home)
        if reason:
            raise Problem(f"This folder cannot be shared: {reason}. Choose a folder inside it.")
        return PhoneFiles(root, received, device, on_event), root.name
    return Session(home, make_files, vault=PhoneVault, **options)


def _give_back():
    """Ends our access to picked folders as soon as there is no link."""
    with session.lock:  # begin() holds it while it opens a folder
        if session.phase in REST:
            while opened:
                _ios.close_folder(opened.pop())


def _here(text):
    """iPhones do not find names that end in .localhost, so the plain address is used."""
    return re.sub(r"(https?://)[a-z0-9-]+\.localhost:", r"\g<1>127.0.0.1:", text)


def _state():
    state = session.state()
    for offer in state["offers"]:
        offer["url"] = _here(offer["url"])
    state["log"] = [{**entry, "text": _here(entry["text"])} for entry in state["log"]]
    return state


# ------------------------------------- called by PythonBridge.swift, with one text

def start(text):
    global session
    where = json.loads(text)
    # iOS keeps its list of certificate authorities to itself; the helper servers need one.
    os.environ["SSL_CERT_FILE"] = where["certificates"]
    try:
        session = make_session(where["keys"], where["received"])
    except KeyProblem as problem:
        return f"-{problem}".encode()
    return b"+"


def call(text):
    """'+' and the answer as JSON, or '-' and the problem in plain words."""
    asked = json.loads(text)
    name, arguments = asked["method"], asked["arguments"]
    if name in ("begin", "connect") and arguments[1:2] == [""]:
        arguments[1] = None
    try:
        if name in ("state", "state_json"):
            answer = json.dumps(_state())
        else:
            answer = getattr(session, name)(*arguments)
            if name == "open_web":
                answer = _here(answer)
            if not name.endswith("_json"):
                answer = json.dumps(answer)
    except Problem as problem:
        return f"-{problem}".encode()
    except OSError as problem:
        return f"-This did not work: {problem.strerror or problem}.".encode()
    finally:
        _give_back()
    return f"+{answer}".encode()


def preview(text):
    """None: on its way, ask again."""
    asked = json.loads(text)
    return session.preview(asked["name"], asked["big"])


def busy(_):
    """Empty if nothing is lost when iOS pauses the app now."""
    return b"" if session.phase in REST else b"busy"


def pause(_):
    """iOS stops the app in a moment. The other device is told, instead of waiting for us in vain.
    A first pairing stays: the person is probably sending the code with another app."""
    if session.phase in LIVE or session.paired:
        session.disconnect("iOS paused the app. Keep it open while connected")
    with session._watching:
        session.closing = True
        session.meet.watch({})
    _give_back()


def resume(_):
    session.closing = False
    session._watch()


def loaded(_):
    """All modules are there."""
