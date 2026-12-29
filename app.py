"""The window for Windows and Linux:  python app.py"""
import argparse
import bisect
import datetime
import gc
import pathlib
import re
import sys
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, font, messagebox, ttk

from files import clean
from keys import KeyProblem, change_settings, load_settings
from player import ENDED, ERROR, PAUSED, PLAYING, VLC, Player
from previews import pillow, read_preview
from session import LIVE, REST, Problem, Session
from startup import FLAG, OnlyOne, system_start
from tray import Tray
from version import VERSION

INK, SOFT, LINE, PAPER, SIDE = "#16232e", "#5d6d7a", "#d9e0e5", "#ffffff", "#f1f4f6"
ACCENT, ACCENT_DARK, PALE = "#0b6e69", "#085551", "#e0efee"
GOOD, WAIT, BAD = "#1d8a4e", "#b26a00", "#b3261e"

VERSION_FILE = pathlib.Path(__file__).with_name("version.py")

STATUS = {
    "idle": ("Not connected", SOFT), "ended": ("Not connected", SOFT),
    "preparing": ("Looking up our address", WAIT), "code": ("Waiting for the other device's code", WAIT),
    "confirm": ("Check the safety number", WAIT), "calling": ("Calling", WAIT),
    "connecting": ("Opening the connection", WAIT), "connected": ("Connected, encrypted", GOOD),
    "reconnecting": ("Link lost, trying again", WAIT),
}


def size_text(size):
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            return f"{size:,} {unit}" if unit == "bytes" else f"{size:,.1f} {unit}"
        size /= 1000


