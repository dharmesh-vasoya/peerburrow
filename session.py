"""What both apps (window and phone) are built on: one connection, as plain data.

A screen calls the methods here and draws what state() returns. No screen code
here, and nothing about keys leaves this file except the safety number.
"""
import collections
import hmac
import ipaddress
import json
import pathlib
import queue
import socket
import threading
import time

from files import RECEIVED, Files, Interrupted, NoAnswer, TransferError, clean, why_not_share
from keys import NAME, change_settings, load_identity, load_peers, load_settings, save_peers
from link import STUN_SERVERS, Link, local_addresses, main_address, resolve
from media import MediaServer, MediaShare, Reader
from meet import BROKERS, MIN_PASSWORD, Meet, password_key, wake_proof
from previews import NoPreview, Previews, Stale, media_kind
from streams import MAX_OFFERS, Streams
from vault import VaultProblem, system_vault
from version import VERSION
from secure import Rejected, read_code, safety_number

# First time:  idle -> preparing -> code -> confirm -> connecting -> connected
# Paired:      idle -> preparing -> calling -> connecting -> connected
# Always:      connected <-> reconnecting (one minute at most) -> ended
LIVE = ("connected", "reconnecting")
REST = ("idle", "ended")
CALL_FOR = 60        # seconds we call a paired device before giving up
CALL_EVERY = 3
PREVIEW_MEMORY = 64 * 2 ** 20
WRONG_LIMIT = 5      # wrong wake passwords from one device...
WRONG_PAUSE = 900    # ...in this many seconds, then it is ignored that long


class Problem(Exception):
    """Something the person has to know, in plain words."""


def where(ip):
    return "local network" if ipaddress.IPv4Address(ip).is_private else "internet"


