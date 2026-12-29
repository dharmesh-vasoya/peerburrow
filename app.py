"""The window for Windows and Linux:  python app.py"""
import argparse
import pathlib
import re
import sys
import time
import tkinter as tk
import webbrowser
from tkinter import filedialog, font, messagebox, ttk

from files import clean
from keys import KeyProblem, change_settings, load_settings
from previews import pillow, read_preview
from session import LIVE, REST, Problem, Session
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
    def __init__(self, root, session):
        self.root, self.session = root, session
        self.page, self.drawn, self.version, self.log_seen = ("pair", ""), None, -1, None
        self.folder = tk.StringVar(root, load_settings(session.home).get("folder", ""))
        self.parts, self.gallery = {}, None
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
        root.protocol("WM_DELETE_WINDOW", self.close)
        devices = session.devices()
        self.go("device", devices[0]) if devices else self.go("pair")
        self.tick()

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
        style.configure("TCheckbutton", background=PAPER)
        style.map("TCheckbutton", background=[("active", PAPER)], indicatorcolor=[("selected", ACCENT)])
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
        self.wake_line = tk.Label(side, font=self.small, bg=SIDE, fg=SOFT, justify="left",
                                  wraplength=self.px(190))
        self.wake_line.pack(side="bottom", anchor="w", pady=(0, self.px(6)))
        self.version_line = tk.Label(side, text=f"Version {VERSION}", font=self.small, bg=SIDE, fg=SOFT, justify="left",
                                     wraplength=self.px(190))
        self.version_line.pack(side="bottom", anchor="w", pady=(0, self.px(6)))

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
            self.gallery.show([(file["name"], file["kind"]) for file in files if file["kind"]], len(files))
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
        wake = self.session.wake_settings()
        if wake["password_set"] and wake["devices"] and not messagebox.askyesno(
                "Close", "While the app is closed, no device can wake this computer. Close it?", parent=self.root):
            return
        self.root.after_cancel(self.timer)
        self.session.shut_down()
        self.root.destroy()


def installed_version():
    try:
        found = re.search(r'^VERSION = "([\d.]+)"', VERSION_FILE.read_text("utf-8"), re.MULTILINE)
    except OSError:
        return ""
    return found[1] if found else ""


