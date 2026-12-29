"""The small icon near the clock, while the window is closed."""
import os
import queue
import sys


class Tray:
    """Its menu runs in a thread of its own, so it only leaves wishes here:
    "open" or "quit". The window collects them."""

    def __init__(self, picture):
        self.wishes, self.icon = queue.SimpleQueue(), None
        if sys.platform != "win32":
            os.environ.setdefault("PYSTRAY_BACKEND", "xorg")  # its place can be checked, see works
        try:
            import pystray
            from PIL import Image
            wish = self.wishes.put
            self.icon = pystray.Icon("peerburrow", Image.open(picture), "PeerBurrow", pystray.Menu(
                pystray.MenuItem("Open PeerBurrow", lambda: wish("open"), default=True),
                pystray.MenuItem("Quit", lambda: wish("quit"))))
            self.icon.run_detached()
        except Exception:  # not installed, or a desktop it does not know: the window does without
            self.icon = None

    def works(self):
        """Is there a place for icons? Some Linux desktops have none, and a window
        hidden there could not be found again."""
        if not self.icon:
            return False
        if sys.platform == "win32":
            return True
        try:
            from Xlib import X, display
            screen = display.Display()
            try:
                owner = screen.get_selection_owner(screen.intern_atom(
                    f"_NET_SYSTEM_TRAY_S{screen.get_default_screen()}"))
                return owner != X.NONE
            finally:
                screen.close()
        except Exception:
            return False

    def wish(self):
        try:
            return self.wishes.get_nowait()
        except queue.Empty:
            return None

    def tell(self, text):
        try:
            self.icon.notify(text, "PeerBurrow")
        except Exception:
            pass  # not every desktop can

    def close(self):
        if self.icon:
            self.icon.stop()
