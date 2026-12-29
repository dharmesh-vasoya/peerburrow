"""The engine on a phone. Only the way to folders differs: Android gives no paths."""
import base64
import json
import os
import pathlib

from java import jclass

from files import MAX_FILES, RECEIVED, Files, Share, TransferError, safe_name
from session import Problem, Session
from vault import VaultProblem

Storage = jclass("com.udppunch.app.Storage")
Keys = jclass("com.udppunch.app.Vault")


class PhoneShare(Share):
    """A folder the person picked in Android's own chooser, read only."""

    def __init__(self, tree):
        super().__init__(None)
        self.tree, self.ids, self.opened_as = tree, {}, None

    def look(self):
        if not self.tree:
            return []
        found, ids = [], {}
        for name, size, changed, document in json.loads(str(Storage.list(self.tree, MAX_FILES))):
            if safe_name(name) and not name.startswith(RECEIVED):
                found.append((name, size, changed * 1_000_000))
                ids[name] = document
        self.ids = ids
        return found

    def open(self, name):
        try:
            file = os.fdopen(Storage.open(self.tree, self.ids[name]), "rb")
        except Exception as error:  # a Java exception: gone, or no longer allowed
            raise OSError("cannot be opened") from error
        info = os.fstat(file.fileno())
        self.opened_as = info.st_size, info.st_mtime_ns
        return file

    def open_whole(self, name, size, changed):
        try:
            file = os.fdopen(Storage.open(self.tree, self.ids[name]), "rb")
        except Exception as error:
            raise OSError("cannot be opened") from error
        if os.fstat(file.fileno()).st_size == size and file.seekable():
            return file
        file.close()
        return None

    def preview(self, name, size, changed, big):
        """Android makes it. It also knows HEIC photos and videos."""
        return bytes(Storage.preview(self.tree, self.ids[name], big))

    def same(self, file, size, changed):
        info = os.fstat(file.fileno())
        return info.st_size == size and (info.st_size, info.st_mtime_ns) == self.opened_as


class PhoneFiles(Files):
    """Finished downloads go to Downloads/PeerBurrow, where every app can find them."""

    def __init__(self, tree, inbox, device, on_event):
        super().__init__(None, inbox, on_event)
        self.share, self.device = PhoneShare(tree), device

    def have(self, name):
        return bool(Storage.have(self.device, name))

    def finish(self, data_file, name):
        try:
            place = str(Storage.publish(str(data_file), self.device, name))
        except Exception as error:
            raise TransferError("Android did not let us save it") from error
        data_file.unlink()
        return place


class PhoneVault:
    """Android's key store: the key cannot leave this phone."""

    def _ask(self, method, text, context):
        try:
            return str(method(text, context.decode()))
        except Exception as error:  # a Java exception
            raise VaultProblem("Android did not open its key store") from error

    def protect(self, data, context):
        return self._ask(Keys.protect, base64.b64encode(data).decode(), context)

    def unprotect(self, text, context):
        return base64.b64decode(self._ask(Keys.unprotect, text, context))


class Phone:
    def __init__(self, home):
        home = pathlib.Path(home)

        def make_files(folder, device, on_event):
            label = str(Storage.label(folder)) if folder else ""
            if folder and not label:
                raise Problem("This folder is no longer available. Choose it again.")
            return PhoneFiles(folder, home / (RECEIVED + device), device, on_event), label
        self.session = Session(home / "keys", make_files, vault=PhoneVault)

    def read(self, name):
        return getattr(self.session, name)()

    def preview(self, name, big):
        return self.session.preview(name, big)

    def play(self, name):
        """The address for the player, or a problem after a line break."""
        try:
            return self.session.play(name)
        except Problem as problem:
            return f"\n{problem}"

    def do(self, name, *arguments):
        """Returns the problem in plain words, or nothing."""
        try:
            getattr(self.session, name)(*(None if a == "" and i == 1 and name in ("begin", "connect") else a
                                          for i, a in enumerate(arguments)))
        except Problem as problem:
            return str(problem)
        except OSError as problem:
            return f"This did not work: {problem.strerror}."
        return ""
