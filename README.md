<p align="center"><img src="icon.png" width="128" alt="PeerBurrow icon: two devices with a direct line through a wall"></p>

<h1 align="center">PeerBurrow</h1>

<p align="center"><b>Free, open source, encrypted peer-to-peer file sharing, chat, video streaming and remote web access<br>
between Android, Windows and Linux, through UDP hole punching. No account, no cloud, no server of your own.</b></p>

<p align="center">
<a href="https://github.com/dharmesh-vasoya/peerburrow/releases/latest/download/PeerBurrow.apk"><b>Android</b></a> &nbsp;|&nbsp;
<a href="https://github.com/dharmesh-vasoya/peerburrow/releases/latest/download/PeerBurrow-Setup.exe"><b>Windows</b></a> &nbsp;|&nbsp;
<a href="https://github.com/dharmesh-vasoya/peerburrow/releases/latest/download/peerburrow.deb"><b>Linux (deb)</b></a> &nbsp;|&nbsp;
<a href="#how-it-works">How it works</a> &nbsp;|&nbsp;
<a href="#install">Install</a> &nbsp;|&nbsp;
<a href="#what-protects-the-link">Security</a> &nbsp;|&nbsp;
<a href="#questions">Questions</a>
</p>

<p align="center">
<img src="docs/desktop.png" height="380" alt="PeerBurrow on Windows showing shared photos in the Media tab">
<img src="docs/phone-gallery.png" height="380" alt="PeerBurrow on Android: the photos of a paired computer as a gallery, by date">
<img src="docs/phone-player.png" height="380" alt="PeerBurrow on Android streaming a video from a paired computer">
</p>

PeerBurrow connects two of your devices directly, also when both are behind home routers (NAT) and nothing is
forwarded. Both send to each other at the same moment, which opens the way through both routers. That is called UDP hole punching.
Your files go straight from one device to the other and are never stored in between.

## What you can do with it

- **Share a folder** between phone and PC, read only, with downloads that continue after an interruption
- **Browse photos and videos** of the other device like the gallery on a phone, and **stream videos** without downloading them first
- **Chat** between the two devices
- **Open a web server** of the other device, such as `localhost:8080`, in your own browser, without port forwarding
- **Connect again with one press**, and wake the app on a device where nobody is there, with a password you set
- See in a log what happens: which device has access, by which path, and what is shared

It is free: no price, no ads, no sign-up, [MIT licence](LICENSE).

## How it works

A home router lets answers in, but not strangers. So neither device can simply call the other. PeerBurrow gets around that
without a server in the middle:

<p align="center"><img src="docs/how-it-connects.png" width="640" alt="UDP hole punching step by step: both devices ask a STUN server for their public address, exchange it in sealed notes over MQTT, send to each other at the same moment to open both routers, then talk directly and encrypted"></p>

The first time, step 2 is done by you: you copy a code from each device to the other and compare the safety number.
On the same network the devices find the short way and stay inside it.

What goes where:

<p align="center"><img src="docs/what-goes-where.png" width="760" alt="Files, chat, videos and web pages go encrypted and directly between the phone and the PC; public STUN and MQTT servers are used only to find each other"></p>

## Install