class Session:
    def __init__(self, home, make_files=None, stun=STUN_SERVERS, find_lan=local_addresses, brokers=BROKERS, tls=True, vault=system_vault):
        self.home = pathlib.Path(home)
        self.closing, self._watching = False, threading.Lock()
        self.vault = vault()  # encrypts saved wake passwords; None: they cannot be saved
        self.identity = load_identity(self.home)
        self.make_files, self.stun, self.find_lan = make_files or self._folder_files, stun, find_lan
        # Never call into the link while holding this: its thread calls us back.
        self.lock = threading.RLock()
        self.run = 0
        self.link = None
        self.log = []
        self.wrong, self.told = {}, {}
        self._reset()
        self.meet = Meet(self.identity, self._on_note, self._note, brokers, tls)
        self._watch()

    def _reset(self):
        self.phase, self.reason, self.device, self.folder = "idle", "", "", ""
        self.code, self.safety, self.addresses = "", "", []
        self.peer, self.symmetric, self.new_code = "", False, False
        self.messages, self.downloads, self.remote = [], {}, []
        self.remote_version, self.shared_count, self.notice = 0, 0, ""
        self._remote_by_name = {}
        self.previews, self.preview_bytes = collections.OrderedDict(), 0  # (file, big) -> JPEG or b""
        self._wanted, self._want, self.previews_work = {}, threading.Event(), True
        self._pending = None
        self.their_version, self.player = "", None
        self.offers, self.opened = {}, {}  # web servers of the peer: port -> name, port -> address
        self._remember, self.saved_key_used = False, False
        self.paired, self.woken, self._wake_key, self._offer = False, False, None, None

    # ---------------------------------------------------------- what to draw

    def state(self):
        with self.lock:
            return {
                "phase": self.phase, "reason": self.reason, "device": self.device,
                "folder": self.folder, "shared_count": self.shared_count, "code": self.code,
                "safety": self.safety, "addresses": list(self.addresses), "peer": self.peer,
                "helpers": self.meet.online, "woken": self.woken, "symmetric": self.symmetric, "new_code": self.new_code,
                "messages": list(self.messages), "notice": self.notice,
                "downloads": [{"name": name, **what} for name, what in self.downloads.items()],
                "offers": [{"port": port, "name": name, "url": self.opened.get(port, "")}
                           for port, name in sorted(self.offers.items())],
                "version": VERSION, "their_version": self.their_version,
                "other_version": self.their_version not in ("", VERSION),
                "previews_work": self.previews_work, "wake_sent": self._wake_key is not None,
                "saved_key_used": self.saved_key_used, "can_remember": self.vault is not None,
                "remote_version": self.remote_version, "log": list(self.log),
            }

    def state_json(self):
        return json.dumps(self.state())

    def remote_files(self):
        with self.lock:
            return [{"name": name, "size": size, "kind": media_kind(name),
                     # in seconds; 0 if it makes no sense, it comes from the peer
                     "time": changed // 10 ** 9 if 0 < changed < 4 * 10 ** 18 else 0}
                    for name, size, changed in self.remote]

    def remote_files_json(self):
        return json.dumps(self.remote_files())

    def devices(self):
        """Names of the devices that were accepted once."""
        return sorted(load_peers(self.home))

    def devices_json(self):
        return json.dumps(self.devices())

    def _note(self, text):
        with self.lock:
            self.log.append({"time": time.strftime("%H:%M:%S"), "text": text})
            del self.log[:-300]

    # -------------------------------------------------------- what people do

    def _folder_files(self, folder, device, on_event):
        """The normal case: a folder of this computer, or None to share nothing."""
        if folder:
            root = pathlib.Path(folder)
            if not root.is_dir():
                raise Problem("This folder does not exist.")
            reason = why_not_share(root, self.home)
            if reason:
                raise Problem(f"This folder cannot be shared: {reason}. Choose a folder inside it.")
            return Files(root, root / (RECEIVED + device), on_event), str(root)
        return Files(None, pathlib.Path.home() / "Downloads" / (RECEIVED + device), on_event), ""

    # ------------------------------------------------------------ web servers

    def web_servers(self):
        """Ours: [{"port", "name", "devices"}], and "all": True if every paired device may use it.
        Nobody may use one until allowed."""
        return load_settings(self.home).get("web", [])

    def web_servers_json(self):
        return json.dumps(self.web_servers())

    def _save_web(self, servers):
        with change_settings(self.home) as settings:
            settings["web"] = servers
        with self.lock:
            link, device = self.link, self.device
        if link and link.streams:
            link.streams.set_offers(self._offers_for(device))

    def _offers_for(self, device):
        paired = device in load_peers(self.home)
        return {server["port"]: server["name"] for server in self.web_servers()
                if paired and (server.get("all") or device in server["devices"])}

    def add_web_server(self, name, port):
        """A web server that already runs on this device."""
        name, servers = name.strip(), self.web_servers()
        if not 1 <= len(name) <= 32 or not name.isprintable():
            raise Problem("Give the web server a name of up to 32 characters.")
        port = str(port).strip()
        if not (port.isascii() and port.isdigit() and len(port) < 6 and 0 < int(port) < 65536):
            raise Problem("The port is a number from 1 to 65535, for example 80 or 443.")
        if any(server["port"] == int(port) for server in servers):
            raise Problem(f"Port {port} is already in the list.")
        if len(servers) >= MAX_OFFERS:
            raise Problem(f"At most {MAX_OFFERS} web servers.")
        self._save_web(sorted([*servers, {"port": int(port), "name": name, "devices": []}],
                              key=lambda server: server["port"]))
        self._note(f"Web server {name} (port {port}) added, no device may use it yet")

    def remove_web_server(self, port):
        self._save_web([server for server in self.web_servers() if server["port"] != port])
        self._note(f"Web server on port {port} is no longer offered")

    def allow_web(self, port, device, allowed):
        if allowed and device not in load_peers(self.home):
            raise Problem("Only a paired device can be allowed.")
        servers = self.web_servers()
        for server in servers:
            if server["port"] == port:
                server["devices"] = sorted(set(server["devices"]) - {device} | ({device} if allowed else set()))
                self._save_web(servers)
                self._note(f"{device} {'may' if allowed else 'may not'} use our web server {server['name']} "
                           f"(port {port})")

    def allow_web_all(self, port, allowed):
        """Every paired device, also those paired later. Never anybody else."""
        servers = self.web_servers()
        for server in servers:
            if server["port"] == port:
                server["all"] = bool(allowed)
                self._save_web(servers)
                self._note(f"{'All paired devices' if allowed else 'Only the chosen devices'} may use our web server "
                           f"{server['name']} (port {port})")

    def open_web(self, port):
        """Makes a web server of the peer reachable on this computer. Returns its address here."""
        with self.lock:
            link, name, device = self.link, self.offers.get(port), self.device
            if self.phase not in LIVE or name is None:
                raise Problem("This web server is not offered any more.")
        ours = link.streams.listen(port)
        # A name of its own for each device keeps their cookies apart. Browsers take
        # every name that ends in .localhost for this computer.
        host = device.lower().replace("_", "-").strip("-") or "device"
        url = f"{'https' if str(port).endswith('443') else 'http'}://{host}.localhost:{ours}/"
        with self.lock:
            new, self.opened[port] = port not in self.opened, url
        if new:
            self._note(f"{name} of {device} is open at {url}, on this device only")
        return url

    # ----------------------------------------------------- waking this device

    def wake_settings(self):
        """Who may connect while nobody is here. Empty by default."""
        wake = load_settings(self.home).get("wake", {})
        return {"password_set": bool(wake.get("key")), "folder": wake.get("folder", ""),
                "devices": wake.get("devices", []),
                "remembered": sorted(load_settings(self.home).get("remembered", {}))}

    def wake_settings_json(self):
        return json.dumps(self.wake_settings())

    def set_wake_password(self, password, folder=None):
        """An empty password turns remote wake off for all devices."""
        if not password:
            with change_settings(self.home) as settings:
                settings.pop("wake", None)
            self._note("Remote wake is off")
        else:
            if len(password) < MIN_PASSWORD:
                raise Problem(f"The password needs at least {MIN_PASSWORD} characters.")
            self.make_files(folder, "check", lambda *_: None)  # refuses a bad folder now, not later
            key = password_key(password, self.identity.public_key().public_bytes_raw()).hex()
            with change_settings(self.home) as settings:
                settings["wake"] = {"key": key, "folder": folder or "",
                                    "devices": settings.get("wake", {}).get("devices", [])}
            self._note("Remote wake password set")
        self._watch()

    def allow_wake(self, device, allowed):
        with change_settings(self.home) as settings:
            wake = settings.get("wake")
            if allowed and not wake:
                raise Problem("Set a wake password first.")
            if allowed and device not in load_peers(self.home):
                raise Problem("Only a paired device can be allowed.")
            if wake:
                wake["devices"] = sorted(set(wake["devices"]) - {device} | ({device} if allowed else set()))
        if wake:
            self._note(f"{device} {'may' if allowed else 'may not'} wake this device")
        self._watch()

    def _watch(self):
        """Uses the helper servers only while there is a reason to."""
        with self._watching:
            if not self.closing:
                self._watch_now()

    def _watch_now(self):
        peers, names = load_peers(self.home), set()
        wake = self.wake_settings()
        if wake["password_set"]:
            names |= set(wake["devices"])
        with self.lock:
            if self.device and self.phase in ("calling", "connecting", "reconnecting"):
                names.add(self.device)
        self.meet.watch({name: bytes.fromhex(peers[name]) for name in names if name in peers})

    def _on_note(self, name, public, note):
        """A genuine, fresh note of a paired device. It brings the device's code."""
        try:
            if read_code(note["code"])[1] != public:
                return
        except Rejected:
            return
        with self.lock:
            phase, link, ours = self.phase, self.link, self.device == name
            if ours and phase == "preparing" and self.paired:
                self._offer = note["code"]
                return
            if ours and phase == "calling":
                self._note(f"{name} answered")
        if ours and phase == "calling":
            self._connect(note["code"])
        elif ours and phase in ("connecting", *LIVE) and link.peer_public:
            try:
                if link.use_code(note["code"]) and phase in LIVE:
                    with self.lock:
                        self.phase = "connecting"
                    self._note(f"{name} was restarted, connecting again")
            except Rejected:
                pass
        elif phase in REST:
            self._asked_to_wake(name, public, note)

    def _asked_to_wake(self, name, public, note):
        wake = load_settings(self.home).get("wake", {})
        if name not in wake.get("devices", []):
            return
        now = time.monotonic()
        # One press of Connect sends the same code many times: that is one try.
        call = read_code(note["code"])[0][32:48]
        wrong = self.wrong[name] = [w for w in self.wrong.get(name, []) if now - w[0] < WRONG_PAUSE]
        if len(wrong) >= WRONG_LIMIT or any(call == w[1] for w in wrong):
            return
        if not note.get("proof"):
            if now - self.told.get(name, -60) >= 60:
                self.told[name] = now
                self._note(f"{name} is calling without the wake password. Press Connect to accept.")
            return
        right = wake_proof(bytes.fromhex(wake["key"]), public, self.meet.mine, note["t"], note["code"])
        if not hmac.compare_digest(right.encode(), note["proof"].encode("utf-8", "replace")):
            wrong.append((now, call))
            self._note(f"REFUSED: {name} used a wrong wake password ({len(wrong)} of {WRONG_LIMIT})")
            return
        self._note(f"{name} woke this device with the right password")
        try:
            self.begin(name, wake["folder"] or None, paired=True, offer=note["code"])
        except Problem as problem:
            self._note(f"Could not start: {problem}")

    def connect(self, device, folder=None, password="", lan=True):
        """The Connect button of a paired device.

        Works if the person there presses Connect too, or if that device allows
        ours to wake it and `password` is the one that was set there.
        """
        peers = load_peers(self.home)
        if device not in peers:
            raise Problem("This device is not paired yet.")
        key = password_key(password, bytes.fromhex(peers[device])) if password else None
        saved = None if key else self._saved_key(device, peers[device])
        self.begin(device, folder, lan, paired=True, wake_key=key or saved)
        if saved:
            with self.lock:
                self.saved_key_used = True
            self._note(f"Using the saved wake password of {device}")

    def begin(self, device, folder=None, lan=True, paired=False, wake_key=None, offer=None):
        """The first connection, with codes. For paired devices: connect()."""
        device = device.strip()
        if not NAME.fullmatch(device):
            raise Problem("Give the other device a short name: letters, digits, - and _ only.")
        with self.lock:
            if self.phase not in REST:
                raise Problem("Disconnect first.")
            self.run += 1
            run = self.run

            def on_event(kind, value):
                if run == self.run:  # not from a connection that was closed
                    self._event(kind, value)
            files, label = self.make_files(folder, device, on_event)
            self._reset()
            self.phase, self.device, self.folder = "preparing", device, label
            self.paired, self._wake_key, self._offer = paired, wake_key, offer
            self.woken = offer is not None
            self.jobs = queue.Queue()
        self._note(f"Sharing, read only: {label}" if label else "Sharing nothing, only receiving")
        threading.Thread(target=self._prepare, args=(run, files, on_event, lan), daemon=True).start()

    def _prepare(self, run, files, on_event, lan):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 ** 20)
            sock.bind(("0.0.0.0", 0))
            link = Link(sock, self.identity, resolve(self.stun), self.find_lan() if lan else [], on_event,
                        files, main_address if lan else lambda: [])
            Streams(link, on_event).media = MediaShare(files, on_event)
            Previews(files)
            code, addresses = link.gather()
        except OSError as error:
            on_event("closed", f"the network does not work ({error.strerror})")
            return
        with self.lock:
            if run == self.run and addresses:
                self.link, self.code = link, code
                self.addresses = [f"{ip}:{port}" for ip, port in addresses]
                self.symmetric, self.phase = link.symmetric_nat, "calling" if self.paired else "code"
                offer = self._offer
                self._note("Our addresses: " + ", ".join(
                    f"{ip}:{port} ({where(ip)})" for ip, port in addresses))
                if self.symmetric:
                    self._note("This network gives every connection a new port. "
                               "A direct link over the internet may fail.")
                threading.Thread(target=self._work, args=(run, link, files, self.jobs), daemon=True).start()
                threading.Thread(target=self._look, args=(run, link, files), daemon=True).start()
                ready = True
            else:
                ready = False
        if not ready:
            link._end("no network address found, check the connection")
        elif self.paired:
            self._note(f"Calling {self.device}")
            if offer:
                self._connect(offer)
            self._call(run, link)

    def _call(self, run, link):
        """Sends our code through the helper servers until the link is up."""
        self._watch()
        end = time.monotonic() + CALL_FOR
        while run == self.run:
            with self.lock:
                phase, device, key, code = self.phase, self.device, self._wake_key, link.my_code
            if phase not in ("calling", "connecting", "reconnecting"):
                break
            if time.monotonic() > end:
                if phase == "calling":
                    link._end(f"{device} did not answer. Press Connect there too, or check that its app is "
                              "running, that it allows remote wake, and the wake password")
                break
            self.meet.send(device, code, key)
            # Quickly until a server is reached, then at an easy pace.
            time.sleep(CALL_EVERY if self.meet.online else 0.3)
        self._watch()

    def submit_code(self, text):
        """The code of the other device: at the start, or a newer one later."""
        with self.lock:
            phase, link, device = self.phase, self.link, self.device
        if phase not in ("code", *LIVE):
            raise Problem("Not now.")
        try:
            if phase in LIVE:
                if link.use_code(text):
                    with self.lock:
                        self.phase = "connecting"
                    self._note(f"{device} was restarted, connecting again")
                else:
                    self._note(f"Took over the new addresses of {device}")
                with self.lock:
                    self.new_code = False
                return
            public = read_code(text)[1]
            if public == link.public:
                raise Rejected("that is this device's own code")
        except Rejected as error:
            raise Problem(f"Code not accepted: {error}.") from error
        saved = load_peers(self.home).get(device)
        if saved is None:
            with self.lock:
                self._pending = text, public
                self.safety, self.phase = safety_number(link.public, public), "confirm"
        elif saved != public.hex():
            self._note(f"STOPPED: the code has a different key than {device} had before")
            raise Problem(f"STOPPED: this code has a different key than '{device}' had before. Someone may "
                          "be in the middle, or the other device was set up again. Only if you know why: "
                          "disconnect, forget the device, and compare the safety number again.")
        else:
            self._note(f"Key matches the saved {device}")
            self._connect(text)

    def confirm(self, same):
        """The person compared the safety number on both screens."""
        with self.lock:
            if self.phase != "confirm":
                return
            (text, public), self._pending, self.safety = self._pending, None, ""
            if not same:
                self.phase = "code"
            device = self.device
        if not same:
            self._note("Safety numbers differ: refused, nothing saved")
            return
        peers = load_peers(self.home)
        peers[device] = public.hex()
        save_peers(self.home, peers)
        self._note(f"{device} accepted, its key is saved")
        self._connect(text)

    def _connect(self, text):
        with self.lock:
            self.phase, link = "connecting", self.link
        if link:
            link.start(text, CALL_FOR if self.paired else 180)

    def say(self, text):
        text = text.strip()
        with self.lock:
            link, live = self.link, self.phase in LIVE
        if not text:
            return
        if not live:
            raise Problem("Not connected.")
        try:
            link.send_text(text)
        except ValueError as error:
            raise Problem(f"Not sent: {error}.") from error
        with self.lock:
            self.messages.append({"mine": True, "text": text, "time": time.strftime("%H:%M")})
            del self.messages[:-500]

    # What is saved is the key made from the password, not the password. It wakes
    # only that one device, and only together with the secret key of this one.

    def _saved_key(self, device, public):
        text = load_settings(self.home).get("remembered", {}).get(device)
        if not text or not self.vault:
            return None
        try:
            return self.vault.unprotect(text, f"wake {device} {public}".encode())
        except (VaultProblem, ValueError):
            self._note(f"The saved wake password of {device} cannot be opened any more, type it again")
            self.forget_wake_password(device)
            return None

    def _save_key(self, device, key):
        try:
            public = load_peers(self.home)[device]
            text = self.vault.protect(key, f"wake {device} {public}".encode())
        except (VaultProblem, KeyError) as problem:
            self._note(f"The wake password was not saved: {problem}")
            return
        with change_settings(self.home) as settings:
            settings.setdefault("remembered", {})[device] = text
        self._note(f"Wake password of {device} saved, encrypted")

    def forget_wake_password(self, device):
        with change_settings(self.home) as settings:
            known = settings.get("remembered", {}).pop(device, None)
        if known:
            self._note(f"Saved wake password of {device} deleted")

    def wake_now(self, password, remember=False):
        """While calling: nobody is there, so wake the device with its password.
        remember: save it, encrypted, once it has worked."""
        with self.lock:
            device, calling = self.device, self.phase == "calling"
            if not calling:
                raise Problem("Press Connect first.")
            if self._wake_key:  # the other side counts one try for each call
                raise Problem("Already tried. To use another password, disconnect and connect again.")
        if not password:
            raise Problem("Type the wake password that was set on the other device.")
        key = password_key(password, bytes.fromhex(load_peers(self.home)[device]))
        with self.lock:
            self._wake_key, self._remember = key, bool(remember and self.vault)
        self._note(f"Waking {device}")

    def preview(self, name, big=False):
        """A JPEG to show for a file of the peer: None while it is on its way,
        empty if there is none. Ask again as long as it is on the screen;
        what nobody asks for any more is not fetched."""
        with self.lock:
            file = self._remote_by_name.get(name)
            if self.phase not in LIVE or not file or not self.previews_work:
                return b""
            key = file, bool(big)
            if key in self.previews:
                self.previews.move_to_end(key)
                return self.previews[key]
            self._wanted[key] = time.monotonic()
        self._want.set()
        return None

    def play(self, name):
        """The address where a player on this device finds a video of the peer."""
        player, file = self._playable(name)
        return player.address(file)

    def play_here(self, name):
        """The same video for a player inside this program."""
        return Reader(*self._playable(name))

    def _playable(self, name):
        with self.lock:
            file, link = self._remote_by_name.get(name), self.link
            if self.phase not in LIVE or not file:
                raise Problem("This video is not there any more.")
            if media_kind(name) != "video":
                raise Problem("This is not a video.")
            if not self.their_version or self.their_version.startswith("older"):
                raise Problem(f"To play videos, {self.device} needs version 1.3 or newer. You can download it.")
            if not self.player:
                self.player = MediaServer(link.files, link.streams)
            return self.player, file

    def refresh(self):
        """Asks for the other side's list of files."""
        with self.lock:
            self.previews_work = True
            for key in [key for key, data in self.previews.items() if not data]:
                del self.previews[key]
        self._job("list")

    def get(self, name):
        """Downloads one file, or all with '*'."""
        with self.lock:
            if self.phase not in LIVE:
                raise Problem("Not connected.")
            names = [file[0] for file in self.remote] if name == "*" else [name]
            for one in names:
                if self.downloads.get(one, {}).get("status") not in ("running", "saved"):
                    self.downloads[one] = {"status": "waiting", "percent": 0, "note": ""}
        self._job("get", name)

    def _job(self, *job):
        with self.lock:
            if self.phase in LIVE:
                self.jobs.put(job)

    def disconnect(self):
        with self.lock:
            link, phase = self.link, self.phase
            if phase in REST:
                return
            self.link = None
        if link:
            link.close("disconnected by you")
        self._event("closed", "disconnected by you")
        with self.lock:
            self.run += 1
        self._watch()

    def shut_down(self):
        """The app is closing."""
        self.disconnect()
        with self._watching:
            self.closing = True
            self.meet.watch({})

    def back_to_start(self):
        with self.lock:
            if self.phase == "ended":
                self._reset()

    def forget(self, device):
        with self.lock:
            if self.device == device and self.phase not in REST:
                raise Problem("Disconnect first.")
        self.allow_wake(device, False)
        self.forget_wake_password(device)
        for server in self.web_servers():
            if device in server["devices"]:
                self.allow_web(server["port"], device, False)
        peers = load_peers(self.home)
        if peers.pop(device, None):
            save_peers(self.home, peers)
            self._watch()
            self._note(f"{device} forgotten: it has no access any more")

    # ------------------------------------------------------------- background

    def _work(self, run, link, files, jobs):
        """List and downloads, one after the other."""
        while run == self.run and link.state != "closed":
            try:
                job, *what = jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            problem = ""
            try:
                if job == "list":
                    listed = files.list()[1]
                    with self.lock:
                        self.remote, self.remote_version = listed, self.remote_version + 1
                        self._remote_by_name = {file[0]: file for file in listed}
                elif job == "get":
                    files.get(*what)
                elif job == "resume":
                    files.resume()
                elif job == "count":
                    count = len(files.share.look())
                    with self.lock:
                        self.shared_count = count
                    self._note(f"{self.device} can read {count} files in {self.folder}" if self.folder
                               else f"{self.device} can read nothing here")
            except TransferError as error:
                problem = f"{error}"
            except OSError as error:
                problem = error.strerror or "disk problem"
            with self.lock:
                if run != self.run:
                    return
                self.notice = problem and problem[0].upper() + problem[1:] + "."
                if job == "get":
                    for what in self.downloads.values():
                        if what["status"] == "running" and problem:
                            what.update(status="paused", note="continues after the next connection")
                        elif what["status"] == "waiting" and problem:
                            what.update(status="failed", note=problem)
            if problem:
                self._note(self.notice)

    def _look(self, run, link, files):
        """Fetches previews, only what is on the screen now, a large one first."""
        number, places = None, {}
        while run == self.run and link.state != "closed":
            now = time.monotonic()
            with self.lock:
                self._wanted = {key: when for key, when in self._wanted.items() if now - when < 1.5}
                key = next((key for key in self._wanted if key[1]), next(iter(self._wanted), None))
                if not key:
                    self._want.clear()
            if not key:
                self._want.wait(1)
                continue
            current, listed = files.current
            if current != number:
                number, places = current, {file: i for i, file in enumerate(listed)}
            data = b""
            try:
                if key[0] in places:
                    data = files.previews.fetch(number, places[key[0]], key[1])
            except Stale:
                time.sleep(0.3)  # a new list is on its way
                continue
            except NoAnswer:
                with self.lock:
                    if run == self.run:
                        self.previews_work = False
                self._note(f"No previews: the app on {self.device} is too old or busy. Refresh tries again.")
                continue
            except NoPreview:
                pass
            except Interrupted:
                time.sleep(0.3)
                continue
            except TransferError:  # reconnecting
                time.sleep(0.5)
                continue
            with self.lock:
                if run != self.run:
                    return
                self._wanted.pop(key, None)
                self.previews[key] = data
                self.preview_bytes += len(data)
                while self.preview_bytes > PREVIEW_MEMORY:
                    self.preview_bytes -= len(self.previews.popitem(last=False)[1])

    def _event(self, kind, value):
        """From the link's thread or a download."""
        with self.lock:
            if kind == "connected" or kind == "back":
                ip, port = value
                self.phase, self.new_code = "connected", False
                self.peer = f"{ip}:{port} ({where(ip)})"
                word = "Connected to" if kind == "connected" else "Reconnected to"
                self._note(f"{word} {self.device} at {self.peer}, encrypted")
                if self._remember:
                    self._remember = False
                    # Not here: the system may take its time or ask the person.
                    threading.Thread(target=self._save_key, args=(self.device, self._wake_key), daemon=True).start()
                if kind == "connected":
                    self.link.streams.set_offers(self._offers_for(self.device))
                    for job in ("count", "list", "resume"):
                        self.jobs.put((job,))
            elif kind == "lost":
                self.phase = "reconnecting"
                self._note(f"Link to {self.device} lost, trying again for a minute. "
                           "Messages wait, downloads pause.")
                threading.Thread(target=self._call, args=(self.run, self.link), daemon=True).start()
            elif kind == "newcode":
                self.code, self.new_code = value, True
                self._note(f"Our address changed, telling {self.device} through the helper servers")
            elif kind == "closed":
                if self.player:
                    self.player.close()
                    self.player = None
                if self.phase != "ended":
                    self.phase, self.reason, self.peer = "ended", value, ""
                    self._note(f"Ended: {value}")
                    if self.device:
                        self._note(f"{self.device} has no access now")
                    threading.Thread(target=self._watch, daemon=True).start()
            elif kind == "version":
                self.their_version = value
                self._note(f"{self.device} has version {value}" + ("" if value == VERSION else
                           f", this device has {VERSION}. Update the older one to use everything."))
            elif kind == "offers":
                for port in value.keys() - self.offers.keys():
                    self._note(f"{self.device} offers us its web server {value[port]} (port {port})")
                for port in self.offers.keys() - value.keys():
                    self._note(f"{self.device} no longer offers its web server {self.offers[port]}")
                self.offers = value
            elif kind == "text":
                self.messages.append({"mine": False, "text": clean(value), "time": time.strftime("%H:%M")})
                del self.messages[:-500]
            elif kind == "progress":
                self.downloads[value[0]] = {"status": "running", "percent": value[1], "note": ""}
            elif kind == "saved":
                self.downloads[value[0]] = {"status": "saved", "percent": 100, "note": value[1]}
            elif kind == "failed":
                self.downloads[value[0]] = {"status": "failed", "percent": 0, "note": value[1]}
            elif kind in ("log", "warning"):
                text = clean(value)
                if text.startswith("the other side"):
                    self._note(self.device + text[14:])
                elif text.startswith("REFUSED: the peer"):
                    self._note(f"REFUSED: {self.device}{text[17:]}")
                else:
                    self._note(text[0].upper() + text[1:])
