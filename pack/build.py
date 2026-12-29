"""Builds the downloads for computers into dist/.

    python pack/build.py windows    PeerBurrow-Setup.exe (on Windows, with PyInstaller and Inno Setup 6)
    python pack/build.py linux      peerburrow.deb       (anywhere)
"""
import gzip
import io
import os
import pathlib
import subprocess
import sys
import tarfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from version import VERSION  # noqa: E402

BUILD, DIST = ROOT / "build", ROOT / "dist"
PAGE = "https://github.com/dharmesh-vasoya/peerburrow"


def windows():
    from PIL import Image
    icon = BUILD / "peerburrow.ico"
    Image.open(ROOT / "icon.png").save(icon, sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)])
    numbers = tuple(int(n) for n in (VERSION + ".0.0.0").split(".")[:4])
    words = "".join(f"StringStruct({name!r}, {text!r}), " for name, text in (
        ("CompanyName", "PeerBurrow"), ("FileDescription", "PeerBurrow"), ("ProductName", "PeerBurrow"),
        ("FileVersion", VERSION), ("ProductVersion", VERSION), ("LegalCopyright", "MIT licence")))
    (BUILD / "version.txt").write_text(
        f"VSVersionInfo(ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}), kids=[StringFileInfo(["
        f"StringTable('040904B0', [{words}])]), VarFileInfo([VarStruct('Translation', [1033, 1200])])])", "utf-8")
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--log-level", "WARN",
                    "--windowed", "--name", "PeerBurrow", "--icon", str(icon),
                    "--version-file", str(BUILD / "version.txt"), "--add-data", f"{ROOT / 'icon.png'}{os.pathsep}.",
                    "--distpath", str(DIST), "--workpath", str(BUILD), "--specpath", str(BUILD),
                    str(ROOT / "app.py")], check=True, cwd=ROOT)
    places = [pathlib.Path(os.environ[name]) / part / "Inno Setup 6" / "ISCC.exe" for name, part in (
        ("LOCALAPPDATA", "Programs"), ("ProgramFiles(x86)", ""), ("ProgramFiles", ""))]
    compiler = next((place for place in places if place.exists()), None)
    if not compiler:
        sys.exit("Inno Setup 6 is missing: winget install JRSoftware.InnoSetup")
    subprocess.run([str(compiler), "/Q", f"/DVersion={VERSION}", str(ROOT / "pack" / "setup.iss")], check=True)
    return DIST / "PeerBurrow-Setup.exe"


def linux():
    """A Debian package is an "ar" file with two archives in it. The Python parts
    come from the system, which keeps them up to date."""
    share = "usr/share/peerburrow/"
    modules = [path for path in sorted(ROOT.glob("*.py")) if not path.name.startswith("test_")]
    files = {share + path.name: path.read_bytes().replace(b"\r\n", b"\n") for path in modules}
    files[share + "icon.png"] = files["usr/share/icons/hicolor/256x256/apps/peerburrow.png"] = \
        (ROOT / "icon.png").read_bytes()
    files["usr/share/doc/peerburrow/copyright"] = (ROOT / "LICENSE").read_bytes().replace(b"\r\n", b"\n")
    # -I: nothing from the folder it is started in, or from the user's settings, is run as a part of it
    files["usr/bin/peerburrow"] = (b"#!/usr/bin/python3 -I\nimport sys\nsys.path.insert(0, '/usr/share/peerburrow')\n"
                                   b"sys.dont_write_bytecode = True\nfrom app import main\nmain()\n")
    files["usr/share/applications/peerburrow.desktop"] = (
        b"[Desktop Entry]\nType=Application\nName=PeerBurrow\nComment=Share files, photos and videos between your "
        b"devices, encrypted\nExec=/usr/bin/peerburrow\nIcon=peerburrow\nCategories=Network;FileTransfer;\n"
        b"StartupWMClass=PeerBurrow\n")
    control = f"""Package: peerburrow
Version: {VERSION}
Section: net
Priority: optional
Architecture: all
Depends: python3 (>= 3.11), python3-tk, python3-cryptography (>= 41), python3-pil, python3-pystray, libsecret-tools
Recommends: vlc
Maintainer: PeerBurrow <noreply@github.com>
Installed-Size: {sum(map(len, files.values())) // 1024 + 1}
Homepage: {PAGE}
Description: Encrypted peer-to-peer sharing between your own devices
 Files, photos, videos, chat and web servers, directly between Linux, Windows
 and Android through UDP hole punching. No account and no server of your own.
"""
    parts = [("debian-binary", b"2.0\n"), ("control.tar.gz", pack({"control": control.encode()})),
             ("data.tar.gz", pack(files))]
    target = DIST / "peerburrow.deb"
    with open(target, "wb") as out:
        out.write(b"!<arch>\n")
        for name, data in parts:
            out.write(f"{name:<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(data):<10}`\n".encode())
            out.write(data + b"\n" * (len(data) % 2))
    return target


def pack(files):
    out = io.BytesIO()
    folders = sorted({str(parent) for name in files for parent in pathlib.PurePosixPath(name).parents} - {"."})
    with tarfile.open(fileobj=out, mode="w", format=tarfile.GNU_FORMAT) as tar:
        for name in [".", *folders, *sorted(files)]:
            entry = tarfile.TarInfo("./" if name == "." else "./" + name)
            entry.uname = entry.gname = "root"
            if name in files:
                entry.size, entry.mode = len(files[name]), 0o755 if name.startswith("usr/bin/") else 0o644
            else:
                entry.type, entry.mode = tarfile.DIRTYPE, 0o755
            tar.addfile(entry, io.BytesIO(files.get(name, b"")))
    return gzip.compress(out.getvalue(), mtime=0)


if __name__ == "__main__":
    work = {"windows": windows, "linux": linux}.get(sys.argv[1] if len(sys.argv) == 2 else "")
    if not work:
        sys.exit(__doc__)
    BUILD.mkdir(exist_ok=True)
    DIST.mkdir(exist_ok=True)
    made = work()
    print(f"{made} ({made.stat().st_size / 1e6:.1f} MB)")