class App:
    def __init__(self, root, session, tray=None):
        self.root, self.session, self.tray, self.closing = root, session, tray, False
        self.page, self.drawn, self.version, self.log_seen = ("pair", ""), None, -1, None
        self.folder = tk.StringVar(root, load_settings(session.home).get("folder", ""))
        self.parts, self.gallery = {}, None
        self.volume, self.films = 100, []  # films: videos that VLC still holds a window for
        self._styles()
        root.title(f"PeerBurrow {VERSION}")
        icon = pathlib.Path(__file__).with_name("icon.png")
        if icon.exists():
            self.icon = tk.PhotoImage(master=root, file=icon)
            root.iconphoto(True, self.icon)
        self.next_look = 0
        root.configure(bg=PAPER)
        root.minsize(self.px(720), self.px(520))
        root.geometry(f"{self.px(940)}x{self.px(680)}")
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        self._sidebar()
        self._main()
        root.protocol("WM_DELETE_WINDOW", self.leave if tray else self.close)
        devices = session.devices()
        self.go("device", devices[0]) if devices else self.go("pair")
        self.sweeps = 0
        gc.disable()  # see sweep
        self.sweep()
        self.tick()

    def sweep(self):
        """Python clears away what is no longer used in whatever thread happens to
        run. A picture cleared by a network thread waits for the window, and the
        window may be waiting for that thread. So only the window clears away."""
        self.sweeps += 1
        gc.collect(1 if self.sweeps % 20 else 2)
        self.with_system.set(self.start.is_on())  # Task Manager can change it too
        self.sweeper = self.root.after(3000, self.sweep)

    def px(self, size):
        return round(size * self.scale)

    def _styles(self):
        self.scale = max(1.0, self.root.winfo_fpixels("1i") / 96)
        families = set(font.families(self.root))
        family = next((f for f in ("Segoe UI", "Noto Sans", "Cantarell", "DejaVu Sans") if f in families),
                      font.nametofont("TkDefaultFont").actual("family"))
        mono = next((f for f in ("Cascadia Mono", "Consolas", "Fira Code", "DejaVu Sans Mono") if f in families),
                    font.nametofont("TkFixedFont").actual("family"))
        self.text, self.small, self.bold = (family, 10), (family, 9), (family, 10, "bold")
        self.title, self.mono, self.number = (family, 16, "bold"), (mono, 10), (mono, 17, "bold")
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", background=PAPER, foreground=INK, font=self.text, bordercolor=LINE,
                        lightcolor=PAPER, darkcolor=PAPER, focuscolor=ACCENT)
        pad = (self.px(14), self.px(7))
        style.configure("TButton", padding=pad, background=PAPER, relief="solid", borderwidth=1)
        style.map("TButton", background=[("active", PALE)], foreground=[("disabled", "#9aa7b0")])
        style.configure("Main.TButton", background=ACCENT, foreground="white", font=self.bold, bordercolor=ACCENT)
        style.map("Main.TButton", background=[("disabled", "#a9c4c2"), ("active", ACCENT_DARK)],
                  foreground=[("disabled", "white")])
        style.configure("Side.TButton", background=SIDE, anchor="w", borderwidth=0, relief="flat")
        style.configure("Picked.TButton", background=PALE, anchor="w", borderwidth=0, relief="flat", font=self.bold)
        style.configure("Side.TFrame", background=SIDE)
        style.configure("TEntry", padding=self.px(6), fieldbackground=PAPER)
        style.configure("TCheckbutton", background=PAPER, indicatorsize=self.px(14), indicatormargin=(0, 0, self.px(6), 0),
                        indicatorforeground="white", upperbordercolor=SOFT, lowerbordercolor=SOFT)
        style.map("TCheckbutton", background=[("active", PAPER)], indicatorcolor=[("selected", ACCENT)])
        style.configure("Side.TCheckbutton", background=SIDE, font=self.small, indicatorsize=self.px(13))
        style.map("Side.TCheckbutton", background=[("active", SIDE)])
        style.configure("TCombobox", padding=self.px(5), arrowsize=self.px(14), background=PAPER)
        style.map("TCombobox", fieldbackground=[("readonly", PAPER)], foreground=[("readonly", INK)],
                  selectbackground=[("readonly", PAPER)], selectforeground=[("readonly", INK)])
        style.configure("TScrollbar", troughcolor=SIDE, background="#b4c2ca", bordercolor=SIDE, lightcolor="#b4c2ca",
                        darkcolor="#b4c2ca", arrowcolor=SOFT)
        style.map("TScrollbar", background=[("disabled", SIDE), ("active", SOFT)])
        style.configure("TScale", troughcolor=LINE, background=ACCENT, bordercolor=LINE, lightcolor=ACCENT,
                        darkcolor=ACCENT)
        style.map("TScale", background=[("active", ACCENT_DARK)])
        style.configure("Treeview", rowheight=self.px(28), fieldbackground=PAPER, background=PAPER, borderwidth=0)
        style.map("Treeview", background=[("selected", PALE)], foreground=[("selected", INK)])
        style.configure("Treeview.Heading", font=self.small, foreground=SOFT, background=PAPER, relief="flat",
                        padding=self.px(5))
        style.configure("TNotebook", borderwidth=0, tabmargins=0)
        style.configure("TNotebook.Tab", padding=pad, background=PAPER, foreground=SOFT, borderwidth=0)
        style.map("TNotebook.Tab", foreground=[("selected", ACCENT)], background=[("selected", PALE)],
                  padding=[("selected", pad)], expand=[("selected", (0, 0, 0, 0))])

    # ----------------------------------------------------------- fixed parts

    def _sidebar(self):
        side = ttk.Frame(self.root, style="Side.TFrame", padding=self.px(14))
        side.grid(row=0, column=0, sticky="ns")
        tk.Label(side, text="PeerBurrow", font=self.title, bg=SIDE, fg=INK).pack(anchor="w", pady=(0, self.px(16)))
        tk.Label(side, text="Devices", font=self.small, bg=SIDE, fg=SOFT).pack(anchor="w")
        self.device_list = ttk.Frame(side, style="Side.TFrame", width=self.px(190))
        self.device_list.pack(fill="x", pady=(self.px(4), self.px(10)))
        self.pair_button = ttk.Button(side, text="Pair a new device", command=lambda: self.go("pair"))
        self.pair_button.pack(fill="x")
        self.wake_button = ttk.Button(side, text="Remote wake", command=lambda: self.go("wake"))
        self.wake_button.pack(side="bottom", fill="x")
        self.web_button = ttk.Button(side, text="Our web servers", command=lambda: self.go("web"))
        self.web_button.pack(side="bottom", fill="x", pady=(self.px(6), 0), before=self.wake_button)
        if self.tray:
            self.quit_button = ttk.Button(side, text="Quit", command=self.close)
            self.quit_button.pack(side="bottom", fill="x", pady=(self.px(6), 0), before=self.web_button)
        self.start = system_start()
        self.with_system = tk.BooleanVar(self.root, self.start.is_on())
        self.start_box = ttk.Checkbutton(side, style="Side.TCheckbutton", variable=self.with_system,
                                         text="Start with Windows" if sys.platform == "win32" else "Start when I log in",
                                         command=self.start_with_system)
        self.start_box.pack(side="bottom", anchor="w", pady=(0, self.px(6)))
        self.wake_line = tk.Label(side, font=self.small, bg=SIDE, fg=SOFT, justify="left",
                                  wraplength=self.px(190))
        self.wake_line.pack(side="bottom", anchor="w", pady=(0, self.px(6)))
        self.version_line = tk.Label(side, text=f"Version {VERSION}", font=self.small, bg=SIDE, fg=SOFT, justify="left",
                                     wraplength=self.px(190))
        self.version_line.pack(side="bottom", anchor="w", pady=(0, self.px(6)))

    def start_with_system(self):
        try:
            self.start.set(self.with_system.get())
        except OSError as error:
            messagebox.showerror("PeerBurrow", f"This could not be changed ({error.strerror}).", parent=self.root)
        self.with_system.set(self.start.is_on())

    def leave(self):
        """The cross of the window. The app goes on, so that devices stay connected
        and can wake this computer. "Quit" ends it."""
        if self.gallery and self.gallery.viewer:
            self.gallery.viewer.close()
        if not self.tray.works():
            self.root.iconify()
            return
        self.root.withdraw()
        if not load_settings(self.session.home).get("told_tray"):
            with change_settings(self.session.home) as settings:
                settings["told_tray"] = True
            self.tray.tell("PeerBurrow is still running here. Click the icon to open it, or choose Quit in its menu.")

    def serve(self, only):
        """Looks for a second start and for clicks on the icon near the clock."""
        wish = "open" if only.asked() else self.tray.wish()
        if wish:
            self.come_forward()
        if wish == "quit":
            self.close()
        if not self.closing:
            self.server = self.root.after(200, lambda: self.serve(only))

    def come_forward(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _main(self):
        main = ttk.Frame(self.root, padding=(self.px(24), self.px(18)))
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(2, weight=1)
        head = ttk.Frame(main)
        head.grid(row=0, column=0, sticky="ew")
        head.columnconfigure(1, weight=1)
        self.dot = tk.Canvas(head, width=self.px(14), height=self.px(14), bg=PAPER, highlightthickness=0)
        self.dot.grid(row=0, column=0, padx=(0, self.px(8)))
        self.status = tk.Label(head, font=self.bold, bg=PAPER, fg=INK, anchor="w")
        self.status.grid(row=0, column=1, sticky="ew")
        self.where = tk.Label(head, font=self.small, bg=PAPER, fg=SOFT, anchor="w", justify="left")
        self.where.grid(row=1, column=1, sticky="ew")
        self.stop_button = ttk.Button(head, text="Disconnect", command=session_call(self, "disconnect"))
        self.error = tk.Label(main, font=self.text, bg="#fbeae8", fg=BAD, anchor="w", justify="left",
                              padx=self.px(10), pady=self.px(8))
        main.bind("<Configure>", lambda e: self.error.configure(wraplength=max(200, e.width - self.px(80))))
        self.body = ttk.Frame(main)
        self.body.grid(row=2, column=0, sticky="nsew", pady=self.px(14))
        tk.Label(main, text="Activity", font=self.small, bg=PAPER, fg=SOFT).grid(row=3, column=0, sticky="w")
        holder = ttk.Frame(main)
        holder.grid(row=4, column=0, sticky="ew")
        self.log = tk.Text(holder, height=8, font=self.small, bg=SIDE, fg=INK, relief="flat", wrap="word",
                           padx=self.px(10), pady=self.px(8), state="disabled", takefocus=0)
        bar = ttk.Scrollbar(holder, command=self.log.yview)
        self.log.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.log.pack(side="left", fill="x", expand=True)
        self.log.tag_configure("time", foreground=SOFT)

    # ----------------------------------------------------------------- pages

    def go(self, page, device=""):
        self.page, self.drawn = (page, device), None
        self.complain("")
        self.draw()

    def complain(self, text):
        if text:
            self.error.configure(text=text)
            self.error.grid(row=1, column=0, sticky="ew", pady=(self.px(12), 0))
        else:
            self.error.grid_remove()

    def draw(self):
        """Builds the page again only when it becomes a different one."""
        phase = self.session.phase
        page = self.page if phase in REST else ("live" if phase in LIVE else phase, self.session.device)
        self._devices(page)
        if page == self.drawn:
            return
        self.drawn, self.version, self.parts = page, -1, {}
        if self.gallery and self.gallery.viewer:
            self.gallery.viewer.close()
        self.gallery = None
        for child in self.body.winfo_children():
            child.destroy()
        getattr(self, "_" + {"preparing": "busy", "calling": "busy", "connecting": "busy"}.get(page[0], page[0]))()

    def _devices(self, page):
        devices, busy = self.session.devices(), self.session.phase not in REST
        wake = self.session.wake_settings()
        now = (devices, page, busy, str(wake))
        if self.parts.get("devices") == now:
            return
        for child in self.device_list.winfo_children():
            child.destroy()
        for name in devices:
            ttk.Button(self.device_list, text=name, command=lambda n=name: self.go("device", n),
                       style="Picked.TButton" if page[1] == name else "Side.TButton",
                       state="disabled" if busy and self.session.device != name else "normal").pack(fill="x")
        if not devices:
            tk.Label(self.device_list, text="None yet", font=self.text, bg=SIDE, fg=SOFT).pack(anchor="w")
        for button in (self.pair_button, self.wake_button, self.web_button):
            button.configure(state="disabled" if busy else "normal")
        on = wake["password_set"] and wake["devices"]
        self.wake_line.configure(text="Can wake this computer: " + ", ".join(wake["devices"]) if on
                                 else "Remote wake is off")
        self.parts["devices"] = now

    def _heading(self, title, text):
        tk.Label(self.body, text=title, font=self.title, bg=PAPER, fg=INK).pack(anchor="w")
        label = tk.Label(self.body, text=text, font=self.text, bg=PAPER, fg=SOFT, justify="left", anchor="w")
        label.pack(fill="x", pady=(self.px(4), self.px(14)))
        label.bind("<Configure>", lambda e: label.configure(wraplength=e.width))

    def _label(self, text):
        tk.Label(self.body, text=text, font=self.bold, bg=PAPER, fg=INK).pack(anchor="w")

    def _field(self, key, label, **options):
        self._label(label)
        entry = ttk.Entry(self.body, font=self.text, **options)
        entry.pack(fill="x", pady=(self.px(4), self.px(12)))
        self.parts[key] = entry
        return entry

    def _folder_row(self):
        self._label("Folder to share, read only")
        row = ttk.Frame(self.body)
        row.pack(fill="x", pady=(self.px(4), self.px(12)))
        ttk.Button(row, text="Share nothing", command=lambda: self.set_folder("")).pack(side="right")
        ttk.Button(row, text="Choose folder", command=self.choose_folder).pack(side="right", padx=self.px(8))
        shown = tk.Label(row, font=self.text, bg=PAPER, fg=INK, anchor="w")
        shown.pack(side="left", fill="x", expand=True)
        self.parts["folder"] = shown
        self.set_folder(self.folder.get())

    def choose_folder(self):
        chosen = filedialog.askdirectory(parent=self.root, mustexist=True, title="Folder to share")
        if chosen:
            self.set_folder(chosen)

    def set_folder(self, folder):
        if folder != self.folder.get():
            self.folder.set(folder)
            with change_settings(self.session.home) as settings:
                settings["folder"] = folder
        if "folder" in self.parts:
            self.parts["folder"].configure(text=folder or "Nothing is shared")

    def _button(self, key, text, command, main=False):
        button = ttk.Button(self.body, text=text, command=command, style="Main.TButton" if main else "TButton")
        button.pack(anchor="w", pady=(0, self.px(8)))
        self.parts[key] = button

    def attempt(self, work, *arguments):
        """Runs what a button does and shows a problem in plain words."""
        try:
            work(*arguments)
        except (Problem, KeyProblem) as problem:
            self.complain(str(problem))
            return False
        except OSError as problem:
            self.complain(f"This did not work: {problem.strerror}.")
            return False
        self.complain("")
        self.tick(again=False)
        return True

    def _pair(self):
        self._heading("Pair a new device", "Needed once per device. Open this app on both devices. Each one shows a "
                      "code to paste into the other, and a number to compare.")
        name = self._field("name", "Name for the other device, such as linux-pc or phone")
        self._folder_row()
        start = lambda *_: self.attempt(self.session.begin, name.get(), self.folder.get() or None)
        self._button("start", "Start pairing", start, True)
        name.bind("<Return>", start)
        name.focus_set()

    def _device(self):
        name = self.page[1]
        self._heading(name, "Press Connect on both devices. No code is needed any more.")
        self._folder_row()
        self._button("connect", f"Connect to {name}",
                     lambda: self.attempt(self.session.connect, name, self.folder.get() or None), True)
        allowed = tk.BooleanVar(self.body, name in self.session.wake_settings()["devices"])

        def allow():
            if not self.attempt(self.session.allow_wake, name, allowed.get()):
                allowed.set(False)
        box = ttk.Checkbutton(self.body, text=f"{name} may wake this computer when nobody is here",
                              variable=allowed, command=allow)
        box.pack(anchor="w", pady=self.px(10))
        self.parts["allow"] = box

        def forget():
            if messagebox.askyesno("Forget device", f"Forget {name}? It loses access, and you have to pair again.",
                                   parent=self.root) and self.attempt(self.session.forget, name):
                self.go("pair")
        if name in self.session.wake_settings()["remembered"]:
            self._forget_password(name)
        self._button("forget", "Forget this device", forget)

    def _forget_password(self, name):
        def forget():
            self.session.forget_wake_password(name)
            self.parts["forget_password"].configure(state="disabled", text="Saved wake password deleted")
        self._button("forget_password", "Delete the saved wake password", forget)

    def _wake(self):
        wake = self.session.wake_settings()
        self._heading("Remote wake", "Lets chosen devices connect to this computer while nobody is here. They must "
                      "be paired, allowed on their own page, and know this password. The app has to be running.")
        password = self._field("wake_password", "New wake password, at least 8 characters", show="\u2022")
        self._folder_row()

        def save(value):
            if self.attempt(self.session.set_wake_password, value, self.folder.get() or None):
                self.go("wake")
        self._button("wake_save", "Change password and folder" if wake["password_set"] else "Set password",
                     lambda: save(password.get()) if password.get() else self.complain("Type a password first."), True)
        if wake["password_set"]:
            self._button("wake_off", "Turn off for all devices", lambda: save(""))
            tk.Label(self.body, font=self.text, bg=PAPER, fg=SOFT, text=(
                "Shared with a device that wakes us: " + (wake["folder"] or "nothing"))).pack(anchor="w")

    def _web(self):
        self._heading("Our web servers", "Lets a paired device open a web server that runs on this computer, in its "
                      "own browser, through the encrypted link. Nobody may until you tick the device, or "
                      "all paired devices, also those you pair later. The web server takes such a visitor for somebody at this computer.")
        self._own_servers(self.body, self.session.devices(), lambda: self.go("web"))
        name = self._field("web_name", "Name, such as My site")
        port = self._field("web_port", "Port, such as 80 or 443")

        def add(*_):
            if self.attempt(self.session.add_web_server, name.get(), port.get()):
                self.go("web")
        self._button("web_add", "Add web server", add, True)
        port.bind("<Return>", add)

    def _own_servers(self, parent, devices, again):
        """One row for each of our web servers, with a box for each device."""
        for server in self.session.web_servers():
            port = server["port"]
            row = ttk.Frame(parent)
            row.pack(fill="x", pady=(0, self.px(8)))
            tk.Label(row, text=f"{server['name']} (port {port})", font=self.bold, bg=PAPER, fg=INK).pack(side="left")

            def remove(port=port):
                self.attempt(self.session.remove_web_server, port)
                again()
            button = ttk.Button(row, text="Remove", command=remove)
            button.pack(side="right")
            self.parts["web_remove", port] = button
            every = tk.BooleanVar(row, bool(server.get("all")))

            def change(port=port, every=every):
                self.attempt(self.session.allow_web_all, port, every.get())
                again()
            box = ttk.Checkbutton(row, text="All paired devices may use it", variable=every, command=change)
            box.keep = every
            box.pack(side="right", padx=self.px(10))
            self.parts["web_all", port] = box
            for device in () if server.get("all") else reversed(devices):
                allowed = tk.BooleanVar(row, device in server["devices"])
                box = ttk.Checkbutton(row, text=f"{device} may use it", variable=allowed)
                box.configure(command=lambda p=port, d=device, v=allowed: self.attempt(
                    self.session.allow_web, p, d, v.get()))
                box.keep = allowed  # Tk forgets a variable nobody holds
                box.pack(side="right", padx=self.px(10))
                self.parts["web_allow", port, device] = box

    def _busy(self):
        texts = {"preparing": "Asking public servers for our address.",
                 "calling": "Press Connect on the other device too.",
                 "connecting": "Both devices are sending to each other to open the way."}
        self._heading(self.session.device, texts[self.drawn[0]] + " This stops by itself if there is no answer.")
        bar = ttk.Progressbar(self.body, mode="indeterminate")
        bar.pack(fill="x", pady=(0, self.px(20)))
        bar.start(20)
        if self.drawn[0] != "calling":
            return
        if self.session.state()["wake_sent"]:
            saved = self.session.saved_key_used
            self._label(("Waking it with the saved password." if saved else "Waking it.")
                        + " If nothing happens, the password may be wrong or remote wake is off there.")
            if saved:
                self._forget_password(self.session.device)
            return
        password = self._field("password", "Nobody there? Type the wake password that was set on that device",
                               show="\u2022")

        remember = tk.BooleanVar(self.body, False)
        if self.session.vault:
            box = ttk.Checkbutton(self.body, text="Remember it on this computer, encrypted, and use it with Connect",
                                  variable=remember)
            box.pack(anchor="w", pady=(0, self.px(10)))
            self.parts["remember"] = box
        else:
            tk.Label(self.body, font=self.small, bg=PAPER, fg=SOFT, text="It can be remembered only with a keyring and "
                     "secret-tool (sudo apt install libsecret-tools).").pack(anchor="w", pady=(0, self.px(10)))

        def wake(*_):
            if self.attempt(self.session.wake_now, password.get(), remember.get()):
                self.drawn = None
                self.draw()
        self._button("wake_now", "Wake it", wake)
        password.bind("<Return>", wake)

    def _code(self):
        self._heading(f"Pair with {self.session.device}", "Send your code to the other device, and paste its code "
                      "below. Codes are not secret and work only this once.")
        self._label("Your code")
        mine = tk.Text(self.body, height=3, font=self.mono, bg=SIDE, fg=INK, relief="flat", wrap="char",
                       padx=self.px(10), pady=self.px(8))
        mine.insert("1.0", self.session.code)
        mine.configure(state="disabled")
        mine.pack(fill="x", pady=(self.px(4), self.px(8)))

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(self.session.code)
            self.parts["copy"].configure(text="Copied")
        self._button("copy", "Copy my code", copy)
        theirs = self._field("theirs", "Code of the other device")
        send = lambda *_: self.attempt(self.session.submit_code, theirs.get())
        self._button("submit", "Continue", send, True)
        theirs.bind("<Return>", send)
        theirs.focus_set()

    def _confirm(self):
        self._heading("Is this number the same on both screens?", "Compare every group. If they differ, somebody "
                      "may have swapped a code on the way.")
        groups = self.session.safety.split()
        number = tk.Label(self.body, text=" ".join(groups[:4]) + "\n" + " ".join(groups[4:]), font=self.number,
                          bg=PALE, fg=INK, padx=self.px(20), pady=self.px(16))
        number.pack(anchor="w", pady=(0, self.px(16)))
        self._button("same", "Yes, they are the same", lambda: self.attempt(self.session.confirm, True), True)
        self._button("differ", "No, they differ", lambda: self.attempt(self.session.confirm, False))

    def _live(self):
        book = ttk.Notebook(self.body)
        book.pack(fill="both", expand=True)
        files = ttk.Frame(book, padding=(0, self.px(10)))
        chat = ttk.Frame(book, padding=(0, self.px(10)))
        book.add(files, text="Their files")
        photos = ttk.Frame(book, padding=(0, self.px(10)))
        book.add(photos, text="Media", state="hidden")
        self.gallery = Gallery(self, photos)
        book.add(chat, text="Chat")
        web = ttk.Frame(book, padding=(self.px(10), self.px(12)))
        book.add(web, text="Web")
        self.web_shown = None
        row = ttk.Frame(files)
        row.pack(side="bottom", fill="x", pady=(self.px(8), 0))
        tree = ttk.Treeview(files, columns=("size", "status"), selectmode="extended")
        for column, text, width in (("#0", "Name", 320), ("size", "Size", 90), ("status", "Download", 160)):
            tree.heading(column, text=text, anchor="w")
            tree.column(column, width=self.px(width), stretch=column != "size", anchor="w")
        bar = ttk.Scrollbar(files, command=tree.yview)
        tree.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        tree.pack(fill="both", expand=True)

        def download(*_):
            for item in tree.selection():
                self.attempt(self.session.get, self.names[int(item)])
        tree.bind("<Double-1>", download)
        tree.bind("<Return>", download)
        for key, text, command in (("download", "Download selected", download),
                                   ("all", "Download all", session_call(self, "get", "*")),
                                   ("refresh", "Refresh", session_call(self, "refresh"))):
            self.parts[key] = ttk.Button(row, text=text, command=command)
            self.parts[key].pack(side="left", padx=(0, self.px(8)))
        self.parts["tree"], self.names, self.status_shown = tree, [], {}
        line = ttk.Frame(chat)
        line.pack(side="bottom", fill="x", pady=(self.px(8), 0))
        entry = ttk.Entry(line, font=self.text)

        def say(*_):
            if self.attempt(self.session.say, entry.get()):
                entry.delete(0, "end")
        self.parts["say"] = ttk.Button(line, text="Send", style="Main.TButton", command=say)
        self.parts["say"].pack(side="right", padx=(self.px(8), 0))
        entry.pack(fill="x", expand=True)
        entry.bind("<Return>", say)
        talk = tk.Text(chat, font=self.text, bg=PAPER, fg=INK, relief="flat", wrap="word", state="disabled",
                       height=4, spacing3=self.px(4))
        talk.tag_configure("who", foreground=SOFT, font=self.small)
        talk.pack(fill="both", expand=True)
        self.parts.update(entry=entry, talk=talk, book=book, web=web, photos=photos)
        self.talk_seen = None

    def _fill_web(self, state):
        """Their web servers to open, and ours with this device's permission."""
        now = str((state["offers"], self.session.web_servers()))
        if now == self.web_shown:
            return
        self.web_shown = now
        web, device = self.parts["web"], state["device"]
        for child in web.winfo_children():
            child.destroy()

        def line(text, **options):
            tk.Label(web, text=text, bg=PAPER, **{"font": self.text, "fg": SOFT, **options}).pack(anchor="w")
        line(f"Web servers of {device}", font=self.bold, fg=INK)
        if not state["offers"]:
            line(f"None. {device} has to add one and allow this device.")
        for offer in state["offers"]:
            row = ttk.Frame(web)
            row.pack(fill="x", pady=(self.px(8), 0))
            tk.Label(row, text=f"{offer['name']} (port {offer['port']})", font=self.text, bg=PAPER, fg=INK).pack(side="left")
            button = ttk.Button(row, text="Open in browser", style="Main.TButton",
                                command=lambda port=offer["port"]: self.attempt(self.browse, port))
            button.pack(side="right")
            self.parts["web_open", offer["port"]] = button
            if offer["url"]:
                address = ttk.Entry(row, font=self.text, width=36)
                address.insert(0, offer["url"])
                address.configure(state="readonly")
                address.pack(side="right", padx=self.px(10))
        line("")
        line("Our web servers", font=self.bold, fg=INK)
        if not self.session.web_servers():
            line("None. Add one under \"Our web servers\" while not connected.")
        self._own_servers(web, [device], lambda: None)

    def browse(self, port):
        webbrowser.open(self.session.open_web(port))

    # -------------------------------------------------------------- refreshing

    def look_for_newer(self):
        """The files here may have been updated while this window was open."""
        if time.monotonic() >= self.next_look:
            self.next_look = time.monotonic() + 5
            installed = installed_version()
            if installed and installed != VERSION:
                self.version_line.configure(fg=BAD, text=f"Version {VERSION}. Version {installed} is installed: close "
                                                         "this window and start it again.")

    def tick(self, again=True):
        self.look_for_newer()
        state = self.session.state()
        phase = state["phase"]
        if phase not in REST:
            self.page = ("device", state["device"])
        self.draw()
        text, colour = STATUS[phase]
        if phase not in REST:
            text = f"{text}: {state['device']}"
        self.status.configure(text=text)
        self.dot.delete("all")
        self.dot.create_oval(self.px(2), self.px(2), self.px(12), self.px(12), fill=colour, outline="")
        if phase in REST:
            self.stop_button.grid_remove()
            self.where.configure(text=state["reason"][:1].upper() + state["reason"][1:])
        else:
            self.stop_button.grid(row=0, column=2, rowspan=2)
            lines = [f"Path: {state['peer']}"] if state["peer"] else []
            count = f" ({state['shared_count']} files)" if phase in LIVE else ""
            lines.append(f"Shared by us, read only: {state['folder']}{count}" if state["folder"]
                         else "We share nothing")
            if state["other_version"]:
                lines.append(f"{state['device']} has version {state['their_version']}, this is {VERSION}. "
                             "Update the older one.")
            if state["symmetric"]:
                lines.append("This network makes direct connections over the internet difficult.")
            self.where.configure(text="\n".join(lines))
        if phase in LIVE:
            self._fill(state)
        last = (len(state["log"]), state["log"][-1] if state["log"] else None)
        if last != self.log_seen:
            self.log_seen = last
            self.log.configure(state="normal")
            self.log.delete("1.0", "end")
            for i, entry in enumerate(state["log"]):
                self.log.insert("end", ("\n" if i else "") + entry["time"] + "  ", "time", entry["text"])
            self.log.configure(state="disabled")
            self.log.see("end")
        if again:
            self.timer = self.root.after(250, self.tick)

    def _fill(self, state):
        tree = self.parts["tree"]
        if state["remote_version"] != self.version:
            self.version, self.status_shown = state["remote_version"], {}
            files = self.session.remote_files()
            self.names = [file["name"] for file in files]
            tree.delete(*tree.get_children())
            for i, file in enumerate(files):
                tree.insert("", "end", iid=str(i), text=clean(file["name"]), values=(size_text(file["size"]), ""))
            self.rows = {name: str(i) for i, name in enumerate(self.names)}
            self.gallery.show([(file["name"], file["kind"], file["time"]) for file in files if file["kind"]], len(files))
        for item in state["downloads"]:
            text = {"waiting": "Waiting", "running": f"{item['percent']}%", "saved": "Saved",
                    "paused": "Paused", "failed": f"Not saved: {item['note']}"}[item["status"]]
            if self.status_shown.get(item["name"]) != text and item["name"] in self.rows:
                self.status_shown[item["name"]] = text
                tree.set(self.rows[item["name"]], "status", text)
        self.gallery.tick(state)
        self._fill_web(state)
        seen = (len(state["messages"]), state["messages"][-1] if state["messages"] else None)
        if seen != self.talk_seen:
            self.talk_seen = seen
            talk = self.parts["talk"]
            talk.configure(state="normal")
            talk.delete("1.0", "end")
            for i, message in enumerate(state["messages"]):
                who = "You" if message["mine"] else state["device"]
                talk.insert("end", ("\n" if i else "") + f"{message['time']}  {who}  ", "who", message["text"])
            talk.configure(state="disabled")
            talk.see("end")

    def close(self):
        if self.closing:
            return
        wake = self.session.wake_settings()
        if wake["password_set"] and wake["devices"] and not messagebox.askyesno(
                "Quit", "While PeerBurrow is not running, no device can wake this computer. Quit it?",
                parent=self.root) or self.closing:
            return
        self.closing = True
        self.root.after_cancel(self.timer)
        self.root.after_cancel(self.sweeper)
        if self.gallery and self.gallery.viewer:
            self.gallery.viewer.close()
        self.session.shut_down()
        end = time.monotonic() + 3
        while self.films and time.monotonic() < end:  # VLC lets go of its window first
            self.root.update()
            time.sleep(0.01)
        self.root.destroy()


def installed_version():
    try:
        found = re.search(r'^VERSION = "([\d.]+)"', VERSION_FILE.read_text("utf-8"), re.MULTILINE)
    except OSError:
        return ""
    return found[1] if found else ""


def day_title(seconds, whole_month=False):
    """As a phone would say it."""
    if not seconds:
        return "Without a date"
    day, today = datetime.date.fromtimestamp(seconds), datetime.date.today()
    if whole_month:
        return f"{day:%B} {day.year}"
    if day in (today, today - datetime.timedelta(1)):
        return "Today" if day == today else "Yesterday"
    return f"{day:%A}, {day.day} {day:%B}" if day.year == today.year else f"{day.day} {day:%B} {day.year}"


def picks(items):
    """What the gallery can show: all, one kind, or a folder as an album."""
    found = {"All": lambda item: True}
    if len({item[1] for item in items}) > 1:
        found["Photos"] = lambda item: item[1] == "photo"
        found["Videos"] = lambda item: item[1] == "video"
    albums = list(dict.fromkeys(item[0].rpartition("/")[0] for item in items))
    if len(albums) > 1:
        for album in filter(None, albums):
            found[clean(album) + "/"] = lambda item, album=album: item[0].rpartition("/")[0] == album
    return found


class Gallery:
    """The photos and videos among their files, newest first, by date. Only what is on
    the screen is drawn and fetched, so a folder with thousands of photos is fine."""

    SIZES = (70, 105, 150, 210, 300)

    def __init__(self, app, frame):
        self.app, self.frame = app, frame
        self.all, self.items, self.drawn, self.offered = [], [], {}, False
        self.places, self.rows, self.tops = [], [], []
        self.viewer, self.size = None, 2
        px = app.px
        self.cell, self.gap = px(150), px(3)
        row = ttk.Frame(frame, padding=(0, px(6)))
        row.pack(side="top", fill="x")
        self.pick = tk.StringVar(frame, "All")
        self.choice = ttk.Combobox(row, textvariable=self.pick, state="readonly", width=24, font=app.text)
        self.choice.pack(side="left")
        self.choice.bind("<<ComboboxSelected>>", lambda _: self.choose())
        self.count = tk.Label(row, font=app.small, bg=PAPER, fg=SOFT)
        self.count.pack(side="left", padx=px(10))
        self.larger = ttk.Button(row, text="+", width=2, command=lambda: self.resize(1))
        self.smaller = ttk.Button(row, text="\u2212", width=2, command=lambda: self.resize(-1))
        self.larger.pack(side="right")
        self.smaller.pack(side="right", padx=px(4))
        self.note = tk.Label(frame, font=app.small, bg=PAPER, fg=SOFT, anchor="w", justify="left")
        self.note.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.canvas = tk.Canvas(frame, bg=PAPER, highlightthickness=0, takefocus=1, yscrollincrement=px(50))
        bar = ttk.Scrollbar(frame, command=self.look)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.lay_out())
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<MouseWheel>", lambda e: self.scroll(-1 if e.delta > 0 else 1))
        self.canvas.bind("<Button-4>", lambda _: self.scroll(-1))  # Linux
        self.canvas.bind("<Button-5>", lambda _: self.scroll(1))
        self.canvas.bind("<Control-MouseWheel>", lambda e: self.resize(1 if e.delta > 0 else -1))
        self.canvas.bind("<Control-Button-4>", lambda _: self.resize(1))
        self.canvas.bind("<Control-Button-5>", lambda _: self.resize(-1))
        for key, how in (("<Prior>", ("scroll", -1, "pages")), ("<Next>", ("scroll", 1, "pages")),
                         ("<Home>", ("moveto", 0)), ("<End>", ("moveto", 1))):
            self.canvas.bind(key, lambda _, how=how: self.look(*how))

    def show(self, items, of):
        """A new list. If most of the folder is photos, it opens as a gallery."""
        book = self.app.parts["book"]
        self.all = sorted(items, key=lambda item: -item[2])
        book.tab(self.frame, state="normal" if items else "hidden", text=f"Media ({len(items)})")
        if of and not self.offered:
            self.offered = True
            if 2 * len(items) >= of:
                book.select(self.frame)
        self.note.configure(text="Click a photo to see it large, or a video to play it. Ctrl and the mouse wheel change "
                                 "the size." if pillow() else "To see the pictures here, this computer needs Pillow:  "
                            + ("pip install pillow" if sys.platform == "win32" else "sudo apt install python3-pil"))
        self.choose()

    def choose(self):
        kinds = picks(self.all)
        if self.pick.get() not in kinds:
            self.pick.set("All")
        self.choice.configure(values=list(kinds))
        self.choice.selection_clear()
        self.items = [item for item in self.all if kinds[self.pick.get()](item)]
        videos = sum(item[1] == "video" for item in self.items)
        self.count.configure(text=", ".join(f"{n} {what}{'s' * (n != 1)}" for n, what in (
            (len(self.items) - videos, "photo"), (videos, "video")) if n))
        self.lay_out()

    def resize(self, way):
        self.size = min(len(self.SIZES) - 1, max(0, self.size + way))
        self.lay_out()

    def lay_out(self):
        """Squares from edge to edge, under a heading for each day or month."""
        self.canvas.delete("all")
        self.drawn, self.places, self.rows = {}, [], []
        width, wanted, head = self.canvas.winfo_width(), self.app.px(self.SIZES[self.size]), self.app.px(44)
        self.columns = max(2, round((width + self.gap) / (wanted + self.gap)))
        self.cell = max(8, (width + self.gap) // self.columns - self.gap)
        step, y, column, day = self.cell + self.gap, 0, 0, None
        for i, (_, _, seconds) in enumerate(self.items):
            title = day_title(seconds, self.size < 2)
            if title != day:
                y += step if column else 0
                self.canvas.create_text(self.app.px(4), y + head - self.app.px(10), anchor="sw", text=title,
                                        font=self.app.bold, fill=INK, tags="day")
                y, column, day = y + head, 0, title
            if not column:
                self.rows.append((y, i))
            self.places.append((column * step, y))
            column += 1
            if column == self.columns:
                y, column = y + step, 0
        y += step if column else 0
        self.tops = [row[0] for row in self.rows]
        self.canvas.configure(scrollregion=(0, 0, width, max(y, self.canvas.winfo_height())))
        self.fill()

    def look(self, *how):
        self.canvas.yview(*how)
        self.fill()

    def scroll(self, way):
        self.look("scroll", way, "units")

    def fill(self):
        if not self.items or not self.canvas.winfo_viewable():
            return
        top = self.canvas.canvasy(0)
        first = bisect.bisect_right(self.tops, top - self.cell)
        last = bisect.bisect_left(self.tops, top + self.canvas.winfo_height())
        begin = self.rows[first][1] if first < len(self.rows) else len(self.items)
        seen = range(begin, self.rows[last][1] if last < len(self.rows) else len(self.items))
        for i in [i for i in self.drawn if i not in seen]:
            self.canvas.delete(f"tile{i}")
            del self.drawn[i]
        for i in seen:
            name, kind, _ = self.items[i]
            x, y = self.places[i]
            if i not in self.drawn:
                self.drawn[i] = None
                self.canvas.create_rectangle(x, y, x + self.cell, y + self.cell, fill=SIDE, outline="", tags=f"tile{i}")
            if self.drawn[i] is None and (data := self.app.session.preview(name)) is not None:
                ppm = read_preview(data, (self.cell, self.cell), True)
                if ppm:
                    self.drawn[i] = tk.PhotoImage(master=self.canvas, data=ppm)
                    self.canvas.create_image(x, y, anchor="nw", image=self.drawn[i], tags=f"tile{i}")
                else:
                    self.drawn[i] = ""
                    self.canvas.create_text(x + self.cell // 2, y + self.cell // 2, width=self.cell - 4 * self.gap,
                                            justify="center", font=self.app.small, fill=SOFT, tags=f"tile{i}",
                                            text=clean(name.rpartition("/")[2])[:60])
                if kind == "video":
                    side = self.app.px(20)
                    x, y = x + 2 * self.gap, y + self.cell - 2 * self.gap - side
                    self.canvas.create_rectangle(x, y, x + side, y + side, fill=INK, outline="", tags=f"tile{i}")
                    self.canvas.create_text(x + side // 2, y + side // 2, text="\u25b6", font=self.app.small,
                                            fill="white", tags=f"tile{i}")

    def click(self, event):
        self.canvas.focus_set()
        across, down = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        row = bisect.bisect_right(self.tops, down) - 1
        i = self.rows[row][1] + int(across // (self.cell + self.gap)) if row >= 0 else len(self.items)
        if i < len(self.items):
            x, y = self.places[i]
            if x <= across < x + self.cell and y <= down < y + self.cell:
                if self.viewer:
                    self.viewer.close()
                self.viewer = Viewer(self, i)

    def tick(self, state):
        self.fill()
        if self.viewer:
            self.viewer.tick(state)


class Viewer:
    """One photo or video, as large as its window."""

    def __init__(self, gallery, index):
        self.gallery, self.app, self.index = gallery, gallery.app, index
        app, px = self.app, self.app.px
        self.items = gallery.items
        self.top = top = tk.Toplevel(app.root, bg=INK)
        top.geometry(f"{px(900)}x{px(700)}")
        top.minsize(px(420), px(320))
        self.row = row = ttk.Frame(top, padding=px(10))
        row.pack(side="bottom", fill="x")
        self.back = ttk.Button(row, text="Previous", command=lambda: self.move(-1))
        self.next = ttk.Button(row, text="Next", command=lambda: self.move(1))
        self.save = ttk.Button(row, style="Main.TButton", command=lambda: app.attempt(app.session.get, self.name))
        self.film, self.stage, self.played, self.held = None, None, False, False
        self.here = ttk.Button(row, text="Play", style="Main.TButton", command=self.play_here)
        self.play = ttk.Button(row, text="Play in browser", command=lambda: app.attempt(self.start),
                               style="TButton" if VLC.available() else "Main.TButton")
        for button in (self.back, self.next, self.save):
            button.pack(side="left", padx=(0, px(8)))
        self.label = tk.Label(row, font=app.small, bg=PAPER, fg=SOFT, anchor="w")
        self.label.pack(side="left", fill="x", expand=True)
        self.bar = bar = ttk.Frame(top, padding=(px(10), px(10), px(10), 0))  # only while a video plays
        self.pause = ttk.Button(bar, text="Pause", width=8, command=self.toggle)
        self.pause.pack(side="left")
        self.clock = tk.Label(bar, font=app.small, bg=PAPER, fg=INK, text="0:00 / 0:00")
        self.clock.pack(side="left", padx=px(10))
        self.wide = ttk.Button(bar, text="Full screen", command=self.full)
        self.wide.pack(side="right")
        self.loud = ttk.Scale(bar, from_=0, to=100, length=px(90), value=app.volume)
        self.loud.pack(side="right", padx=px(10))
        tk.Label(bar, text="Volume", font=app.small, bg=PAPER, fg=SOFT).pack(side="right")
        self.line = ttk.Scale(bar, from_=0, to=1)
        self.line.pack(side="left", fill="x", expand=True)
        for scale, moved, let_go in ((self.line, self.point, self.jump), (self.loud, self.volume, self.volume)):
            scale.bind("<Button-1>", moved)
            scale.bind("<B1-Motion>", moved)
            scale.bind("<ButtonRelease-1>", let_go)
        self.screen = tk.Label(top, bg=INK, fg="white", font=app.text)
        self.screen.pack(fill="both", expand=True)
        self.screen.pack_propagate(False)
        self.screen.bind("<Configure>", lambda _: self.draw(True))
        for button, way in (("<MouseWheel>", 0), ("<Button-4>", 1), ("<Button-5>", -1)):
            top.bind(button, lambda e, way=way: self.zoom_by(way or (1 if e.delta > 0 else -1), e))
        for key, way in (("<plus>", 1), ("<KP_Add>", 1), ("<minus>", -1), ("<KP_Subtract>", -1)):
            top.bind(key, lambda _, way=way: self.zoom_by(way))
        self.screen.bind("<Double-Button-1>", lambda e: self.zoom_by(3 if self.zoom == 1 else -99, e))
        self.screen.bind("<Button-1>", self.grab)
        self.screen.bind("<B1-Motion>", self.drag)
        for key, way in (("<Left>", -1), ("<Right>", 1)):
            top.bind(key, lambda _, way=way: self.film.jump(self.film.time + way * 10000) if self.film
                     else self.move(way))
        top.bind("<Escape>", lambda _: self.full() if top.attributes("-fullscreen") else self.close())
        top.bind("<F11>", lambda _: self.full())
        top.bind("<space>", self.space)
        top.protocol("WM_DELETE_WINDOW", self.close)
        top.focus_set()
        self.move(0)

    @property
    def name(self):
        return self.items[self.index][0]

    def start(self):
        address = self.app.session.play(self.name)
        self.stop()
        webbrowser.open(address)

    # ------------------------------------------------------- a video in here

    def play_here(self):
        try:
            reader = self.app.session.play_here(self.name)
        except Problem as problem:
            self.screen.configure(image="", text=str(problem))
            return
        self.stop()
        self.stage = tk.Frame(self.top, bg="black")
        self.screen.pack_forget()
        self.here.pack_forget()
        self.bar.pack(side="bottom", fill="x")
        self.stage.pack(fill="both", expand=True)
        self.stage.bind("<Double-Button-1>", lambda _: self.full())
        self.stage.bind("<Button-1>", lambda _: self.top.focus_set())
        self.stage.update_idletasks()
        self.played = self.held = False
        self.film = Player(self.stage.winfo_id(), reader, self.name, self.app.volume)
        self.app.films.append(self.film)
        self.follow(self.film)

    def follow(self, film):
        """Keeps the controls at the place of the video."""
        if film is not self.film:
            return
        state = film.state
        if state == PLAYING and not self.played:
            self.played = True
            film.set_volume(self.app.volume)  # there is no sound to set before it plays
        if state == ERROR or state == ENDED and not self.played:
            self.stop()
            self.shown = "none"
            self.screen.configure(image="", text="This video cannot be played here. Try the browser, or download it.")
            return
        self.pause.configure(text="Play" if state in (PAUSED, ENDED) else "Pause")
        now, length = film.length if state == ENDED else film.time, film.length
        if length and not self.held:
            self.line.configure(to=length, value=now)
            self.clock.configure(text=f"{clock(now)} / {clock(length)}")
        elif not self.played:
            self.clock.configure(text="Loading")
        self.top.after(200, self.follow, film)

    def toggle(self):
        if self.film:
            state = self.film.state
            self.film.again() if state == ENDED else self.film.pause(state != PAUSED)

    def space(self, event):
        if self.film and not isinstance(event.widget, ttk.Button):  # a button takes the key itself
            self.toggle()

    def point(self, event):
        scale = event.widget
        part = min(1, max(0, event.x / max(1, scale.winfo_width())))
        scale.configure(value=part * float(scale.cget("to")))
        if scale is self.line:
            self.held = True
            self.clock.configure(text=f"{clock(scale.get())} / {clock(scale.cget('to'))}")
        return "break"

    def jump(self, _):
        self.held = False
        if self.film and self.film.length:
            if self.film.state == ENDED:
                self.film.again()
            self.film.jump(self.line.get())
        return "break"

    def volume(self, event):
        self.point(event)
        self.app.volume = round(self.loud.get())
        if self.film:
            self.film.set_volume(self.app.volume)
        return "break"

    def full(self):
        wide = not self.top.attributes("-fullscreen")
        if self.film or self.shown == "big" or not wide:
            self.top.attributes("-fullscreen", wide)
            self.wide.configure(text="Leave full screen" if wide else "Full screen")
            if wide:
                self.row.pack_forget()
            else:
                self.row.pack(side="bottom", fill="x", before=self.bar if self.film else self.screen)

    def stop(self, then=lambda: None):
        """Ends the video. Its part of the window goes when VLC has let go of it."""
        film, stage, self.film, self.stage = self.film, self.stage, None, None
        if not film:
            then()
            return
        film.close()
        stage.pack_forget()
        self.bar.pack_forget()
        self.screen.pack(fill="both", expand=True)
        self.buttons()
        if self.top.attributes("-fullscreen"):
            self.full()

        def wait():
            if not film.finished.is_set():
                self.app.root.after(20, wait)
                return
            self.app.films.remove(film)
            stage.destroy()
            then()
        wait()

    def buttons(self):
        for button in (self.here, self.play):
            button.pack_forget()
        if self.items[self.index][1] == "video":
            for button in (self.here, self.play) if VLC.available() else (self.play,):
                button.pack(side="left", padx=(0, self.app.px(8)), before=self.save)

    def move(self, way):
        self.stop()
        self.index = min(len(self.items) - 1, max(0, self.index + way))
        self.back.configure(state="normal" if self.index else "disabled")
        self.next.configure(state="normal" if self.index < len(self.items) - 1 else "disabled")
        self.top.title(clean(self.name))
        self.buttons()
        self.label.configure(text=f"{self.index + 1} of {len(self.items)}   {clean(self.name)}   "
                                  + day_title(self.items[self.index][2]))
        self.shown = self.image = None  # which size is drawn: None, "small", "big" or "none"
        self.zoom, self.middle, self.whole = 1, (0.5, 0.5), None
        self.draw()

    # ------------------------------------------------------- a closer look

    def scale(self):
        """Points on the screen for each point of the photo."""
        room = self.screen.winfo_width(), self.screen.winfo_height()
        return min(1, room[0] / self.whole[0], room[1] / self.whole[1]) * self.zoom

    def zoom_by(self, steps, event=None):
        """What is under the mouse stays there."""
        if self.film or self.shown != "big":
            return
        before = self.scale()
        self.zoom = min(8, max(1, self.zoom * 1.25 ** steps)) if steps > -99 else 1
        after = self.scale()
        away = (0, 0)
        if event and event.widget is self.screen:
            away = event.x - self.screen.winfo_width() / 2, event.y - self.screen.winfo_height() / 2
        self.move_to([at + far / side * (1 / before - 1 / after)
                      for at, far, side in zip(self.middle, away, self.whole)])

    def move_to(self, middle):
        room, scale = (self.screen.winfo_width(), self.screen.winfo_height()), self.scale()
        half = [min(0.5, size / scale / side / 2) for size, side in zip(room, self.whole)]
        self.middle = tuple(min(1 - edge, max(edge, at)) for at, edge in zip(middle, half))
        self.draw(True)

    def grab(self, event):
        self.top.focus_set()
        self.held_at = event.x, event.y, self.middle

    def drag(self, event):
        if self.zoom > 1 and self.shown == "big":
            x, y, middle = self.held_at
            self.move_to([at - far / side / self.scale() for at, far, side in
                          zip(middle, (event.x - x, event.y - y), self.whole)])

    def draw(self, again=False):
        if again:
            self.shown = None
        if self.shown in ("big", "none"):
            return
        box = max(50, self.screen.winfo_width()), max(50, self.screen.winfo_height())
        small, big = self.app.session.preview(self.name), self.app.session.preview(self.name, True)
        kind, data = ("big", big) if big else ("small", small) if small else ("none", b"")
        if big is None and not small:
            self.screen.configure(image="", text="Loading")
            return
        if kind == self.shown:
            return
        if kind == "big" and not self.whole and (full := read_preview(data, (9999, 9999))):
            self.whole = tuple(map(int, full[:20].split()[1:3]))
        ppm = read_preview(data, box, zoom=self.zoom, middle=self.middle)
        self.shown = "none" if big == b"" else kind
        self.image = tk.PhotoImage(master=self.top, data=ppm) if ppm else None
        self.screen.configure(image=self.image or "", text="" if ppm else self.advice())

    def advice(self):
        if self.items[self.index][1] != "video":
            return "No preview. You can still download the file."
        if VLC.available():
            return "Press Play."
        return ("Press \"Play in browser\". To play videos in this window, install VLC and start PeerBurrow again.\n"
                "If the browser cannot play this kind of video, download it.")

    def tick(self, state):
        self.draw()
        download = next((d for d in state["downloads"] if d["name"] == self.name), {"status": ""})
        self.save.configure(text={"": "Download original", "waiting": "Waiting", "running": f"{download.get('percent')}%",
                                  "saved": "Saved", "paused": "Paused", "failed": "Not saved"}[download["status"]])

    def close(self):
        if self.gallery.viewer is self:
            self.gallery.viewer = None
        self.top.withdraw()
        self.stop(self.top.destroy)


def clock(milliseconds):
    minutes, seconds = divmod(int(float(milliseconds)) // 1000, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def session_call(app, name, *arguments):
    return lambda: app.attempt(getattr(app.session, name), *arguments)


def main():
    parser = argparse.ArgumentParser(description="Encrypted folder sharing and chat")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--home", type=pathlib.Path, default=pathlib.Path.home() / ".udp-punch",
                        help="folder of the keys")
    parser.add_argument(FLAG, action="store_true", help="begin without a window, as an icon near the clock")
    args = parser.parse_args()
    only = OnlyOne(args.home)
    if not only.first:
        if not args.startup:
            only.ask()
        return
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on large screens
    root = tk.Tk()
    try:
        session = Session(args.home)
    except KeyProblem as problem:
        root.withdraw()
        messagebox.showerror("PeerBurrow", str(problem))
        sys.exit(1)
    tray = Tray(pathlib.Path(__file__).with_name("icon.png"))
    app = App(root, session, tray)
    if args.startup:
        root.withdraw() if tray.works() else root.iconify()
    app.serve(only)
    root.mainloop()
    tray.close()
    only.close()


if __name__ == "__main__":
    main()
