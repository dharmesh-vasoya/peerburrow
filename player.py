"""Plays a video inside our window with the VLC of this computer, if there is one.

VLC gets the bytes from us (media.Reader), never an address. It may read them
only as the kind of video the name says: a "video" that is really a playlist
could otherwise make VLC open other files or servers.
"""
import ctypes
import ctypes.util
import os
import sys
import threading

DEMUX = {"mp4": "mp4", "m4v": "mp4", "mov": "mp4", "3gp": "mp4", "webm": "mkv", "mkv": "mkv", "avi": "avi"}
OPTIONS = ["--quiet", "--ignore-config", "--no-video-title-show", "--no-lua", "--no-metadata-network-access",
           "--no-sub-autodetect-file", "--no-snapshot-preview", "--no-stats"]
PLAYING, PAUSED, ENDED, ERROR = 3, 4, 6, 7

_pointer = ctypes.c_void_p
OPEN = ctypes.CFUNCTYPE(ctypes.c_int, _pointer, ctypes.POINTER(_pointer), ctypes.POINTER(ctypes.c_uint64))
READ = ctypes.CFUNCTYPE(ctypes.c_ssize_t, _pointer, _pointer, ctypes.c_size_t)
SEEK = ctypes.CFUNCTYPE(ctypes.c_int, _pointer, ctypes.c_uint64)
CLOSE = ctypes.CFUNCTYPE(None, _pointer)

FUNCTIONS = {  # name: (result, arguments)
    "get_version": (ctypes.c_char_p, []),
    "new": (_pointer, [ctypes.c_int, ctypes.POINTER(ctypes.c_char_p)]),
    "media_new_callbacks": (_pointer, [_pointer, OPEN, READ, SEEK, CLOSE, _pointer]),
    "media_add_option": (None, [_pointer, ctypes.c_char_p]),
    "media_release": (None, [_pointer]),
    "media_player_new_from_media": (_pointer, [_pointer]),
    "media_player_release": (None, [_pointer]),
    "media_player_set_hwnd": (None, [_pointer, _pointer]),
    "media_player_set_xwindow": (None, [_pointer, ctypes.c_uint32]),
    "media_player_play": (ctypes.c_int, [_pointer]),
    "media_player_set_pause": (None, [_pointer, ctypes.c_int]),
    "media_player_stop": (None, [_pointer]),
    "media_player_get_state": (ctypes.c_int, [_pointer]),
    "media_player_get_time": (ctypes.c_int64, [_pointer]),
    "media_player_set_time": (None, [_pointer, ctypes.c_int64]),
    "media_player_get_length": (ctypes.c_int64, [_pointer]),
    "audio_set_volume": (ctypes.c_int, [_pointer, ctypes.c_int]),
    "video_set_mouse_input": (None, [_pointer, ctypes.c_uint]),
    "video_set_key_input": (None, [_pointer, ctypes.c_uint]),
}


def _load():
    try:
        if sys.platform == "win32":
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\VideoLAN\VLC") as key:
                folder = winreg.QueryValueEx(key, "InstallDir")[0]
            with os.add_dll_directory(folder):
                library = ctypes.CDLL(os.path.join(folder, "libvlc.dll"))
        elif sys.platform == "linux":
            library = ctypes.CDLL(ctypes.util.find_library("vlc") or "libvlc.so.5")
        else:
            return None
        for name, (result, arguments) in FUNCTIONS.items():
            function = getattr(library, "libvlc_" + name)
            function.restype, function.argtypes = result, arguments
        # Version 4 will have other functions under the same names.
        return library if library.libvlc_get_version().startswith(b"3.") else None
    except (OSError, AttributeError):
        return None  # not installed, or for another kind of Python (32 and 64 bit)


