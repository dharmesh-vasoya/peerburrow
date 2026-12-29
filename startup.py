"""Starting with the computer, if the user wants that, and only one window at a time."""
import hashlib
import os
import pathlib
import socket
import sys

if sys.platform == "win32":
    import ctypes
    import winreg
else:
    import fcntl

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
ALLOWED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"  # the switches of Task Manager
NAME = "PeerBurrow"
FLAG = "--startup"


def program():
    """How this very copy is started, without its options."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    here = pathlib.Path(__file__).resolve().parent
    if sys.platform == "win32":
        quiet = pathlib.Path(sys.executable).with_name("pythonw.exe")  # no black window
        return [str(quiet if quiet.exists() else sys.executable), str(here / "app.py")]
    if here == pathlib.Path("/usr/share/peerburrow"):
        return ["/usr/bin/peerburrow"]  # installed from the package
    return [sys.executable, str(here / "app.py")]


class WindowsStart:
    """An entry of this user only, so no administrator is needed."""

    def is_on(self):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
                winreg.QueryValueEx(key, NAME)
        except OSError:
            return False
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, ALLOWED) as key:
                return not winreg.QueryValueEx(key, NAME)[0][0] & 1  # odd: switched off there
        except (OSError, IndexError, TypeError):
            return True

    def set(self, on):
        if on:
            command = " ".join(f'"{part}"' for part in program()) + " " + FLAG
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
                winreg.SetValueEx(key, NAME, 0, winreg.REG_SZ, command)
        for path in (ALLOWED,) if on else (ALLOWED, RUN):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, NAME)
            except FileNotFoundError:
                pass


class LinuxStart:
    """A file that all usual desktops read when this user logs in."""

    def __init__(self):
        base = os.environ.get("XDG_CONFIG_HOME") or pathlib.Path.home() / ".config"
        self.file = pathlib.Path(base) / "autostart" / "peerburrow.desktop"

    def is_on(self):
        try:
            lines = {line.strip().replace(" ", "").lower() for line in self.file.read_text("utf-8").splitlines()}
        except (OSError, UnicodeDecodeError):
            return False
        return not lines & {"hidden=true", "x-gnome-autostart-enabled=false"}

    def set(self, on):
        if not on:
            self.file.unlink(missing_ok=True)
            return
        parts = [part.replace("%", "%%") for part in program()]
        for sign in '\\"`$':
            parts = [part.replace(sign, "\\" + sign) for part in parts]
        command = " ".join(f'"{part}"' for part in parts).replace("\\", "\\\\")  # the file has its own escapes
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text("[Desktop Entry]\nType=Application\nName=PeerBurrow\nIcon=peerburrow\n"
                             f"Exec={command} {FLAG}\nTryExec={program()[0]}\n", "utf-8")


def system_start():
    return WindowsStart() if sys.platform == "win32" else LinuxStart()


class OnlyOne:
    """The first window for these keys is the only one. A second start asks the
    first to show itself: two at once would answer the same calls."""

    def __init__(self, home):
        self.first, self.home = True, home
        if sys.platform == "win32":
            place = hashlib.sha256(str(home.resolve()).lower().encode()).hexdigest()[:32]
            self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            self.kernel.CreateEventW.restype = ctypes.c_void_p
            self.kernel.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p]
            self.kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            self.kernel.SetEvent.argtypes = self.kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            self.event = self.kernel.CreateEventW(None, 0, 0, f"Local\\PeerBurrow-{place}")
            self.first = ctypes.get_last_error() != 183  # it exists already
            return
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.bell = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.bell.setblocking(False)
        self.lock = open(home / "window.lock", "w")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.first = False
            return
        try:
            (home / "window.bell").unlink(missing_ok=True)
            self.bell.bind(str(home / "window.bell"))
        except OSError:
            pass  # such as a path that is too long: then a second start only ends

    def ask(self):
        """The window that is open already should come to the front."""
        if sys.platform == "win32":
            ctypes.windll.user32.AllowSetForegroundWindow(-1)
            self.kernel.SetEvent(self.event)
            return
        try:
            self.bell.sendto(b"show", str(self.home / "window.bell"))
        except OSError:
            pass

    def asked(self):
        if sys.platform == "win32":
            return self.kernel.WaitForSingleObject(self.event, 0) == 0
        try:
            return bool(self.bell.recv(16))
        except OSError:
            return False

    def close(self):
        if sys.platform == "win32":
            self.kernel.CloseHandle(self.event)
        else:
            self.bell.close()
            self.lock.close()
