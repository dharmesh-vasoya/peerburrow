# UDP hole punching, encrypted, no server of our own

    python app.py                # the window, on Windows
    python3 app.py               # the window, on Linux
    python punch.py kali         # the same without a window

Android: `android/`, build with `gradlew :app:assembleRelease`. All of them use the same engine and can
talk to each other. The first time, pair two devices:

1. Each side asks two public STUN servers "what is my address?" and prints a code.
2. Copy each code to the other device and paste it (any chat or shared clipboard; codes are not secret).
3. The first time only: compare the safety number on both screens, then type `yes`.
4. Both sides send at the same moment, which opens both routers. Then chat and share files. `/quit` ends.

Needs Python 3.11+ and `cryptography` (Windows: `pip install cryptography`, Kali: `sudo apt install python3-cryptography`).

## Sharing a folder

The folder you start the program in is shared, read only, with the other device, both ways:

    cd D:\some-folder
    python D:\udp-punch\punch.py kali

`/ls` lists the other side's files, `/get NAME` (or its number) downloads one, `/get *` all, `/mine` shows yours.
Downloads go to `received-from-<name>` in your folder and never replace a file. Hidden files and links are
left out. Your home folder, a whole drive and the key folder are refused. `/get` copies once; it does not keep folders in sync.

The link stays open until one side quits. Lost packets are sent again. After 15 seconds of silence both sides
try to reconnect for one minute, then stop. Messages wait and downloads pause meanwhile. A download that was cut
off, even by closing the program, continues where it stopped after the next connection.

In `punch.py`, `/code CODE` takes a newer code of the other device if its address changed or it was restarted.
The apps do this by themselves.

## Photos

If the shared folder has photos or videos, the other app shows them in the tab "Photos", as a grid of small previews. It opens
by itself when at least half of the files are photos or videos. Click one to see it large, and download the original if you want it.

- The sharing device makes the previews. Details inside a photo, such as the place, do not go along (they do when the original is downloaded).
- Previews are kept only in memory, and only what is on the screen is fetched.
- On Windows and Linux this needs Pillow (`pip install pillow`, `sudo apt install python3-pil`). There HEIC photos and
  videos have no preview when the computer shares them; Android makes them for those too.
- Both devices need version 1.2 or newer.

## Connecting again, and remote wake (apps only)

Paired devices need no codes any more. Press Connect on both. They find each other through three free public MQTT
servers, all used at once, so one that works is enough. The apps use these servers only while connecting, or while
remote wake is on.

Remote wake connects to a device while nobody is there. It is off until its owner does both:
1. sets a wake password (and the folder to share then), and
2. allows the other device, one by one.

The caller presses Connect, then "Wake it", and types that password. Five wrong passwords from a device block it for 15 minutes. The app has to be
running on the sleeping device; it cannot switch on a computer that is off. Clocks may differ by up to 5 minutes.

## Web servers over the link (apps only)

A device can let a paired device open a web server that already runs on it, in the other device's normal browser.
Nothing is opened to the local network or the internet.

1. Windows or Linux: "Our web servers", add a name and the port, such as 80 or 443, and tick the device that may use it.
2. Connect. On the other device open the tab "Web" and press Open.

The address is like `http://kali.localhost:8080/` (port 80) or `https://kali.localhost:8443/` (port 443), or another
free port if that one is taken. It works only on that device and only while connected. Good to know:

- For port 443 the browser warns, because the certificate is made for another name. The link is encrypted either way.
- A web server sees such a visitor as somebody on its own computer. If it gives those extra rights, the other device gets them.
- While connected, every program on the visiting device can use the opened address, not only the browser.
- The Android app can open web servers, but not offer one.

Options: `--no-lan` internet path only, `--no-stun` local network only, `--forget` drop a saved key.
Tests: `python -m unittest -v`

## What protects the link

| Attack | Defence |
|---|---|
| Reading or changing messages | X25519 + ChaCha20-Poly1305, handshake Noise KK |
| Someone in the middle swaps the codes | Safety number the first time, saved key after that; a changed key stops the program |
| Stranger connects or scans the port | Packets without our MAC get no answer at all |
| Replay of old packets | Counter window in a session; one-time codes tie the handshake to this run |
| Key stolen later | Old recorded sessions stay unreadable (one-time keys) |
| Harmful message content | No message can run a command; control characters are hidden |
| Peer asks for files outside the folder | It can only ask by number from the list we made, never by path |
| MQTT server reads or links our notes | Sealed with a new key each, all one size; topics look random and change every hour |
| Forged, changed or replayed wake call | Only the paired device can seal one; each works once and for 5 minutes at most |
| Guessing the wake password | Only paired and allowed devices may try, five times; it is never sent, and stored only as a slow hash |
| Peer tries other ports or computers through us | It can name only a port we offered to it; we connect only to our own computer; everything else is refused and logged |
| Others on the visitor's network use the tunnel | It listens on 127.0.0.1 only |
| Peer floods the tunnel | At most 64 connections, with a limit on what each keeps in memory |
| A picture made to do harm | Previews are made anew by the sharing side; the other side takes only a JPEG of at most 1600 x 1600 and 3 MB |
| Peer asks for endless previews | Only listed photos, one at a time, 32 waiting at most |
| Peer sends a file named `../../x` | Unsafe names are refused; nothing is overwritten |

## What it does not do

- It cannot hide that the two addresses talk, or when and how much. STUN servers, MQTT servers and
  anyone who gets a code see your addresses. The MQTT servers can also see that two addresses use the same topic.
- Someone who controls the network can still block the link.
- Anyone who can read `~/.udp-punch/identity.key` can pretend to be that device, and can read its MQTT notes, also old
  recorded ones. These hold addresses, not files or messages. From them they could also try to guess a weak wake password.
- If both routers are "symmetric" (much mobile data and some office networks), a direct link is not possible without a relay server.
- IPv4 only. It is a proof of concept and has had no outside security review.