class Vlc:
    """The VLC of this computer. available() is quick; the first video starts it."""

    def __init__(self):
        self.library, self.instance, self.looked = None, None, False
        self.lock = threading.Lock()

    def available(self):
        if not self.looked:
            self.library, self.looked = _load(), True
        return self.library is not None

    def start(self):
        with self.lock:
            if not self.instance and self.available():
                # Without Xlib VLC does not get in the way of the window's own use of it.
                options = [*OPTIONS, *(["--no-xlib"] if sys.platform == "linux" else [])]
                values = (ctypes.c_char_p * len(options))(*[option.encode() for option in options])
                self.instance = self.library.libvlc_new(len(options), values)
            return self.instance


VLC = Vlc()


class Player:
    """One video in one window. Its slow calls run in a thread of their own, one after the
    other: VLC may wait for the window, so the window must never wait for VLC."""

    def __init__(self, window, reader, name, volume=100):
        self.reader, self.volume = reader, volume
        self.player, self.closed, self.failed = None, False, False
        self.lock = threading.Lock()       # self.player exists while it is held
        self.finished = threading.Event()  # VLC has let go of the window
        self.work, self.bell = [lambda: self._start(window, name)], threading.Semaphore(1)
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            self.bell.acquire()
            if self.closed:
                break
            self.work.pop(0)()
        with self.lock:
            player, self.player = self.player, None
        if player:
            VLC.library.libvlc_media_player_stop(player)
            VLC.library.libvlc_media_player_release(player)
        self.finished.set()

    def _later(self, work):
        self.work.append(work)
        self.bell.release()

    def _start(self, window, name):
        instance, vlc, reader = VLC.start(), VLC.library, self.reader
        demux = DEMUX.get(name.rpartition(".")[2].lower())
        if not instance or not demux:
            self.failed = True
            return

        def opened(_, data, size):
            data[0], size[0] = None, reader.size
            return 0 if reader.seek(0) else -1

        def read(_, target, length):
            try:
                found = reader.read(min(length, 1 << 20))
                ctypes.memmove(target, found, len(found))
                return len(found)
            except OSError:
                return -1
        self.calls = (OPEN(opened), READ(read), SEEK(lambda _, place: 0 if reader.seek(place) else -1),
                      CLOSE(lambda _: None))  # kept: VLC calls them as long as it plays
        media = vlc.libvlc_media_new_callbacks(instance, *self.calls, None)
        vlc.libvlc_media_add_option(media, f":demux={demux}".encode())
        player = vlc.libvlc_media_player_new_from_media(media)
        vlc.libvlc_media_release(media)
        if sys.platform == "win32":
            vlc.libvlc_media_player_set_hwnd(player, window)
        else:
            vlc.libvlc_media_player_set_xwindow(player, window)
        vlc.libvlc_video_set_mouse_input(player, 0)  # clicks and keys go to our window
        vlc.libvlc_video_set_key_input(player, 0)
        vlc.libvlc_audio_set_volume(player, self.volume)
        with self.lock:
            self.player = player
        vlc.libvlc_media_player_play(player)

    def _ask(self, name, *arguments, otherwise=0):
        with self.lock:
            return getattr(VLC.library, "libvlc_" + name)(self.player, *arguments) if self.player else otherwise

    @property
    def state(self):
        return ERROR if self.failed else self._ask("media_player_get_state")

    @property
    def time(self):
        """Milliseconds from the start."""
        return max(0, self._ask("media_player_get_time"))

    @property
    def length(self):
        return max(0, self._ask("media_player_get_length"))

    def pause(self, paused):
        self._later(lambda: self._ask("media_player_set_pause", int(paused)))

    def again(self):
        """From the start, after the end."""
        def work():
            VLC.library.libvlc_media_player_stop(self.player)
            VLC.library.libvlc_media_player_play(self.player)
        self._later(work)

    def jump(self, place):
        place = max(0, min(int(place), self.length - 500))
        self._later(lambda: self._ask("media_player_set_time", place))

    def set_volume(self, volume):
        self.volume = int(volume)
        self._later(lambda: self._ask("audio_set_volume", self.volume))

    def close(self):
        """Returns at once. The window may go when finished is set."""
        if not self.closed:
            self.closed = True
            self.reader.close()  # a read that waits for the network ends now
            self.bell.release()