**Android 10 or newer:** download [PeerBurrow.apk](https://github.com/dharmesh-vasoya/peerburrow/releases/latest/download/PeerBurrow.apk),
open it and allow the installation from your browser.

**Windows 10 or 11 (64 bit):** download [PeerBurrow-Setup.exe](https://github.com/dharmesh-vasoya/peerburrow/releases/latest/download/PeerBurrow-Setup.exe) and open it. It installs
for you alone and needs no administrator. It is not signed with a paid certificate, so Windows may say "Windows protected your PC":
press "More info", then "Run anyway". Remove it like any other app; your keys in `.udp-punch` in your user folder stay.

**Debian 13, Ubuntu 24.04, Kali or newer:** download [peerburrow.deb](https://github.com/dharmesh-vasoya/peerburrow/releases/latest/download/peerburrow.deb), then in the folder of the download:

    sudo apt install ./peerburrow.deb

**From the source**, on Windows or any Linux with [Python](https://www.python.org/downloads/) 3.11 or newer:

    git clone https://github.com/dharmesh-vasoya/peerburrow.git
    cd peerburrow
    pip install -r requirements.txt
    python app.py

To play videos inside the window, also install [VLC](https://www.videolan.org/vlc/) (`sudo apt install vlc`). Without it they open in the browser.

`python punch.py NAME` is the same without a window. The Android app is built in `android/` with `gradlew :app:assembleRelease`,
the other downloads with `python pack/build.py windows` and `python pack/build.py linux`.

### Running all the time

- The cross of the window does not end PeerBurrow. It goes on as an icon near the clock, so your devices stay connected and can wake
  it. Click the icon to open it. "Quit" in its menu or in the window ends it. On a Linux desktop without a place for such icons, the
  cross makes the window small instead.
- Tick "Start with Windows" ("Start when I log in" on Linux) at the bottom left, and it starts by itself without a window. Untick it
  when you do not need that any more, and tick it again whenever you like. It is off until you choose it.
- Starting it a second time opens the window that is already there.

## Pair two devices

1. Press "Pair a new device" on both. Each asks two public STUN servers "what is my address?" and shows a code.
2. Copy each code to the other device (any chat will do; codes are not secret).
3. Compare the safety number on both screens and confirm. This is needed only once.

From then on, press Connect on both.

## Sharing a folder

In the apps, choose the folder before you connect. It is shared read only, and each device decides for itself.

In `punch.py`, the folder you start it in is shared. `/ls` lists the other side's files, `/get NAME` (or its number) downloads one, `/get *` all, `/mine` shows yours.
Downloads go to `received-from-<name>` in your folder and never replace a file. Hidden files and links are
left out. Your home folder, a whole drive and the key folder are refused. `/get` copies once; it does not keep folders in sync.

The link stays open until one side quits. Lost packets are sent again. After 15 seconds of silence both sides
try to reconnect for one minute, then stop. Messages wait and downloads pause meanwhile. A download that was cut
off, even by closing the program, continues where it stopped after the next connection.

In `punch.py`, `/code CODE` takes a newer code of the other device if its address changed or it was restarted.
The apps do this by themselves.

## Photos and videos

If the shared folder has photos or videos, the other app shows them in the tab "Media" like the gallery of a phone:
newest first, under their dates. It opens by itself when at least half of the files are photos or videos.

| | Phone | Window |
|---|---|---|
| Only photos, only videos, or one folder as an album | the buttons on top | the list on top |
| Larger or smaller pictures; the smallest are grouped by month | pinch | + and −, or Ctrl and the mouse wheel |
| Next photo | swipe, or tap the strip below | arrow keys |
| Look closer | pinch or double tap | mouse wheel or double click, then drag |
| Only the photo | tap it | F11 |
| Back | pull it down | Esc |

"Download original" fetches the file itself. The dates are those of the files, which can differ from the day a photo was taken.

- The sharing device makes the previews. Details inside a photo, such as the place, do not go along (they do when the original is downloaded).
- Previews are kept only in memory, and only what is on the screen is fetched.
- On Windows and Linux this needs Pillow (`pip install pillow`, `sudo apt install python3-pil`). There HEIC photos and
  videos have no preview when the computer shares them; Android makes them for those too.
- Both devices need version 1.2 or newer.

Videos play while they arrive, and you can jump to any place. The phone and the window play them in the tab "Media". The window
uses VLC for that, which plays nearly every kind; space pauses, the arrows jump 10 seconds, F11 fills the screen. "Play in browser" works without VLC,
but only for MP4, WebM and what else the browser knows. Both devices need version 1.3 or newer.

## Connecting again, and remote wake (apps only)

Paired devices need no codes any more. Press Connect on both. They find each other through three free public MQTT
servers, all used at once, so one that works is enough. The apps use these servers only while connecting, or while
remote wake is on.

Remote wake connects to a device while nobody is there. It is off until its owner does both:
1. sets a wake password (and the folder to share then), and
2. allows the other device, one by one.

The caller presses Connect, then "Wake it", and types that password. It can be
remembered if you tick the box: then Connect alone is enough. "Delete the saved wake password" or forgetting the device undoes it. Five wrong passwords from a device block it for 15 minutes. The app has to be
running on the sleeping device; it cannot switch on a computer that is off. Clocks may differ by up to 5 minutes.

## Web servers over the link (apps only)

A device can let a paired device open a web server that already runs on it, in the other device's normal browser.
Nothing is opened to the local network or the internet.

1. Windows or Linux: "Our web servers", add a name and the port, such as 80 or 443, and tick the device that may use it,
   or "All paired devices", which includes devices you pair later. Devices you never paired cannot use it.
2. Connect. On the other device open the tab "Web" and press Open.

The address is like `http://linux-pc.localhost:8080/` (port 80) or `https://linux-pc.localhost:8443/` (port 443), or another
free port if that one is taken. It works only on that device and only while connected. Good to know:

- For port 443 the browser warns, because the certificate is made for another name. The link is encrypted either way.
- A web server sees such a visitor as somebody on its own computer. If it gives those extra rights, the other device gets them.
- While connected, every program on the visiting device can use the opened address, not only the browser.
- The Android app can open web servers, but not offer one.

## Versions

All apps share one number, in `version.py`. The window and the phone show it, and say so when the two devices differ, or when
the window is still running an older version than the files on the disk. Raise the number before building a new APK.

Options: `--version`, `--no-lan` internet path only, `--no-stun` local network only, `--forget` drop a saved key.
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
| Reading a saved wake password from the disk | Only a key made from it is saved, once it has worked, encrypted by the system: Windows account (DPAPI), Android key store, or the Linux keyring. Without a keyring it is not saved |
| Guessing the wake password | Only paired and allowed devices may try, five times; it is never sent, and stored only as a slow hash |
| Stranger tries a web server open to "all" | "All" means paired devices only; a forgotten device loses it at once |
| Peer tries other ports or computers through us | It can name only a port we offered to it; we connect only to our own computer; everything else is refused and logged |
| Others on the visitor's network use the tunnel | It listens on 127.0.0.1 only |
| Peer floods the tunnel | At most 64 connections, with a limit on what each keeps in memory |
| A picture made to do harm | Previews are made anew by the sharing side; the other side takes only a JPEG of at most 1600 x 1600 and 3 MB |
| Another program or web page wants the video | The player's address works only on the same device, carries a random key, and ends with the connection |
| Peer sends something else as a video | The browser gets it as a video only, never as a page |
| Peer sends a playlist named as a video, to make VLC open other addresses | VLC gets only the bytes of that one file, never an address, and reads them only as the kind its name says |
| Peer asks for endless previews | Only listed photos, one at a time, 32 waiting at most |
| Peer sends a file named `../../x` | Unsafe names are refused; nothing is overwritten |

## What it does not do

- It cannot hide that the two addresses talk, or when and how much. STUN servers, MQTT servers and
  anyone who gets a code see your addresses. The MQTT servers can also see that two addresses use the same topic.
- Someone who controls the network can still block the link.
- A program running as you, or a person at your unlocked device, can use a saved wake password as you can.
- Anyone who can read `~/.udp-punch/identity.key` can pretend to be that device, and can read its MQTT notes, also old
  recorded ones. These hold addresses, not files or messages. From them they could also try to guess a weak wake password.
- Videos are decoded by VLC, the browser or Android. A fault in those could be used by a harmful video from a paired device, so keep them
  up to date. VLC has no sandbox; for a video you do not trust, "Play in browser" is the safer way.
- If both routers are "symmetric" (much mobile data and some office networks), a direct link is not possible without a relay server.
- IPv4 only.
- It is a young project and has had no outside security review.

## Questions

**Is it free?** Yes, free to use, change and share.

**Do I need a server, a VPN or port forwarding?** No. It uses free public STUN and MQTT servers only to find the other device. Your files,
messages and videos do not go through them.

**Does it work over mobile data?** Often. It depends on the mobile network: if both sides are behind "symmetric" NAT, no direct link is possible.

**Can two PCs or two phones connect?** Yes, any two devices that run PeerBurrow.

**Where are the keys?** In `~/.udp-punch` on a computer (the first name of this project) and in the private storage of the app on Android.

Found a problem? [Open an issue](https://github.com/dharmesh-vasoya/peerburrow/issues). Please leave out your codes and addresses.
