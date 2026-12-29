"""Encrypted chat and folder sharing between two devices behind routers, with no server of our own.

    python punch.py linux-pc    (on Windows)
    python3 punch.py windows    (on Linux)

The name is your own label for the other device. The folder you start it in is
shared, read only, with that device. Downloads go to received-from-<name>.
"""
import argparse
import pathlib
import socket
import sys
import threading
import time

from files import RECEIVED, Files, TransferError, clean, why_not_share
from keys import NAME, KeyProblem, load_identity, load_peers, save_peers
from link import STUN_SERVERS, Link, local_addresses, main_address, resolve
from previews import Previews
from version import VERSION
from secure import Rejected, read_code, safety_number


def trust(home, name, mine, theirs):
    """Known device: the key must match. New device: the user compares numbers."""
    peers = load_peers(home)
    if name in peers:
        if peers[name] != theirs.hex():
            sys.exit(f"\nSTOPPED: this code has a different key than '{name}' had before.\n"
                     "Someone may be in the middle, or the other device was set up again.\n"
                     f"Only if you know why: python punch.py {name} --forget")
        print(f"Key matches the saved '{name}'.")
        return
    print(f"\nFirst time with '{name}'. Safety number:\n\n    {safety_number(mine, theirs)}\n")
    print("Look at the other device's screen. Every group must be the same.")
    if input("Same on both? Type yes: ").strip().lower() != "yes":
        sys.exit("Not connected. Nothing was saved.")
    peers[name] = theirs.hex()
    save_peers(home, peers)


HELP = """Type a message and press Enter, or:
  /ls          files the other device shares
  /get NAME    download one of them (its number works too)
  /get *       download all of them
  /mine        files you share
  /code CODE   use a new code of the other device; /code alone shows ours
  /quit        end"""


def show(files):
    for number, (name, size, *_) in enumerate(files, 1):
        print(f"{number:5}  {size:>14,}  {clean(name)}")
    print(f"{len(files)} files.", flush=True)


def in_background(work, *arguments):
    """Downloads run beside the keyboard, so commands work meanwhile."""
    def run():
        try:
            work(*arguments)
        except TransferError as error:
            print(f"Download stopped: {error}.", flush=True)
        except OSError as error:
            print(f"Download stopped: {error.strerror}.", flush=True)
    threading.Thread(target=run, daemon=True).start()


def command(link, files, line):
    """Runs one typed line. False means quit."""
    word, _, rest = line.strip().partition(" ")
    try:
        if word == "/quit":
            return False
        if word == "/ls":
            show(files.list()[1])
        elif word == "/get" and rest.strip():
            in_background(files.get, rest.strip())
        elif word == "/code" and rest.strip():
            if link.use_code(rest):
                print("The other side was restarted, connecting again...", flush=True)
            else:
                print("New addresses taken over.", flush=True)
        elif word == "/code":
            print(f"Our code:\n\n{link.my_code}\n", flush=True)
        elif word == "/mine":
            show(files.share.look())
        elif word.startswith("/"):
            print(HELP)
        elif line:
            link.send_text(line)
    except (TransferError, Rejected, ValueError) as error:
        print(f"Not done: {error}.")
    return True