class Gallery:
    """The photos and videos among their files, as a grid. Only what is on the
    screen is drawn and fetched, so a folder with thousands of photos is fine."""

    def __init__(self, app, frame):
        self.app, self.frame = app, frame
        self.items, self.drawn, self.offered = [], {}, False
        self.viewer = None
        px = app.px
        self.cell, self.gap = px(150), px(8)
        self.note = tk.Label(frame, font=app.small, bg=PAPER, fg=SOFT, anchor="w", justify="left")
        self.note.pack(side="bottom", fill="x", pady=(px(8), 0))
        self.canvas = tk.Canvas(frame, bg=PAPER, highlightthickness=0, takefocus=1)
        bar = ttk.Scrollbar(frame, command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.lay_out())
        self.canvas.bind("<Button-1>", self.click)
        self.canvas.bind("<MouseWheel>", lambda e: self.scroll(-1 if e.delta > 0 else 1))
        self.canvas.bind("<Button-4>", lambda _: self.scroll(-1))  # Linux
        self.canvas.bind("<Button-5>", lambda _: self.scroll(1))

    def show(self, items, of):
        """A new list. If most of the folder is photos, it opens as a gallery."""
        book = self.app.parts["book"]
        self.items = items
        book.tab(self.frame, state="normal" if items else "hidden", text=f"Media ({len(items)})")
        if of and not self.offered:
            self.offered = True
            if 2 * len(items) >= of:
                book.select(self.frame)
        self.note.configure(text="Click a photo to see it large, or a video to play it." if pillow() else
                            "To see the pictures here, this computer needs Pillow:  "
                            + ("pip install pillow" if sys.platform == "win32" else "sudo apt install python3-pil"))
        self.lay_out()

    def lay_out(self):
        self.canvas.delete("all")
        self.drawn = {}
        step = self.cell + self.gap
        self.columns = max(1, (self.canvas.winfo_width() + self.gap) // step)
        rows = -(-len(self.items) // self.columns)
        self.canvas.configure(scrollregion=(0, 0, self.columns * step, max(rows * step, self.canvas.winfo_height())),
                              yscrollincrement=step // 2)
        self.fill()

    def scroll(self, way):
        self.canvas.yview_scroll(way, "units")
        self.fill()

    def place(self, i):
        step = self.cell + self.gap
        return i % self.columns * step, i // self.columns * step

    def fill(self):
        if not self.items or not self.canvas.winfo_viewable():
            return
        step = self.cell + self.gap
        top = self.canvas.canvasy(0)
        first = max(0, int(top // step)) * self.columns
        seen = range(first, min(len(self.items), int((top + self.canvas.winfo_height()) // step + 1) * self.columns))
        for i in [i for i in self.drawn if i not in seen]:
            self.canvas.delete(f"tile{i}")
            del self.drawn[i]
        for i in seen:
            name, kind = self.items[i]
            x, y = self.place(i)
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
                    self.canvas.create_text(x + self.cell // 2, y + self.cell // 2, width=self.cell - self.gap,
                                            justify="center", font=self.app.small, fill=SOFT, tags=f"tile{i}",
                                            text=clean(name.rpartition("/")[2])[:60])
                if kind == "video":
                    self.canvas.create_text(x + self.gap, y + self.cell - self.gap, anchor="sw", text="\u25b6 Video",
                                            font=self.app.small, fill="white" if ppm else ACCENT, tags=f"tile{i}")

    def click(self, event):
        step = self.cell + self.gap
        column, across = divmod(int(self.canvas.canvasx(event.x)), step)
        row, down = divmod(int(self.canvas.canvasy(event.y)), step)
        i = row * self.columns + column
        if column < self.columns and across < self.cell and down < self.cell and i < len(self.items):
            if self.viewer:
                self.viewer.close()
            self.viewer = Viewer(self, i)

    def tick(self, state):
        self.fill()
        if self.viewer:
            self.viewer.tick(state)


class Viewer:
    """One photo, as large as its window."""

    def __init__(self, gallery, index):
        self.gallery, self.app, self.index = gallery, gallery.app, index
        app, px = self.app, self.app.px
        self.items = gallery.items
        self.top = top = tk.Toplevel(app.root, bg=INK)
        top.geometry(f"{px(900)}x{px(700)}")
        top.minsize(px(420), px(320))
        row = ttk.Frame(top, padding=px(10))
        row.pack(side="bottom", fill="x")
        self.back = ttk.Button(row, text="Previous", command=lambda: self.move(-1))
        self.next = ttk.Button(row, text="Next", command=lambda: self.move(1))
        self.save = ttk.Button(row, style="Main.TButton", command=lambda: app.attempt(app.session.get, self.name))
        self.play = ttk.Button(row, text="Play in browser", style="Main.TButton", command=lambda: app.attempt(self.start))
        for button in (self.back, self.next, self.play, self.save):
            button.pack(side="left", padx=(0, px(8)))
        self.label = tk.Label(row, font=app.small, bg=PAPER, fg=SOFT, anchor="w")
        self.label.pack(side="left", fill="x", expand=True)
        self.screen = tk.Label(top, bg=INK, fg="white", font=app.text)
        self.screen.pack(fill="both", expand=True)
        self.screen.pack_propagate(False)
        self.screen.bind("<Configure>", lambda _: self.draw(True))
        for key, way in (("<Left>", -1), ("<Right>", 1)):
            top.bind(key, lambda _, way=way: self.move(way))
        top.bind("<Escape>", lambda _: self.close())
        top.bind("<Destroy>", lambda e: e.widget is top and self.closed())
        top.focus_set()
        self.move(0)

    @property
    def name(self):
        return self.items[self.index][0]

    def start(self):
        webbrowser.open(self.app.session.play(self.name))

    def move(self, way):
        self.index = min(len(self.items) - 1, max(0, self.index + way))
        self.back.configure(state="normal" if self.index else "disabled")
        self.next.configure(state="normal" if self.index < len(self.items) - 1 else "disabled")
        self.top.title(clean(self.name))
        if self.items[self.index][1] == "video":
            self.play.pack(side="left", padx=(0, self.app.px(8)), before=self.save)
        else:
            self.play.pack_forget()
        self.label.configure(text=f"{self.index + 1} of {len(self.items)}   {clean(self.name)}")
        self.shown = self.image = None  # which size is drawn: None, "small", "big" or "none"
        self.draw()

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
        ppm = read_preview(data, box)
        self.shown = "none" if big == b"" else kind
        self.image = tk.PhotoImage(master=self.top, data=ppm) if ppm else None
        self.screen.configure(image=self.image or "", text="" if ppm else ("Press Play. If the browser cannot play this kind of video, download it."
                                                                           if self.items[self.index][1] == "video" else
                                                                           "No preview. You can still download the file."))

    def tick(self, state):
        self.draw()
        download = next((d for d in state["downloads"] if d["name"] == self.name), {"status": ""})
        self.save.configure(text={"": "Download original", "waiting": "Waiting", "running": f"{download.get('percent')}%",
                                  "saved": "Saved", "paused": "Paused", "failed": "Not saved"}[download["status"]])

    def close(self):
        self.top.destroy()

    def closed(self):
        if self.gallery.viewer is self:
            self.gallery.viewer = None


def session_call(app, name, *arguments):
    return lambda: app.attempt(getattr(app.session, name), *arguments)


def main():
    parser = argparse.ArgumentParser(description="Encrypted folder sharing and chat")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("--home", type=pathlib.Path, default=pathlib.Path.home() / ".udp-punch",
                        help="folder of the keys")
    args = parser.parse_args()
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
    App(root, session)
    root.mainloop()


if __name__ == "__main__":
    main()