def main():
    parser = argparse.ArgumentParser(description="Encrypted UDP hole punching chat")
    parser.add_argument("--version", action="version", version=VERSION)
    parser.add_argument("peer", help="your label for the other device, such as linux-pc")
    parser.add_argument("--no-lan", action="store_true",
                        help="leave local addresses out: use only the internet path")
    parser.add_argument("--no-stun", action="store_true", help="local network only, contact no STUN server")
    parser.add_argument("--forget", action="store_true", help="forget this device's saved key and stop")
    parser.add_argument("--port", type=int, default=0, help="local UDP port (default: a random one)")
    parser.add_argument("--home", type=pathlib.Path, default=pathlib.Path.home() / ".udp-punch",
                        help="folder of the keys")
    args = parser.parse_args()
    if not NAME.fullmatch(args.peer):
        sys.exit("Use only letters, digits, - and _ in the name.")
    try:
        identity = load_identity(args.home)
    except KeyProblem as error:
        sys.exit(str(error))
    if args.forget:
        peers = load_peers(args.home)
        print("Forgotten." if peers.pop(args.peer, None) else "No such device.")
        save_peers(args.home, peers)
        return

    connected, closed = threading.Event(), threading.Event()

    started = time.monotonic()
    shown = 0

    def log(text):
        print(f"[{time.monotonic() - started:6.1f}s] {text}", flush=True)

    def on_event(kind, value):
        nonlocal shown
        if kind == "log":
            log(value)
            return
        if kind == "progress" and time.monotonic() - shown > 2:
            shown = time.monotonic()
            log(f"{clean(value[0])}: {value[1]}%")
        if kind == "connected":
            print(f"\nCONNECTED, encrypted, directly to {value[0]}:{value[1]}\n"
                  + HELP, flush=True)
            connected.set()
            in_background(files.resume)
        elif kind == "lost":
            log("LINK LOST, trying to reconnect. Messages wait, downloads pause.")
        elif kind == "back":
            log(f"RECONNECTED to {value[0]}:{value[1]}")
        elif kind == "newcode":
            log("our address changed. If it does not reconnect by itself, type this on the other device:")
            print(f"\n/code {value}\n", flush=True)
        elif kind == "text":
            print(f"{args.peer}> {clean(value)}", flush=True)
        elif kind == "warning":
            print(f"\nNote: {value}", flush=True)
        elif kind == "closed":
            print(f"\nEnded: {value}.", flush=True)
            closed.set()

    folder = pathlib.Path.cwd()
    reason = why_not_share(folder, args.home)
    if reason:
        print(f"NOT sharing {folder}: {reason}.\nTo share, start this program inside the folder to share.")
    else:
        print(f"Sharing, read only: {folder}\n(hidden files and links are left out)")
    files = Files(None if reason else folder, folder / (RECEIVED + args.peer), on_event)
    Previews(files)  # an app on the other side may show our photos

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 2 ** 20)
    sock.bind(("0.0.0.0", args.port))
    log(f"using local UDP port {sock.getsockname()[1]}")
    servers = [] if args.no_stun else resolve(STUN_SERVERS)
    for ip, port in servers:
        log(f"asking STUN server {ip}:{port} for our public address")
    link = Link(sock, identity, servers,
                [] if args.no_lan else local_addresses(), on_event, files,
                (lambda: []) if args.no_lan else main_address)
    code, candidates = link.gather()
    if not candidates:
        sys.exit("No usable address found. Check the network.")
    if servers and not link.mapped:
        log("no STUN server answered: only the local network can work")
    print("Our addresses: " + ", ".join(f"{ip}:{port}" for ip, port in candidates))
    if link.symmetric_nat:
        print("Warning: this router gives every destination a new port (symmetric NAT).\n"
              "Direct connection over the internet will probably fail.")
    print(f"\nGive this code to the other device:\n\n{code}\n", flush=True)
    try:
        while True:
            theirs = input("Paste the other device's code: ")
            try:
                peer_public = read_code(theirs)[1]
                if peer_public == link.public:
                    raise Rejected("that is this device's own code")
                break
            except Rejected as error:
                print(f"Not accepted: {error}.")
        trust(args.home, args.peer, link.public, peer_public)
        link.start(theirs)
        print("Punching (up to 3 minutes, start the other side too)...", flush=True)
        while not connected.wait(0.2):
            if closed.is_set():
                print("If one side is on mobile data or an office network, its router may not allow this.")
                return
        while not closed.is_set():
            line = input()
            if closed.is_set() or not command(link, files, line):
                break
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        link.close()
        link.thread.join(1)


if __name__ == "__main__":
    main()
