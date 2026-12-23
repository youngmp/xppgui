#!/usr/bin/env python3
"""
Assemble self-contained XPPGUI applications without needing the target OS:

    python packaging/build_bundle.py --target macos     # dist/XPPGUI-macOS-universal.zip  (XPPGUI.app)
    python packaging/build_bundle.py --target windows   # dist/XPPGUI-Windows-x64.zip      (XPPGUI\\XPPGUI.exe)
    python packaging/build_bundle.py --target linux     # dist/XPPGUI-Linux-x86_64.tar.xz

Each bundle holds
  * the XPP core (libxppcore), compiled by core/build_core.py with zig for
    the target -- for macOS once per architecture and merged into one
    universal (arm64 + x86_64) Mach-O;
  * a standalone CPython 3.12 runtime (python-build-standalone); for macOS
    the arm64 and x86_64 runtimes are merged file by file into universal
    binaries;
  * PySide6 (Qt 6) from its official wheels (universal2 on macOS), trimmed
    to the Qt modules the GUI uses;
  * the xppgui package, XPP's help pages and example .ode files;
  * a small native launcher (packaging/launcher.c, built with zig; for
    macOS a universal binary) that starts the bundled Python on xppgui.

Downloads are cached in build/downloads.  Requirements on the build
machine: Python 3 with `pip install ziglang`.  The macOS executables are
ad-hoc signed per architecture by zig's linker; see README for running an
unsigned app on macOS.
"""
import argparse
import os
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")
DL = os.path.join(BUILD, "downloads")
DIST = os.path.join(ROOT, "dist")

PY_TAG = "20241016"
PY_VER = "3.12.7"
PY_SHORT = "3.12"
PBS = "https://github.com/astral-sh/python-build-standalone/releases/download/%s/" % PY_TAG
PYSIDE = "6.7.3"           # last release with macOS 11+ universal2 wheels

sys.path[:0] = [ROOT, os.path.join(ROOT, "core")]
from build_core import upstream_version  # noqa: E402
from xppgui import __version__ as APP_VERSION  # noqa: E402

TITLE = "XPPGUI %s (XPPAUT %s)" % (APP_VERSION, ".".join(upstream_version()))

PBS_TRIPLES = {"linux": ["x86_64-unknown-linux-gnu"],
               "windows": ["x86_64-pc-windows-msvc"],
               "macos": ["aarch64-apple-darwin", "x86_64-apple-darwin"]}
WHEEL_PLATFORM = {"linux": "manylinux_2_28_x86_64", "windows": "win_amd64",
                  "macos": "macosx_11_0_universal2"}
ZIG_TARGETS = {"linux": ["x86_64-linux-gnu"], "windows": ["x86_64-windows-gnu"],
               "macos": ["aarch64-macos", "x86_64-macos"]}

# Qt pieces the GUI does not use
QT_DROP = ["Qml", "Quick", "QuickControls2", "QuickControls2Impl", "QuickDialogs2",
           "QuickDialogs2QuickImpl", "QuickDialogs2Utils", "QuickLayouts", "QuickTemplates2",
           "QuickTest", "QuickWidgets", "QuickParticles", "QuickShapes", "QmlModels",
           "QmlWorkerScript", "QmlCompiler", "QmlCore", "QmlLocalStorage", "QmlXmlListModel",
           "QmlMeta", "QuickEffects", "Pdf", "PdfQuick", "PdfWidgets", "Designer",
           "DesignerComponents", "Help", "UiTools", "UiPlugin", "Sql", "Test", "Concurrent",
           "OpenGL", "OpenGLWidgets", "ShaderTools", "LabsAnimation", "LabsFolderListModel",
           "LabsQmlModels", "LabsSettings", "LabsSharedImage", "LabsWavefrontMesh",
           "VirtualKeyboard", "Xml", "StateMachine", "StateMachineQml", "RemoteObjects",
           "Scxml", "ScxmlQml", "Sensors", "SensorsQuick", "SerialPort", "WebChannel",
           "WebSockets", "Positioning", "PositioningQuick", "Location", "Bluetooth", "Nfc",
           "SpatialAudio", "TextToSpeech", "Charts", "DataVisualization", "Graphs",
           "Multimedia", "MultimediaWidgets", "NetworkAuth", "Quick3D", "WebEngineCore",
           # not used by the GUI (QtCore, QtGui and QtWidgets are all it needs)
           "Network", "PrintSupport", "Svg", "SvgWidgets", "Xml"]
# QtDBus: QtGui links it on Linux and macOS; unused on Windows
QT_DROP_WINDOWS = ["DBus"]
QT_KEEP_PLUGINS = {"platforms", "platformthemes", "platforminputcontexts", "xcbglintegrations",
                   "wayland-decoration-client", "wayland-graphics-integration-client",
                   "wayland-shell-integration", "egldeviceintegrations"}
# within platforms/: the native one, plus offscreen for XPPGUI --selftest
QT_PLATFORM_PLUGINS = ("qwindows", "qcocoa", "qxcb", "qwayland", "qoffscreen")
PY_DROP = ["idlelib", "tkinter", "turtledemo", "test", "ensurepip", "lib2to3", "pydoc_data",
           "unittest/test", "distutils/tests", "sqlite3/test", "ctypes/test", "tcl8.6", "tk8.6",
           "tcl8", "itcl4.2.4", "thread2.8.9", "Tix8.4.3",
           # standard-library packages XPP never imports (checked with
           # python -X importtime over the self-test)
           "asyncio", "email", "http", "xml", "xmlrpc", "multiprocessing", "sqlite3",
           "unittest", "curses", "dbm", "wsgiref", "html", "venv", "zoneinfo", "tomllib",
           "msilib", "config-3.12-darwin", "config-3.12-x86_64-linux-gnu", "pydoc.py",
           "turtle.py", "doctest.py", "mailbox.py", "smtplib.py", "imaplib.py", "ftplib.py",
           "poplib.py", "ssl.py", "_pydecimal.py", "decimal.py", "pickletools.py",
           "_pyrepl", "lib-dynload/_ssl", "lib-dynload/_sqlite3", "lib-dynload/_decimal",
           "lib-dynload/_hashlib", "lib-dynload/_elementtree", "lib-dynload/pyexpat",
           "lib-dynload/_asyncio", "lib-dynload/_multiprocessing", "lib-dynload/_curses",
           "lib-dynload/_dbm", "lib-dynload/_gdbm", "lib-dynload/_tkinter"]
# Windows extension modules (runtime/DLLs) the app never loads
PY_DROP_DLLS = ["_ssl.pyd", "libssl-3-x64.dll", "libcrypto-3-x64.dll", "_hashlib.pyd",
                "_sqlite3.pyd", "sqlite3.dll", "_decimal.pyd", "_elementtree.pyd", "pyexpat.pyd",
                "_asyncio.pyd", "_overlapped.pyd", "_multiprocessing.pyd", "_msi.pyd",
                "_uuid.pyd", "winsound.pyd", "_wmi.pyd", "_zoneinfo.pyd", "_tkinter.pyd",
                "tcl86t.dll", "tk86t.dll", "libffi-8.dll.bak"]


def log(*a):
    print(*a, flush=True)


def fetch(url, name=None):
    os.makedirs(DL, exist_ok=True)
    path = os.path.join(DL, name or url.rsplit("/", 1)[1])
    if not os.path.exists(path):
        log("download", url)
        tmp = path + ".part"
        with urllib.request.urlopen(url) as r, open(tmp, "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(tmp, path)
    return path


def wheels(target):
    d = os.path.join(DL, "wheels-" + target)
    os.makedirs(d, exist_ok=True)
    have = [f for f in os.listdir(d) if f.endswith(".whl")]
    if len(have) < 2:
        subprocess.check_call([sys.executable, "-m", "pip", "download", "--no-deps",
                               "--only-binary=:all:", "--python-version", PY_SHORT,
                               "--platform", WHEEL_PLATFORM[target], "-d", d,
                               "PySide6-Essentials==" + PYSIDE, "shiboken6==" + PYSIDE])
    return [os.path.join(d, f) for f in os.listdir(d) if f.endswith(".whl")]


# ---- Mach-O universal merging (what `lipo -create` does) -------------------
MH_MAGIC_64 = 0xFEEDFACF
FAT_MAGIC = 0xCAFEBABE


def is_thin_macho(b):
    return len(b) >= 32 and struct.unpack("<I", b[:4])[0] == MH_MAGIC_64


def lipo(slices):
    """Merge thin 64-bit Mach-O images into one fat image."""
    align = 14  # 16 KiB, valid for both arm64 and x86_64
    hdr = struct.pack(">II", FAT_MAGIC, len(slices))
    offset = 1 << align
    archs, body = [], []
    for s in slices:
        cpu, sub = struct.unpack("<ii", s[4:12])
        offset = (offset + (1 << align) - 1) & ~((1 << align) - 1)
        archs.append(struct.pack(">iiIII", cpu, sub & 0x00FFFFFF, offset, len(s), align))
        body.append((offset, s))
        offset += len(s)
    out = bytearray(offset)
    head = hdr + b"".join(archs)
    out[:len(head)] = head
    for off, s in body:
        out[off:off + len(s)] = s
    return bytes(out)


def merge_trees(a, b, dest):
    """Copy tree a to dest; any Mach-O file present in both trees becomes a
    universal binary.  Files only in b are copied too."""
    for root, dirs, files in os.walk(a):
        rel = os.path.relpath(root, a)
        os.makedirs(os.path.join(dest, rel), exist_ok=True)
        for name in dirs + files:
            src = os.path.join(root, name)
            if os.path.islink(src):
                dst = os.path.join(dest, rel, name)
                if not os.path.lexists(dst):
                    os.symlink(os.readlink(src), dst)
        for name in files:
            src = os.path.join(root, name)
            if os.path.islink(src):
                continue
            dst = os.path.join(dest, rel, name)
            other = os.path.join(b, rel, name)
            data = open(src, "rb").read()
            if is_thin_macho(data) and os.path.isfile(other):
                od = open(other, "rb").read()
                if is_thin_macho(od) and od[4:8] != data[4:8]:
                    data = lipo([data, od])
            open(dst, "wb").write(data)
            shutil.copymode(src, dst)
    for root, dirs, files in os.walk(b):
        rel = os.path.relpath(root, b)
        for name in files:
            dst = os.path.join(dest, rel, name)
            if not os.path.lexists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                src = os.path.join(root, name)
                if os.path.islink(src):
                    os.symlink(os.readlink(src), dst)
                else:
                    shutil.copy2(src, dst)


# ---- steps --------------------------------------------------------------
def extract_python(triple, dest):
    f = fetch(PBS + "cpython-%s+%s-%s-install_only_stripped.tar.gz" % (PY_VER, PY_TAG, triple))
    tmp = dest + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    with tarfile.open(f) as t:
        t.extractall(tmp, filter="tar") if sys.version_info >= (3, 12) else t.extractall(tmp)
    shutil.rmtree(dest, ignore_errors=True)
    os.replace(os.path.join(tmp, "python"), dest)
    shutil.rmtree(tmp)


def prune_python(rt, target):
    lib = os.path.join(rt, "Lib") if target == "windows" else os.path.join(rt, "lib", "python" + PY_SHORT)
    for d in PY_DROP:
        for base in (lib, os.path.join(rt, "lib"), os.path.join(rt, "tcl")):
            shutil.rmtree(os.path.join(base, d), ignore_errors=True)
    for name in PY_DROP_DLLS:
        p = os.path.join(rt, "DLLs", name)
        if os.path.exists(p):
            os.remove(p)
    for d in (os.path.join(lib, "lib-dynload"),):
        if os.path.isdir(d):
            for f in os.listdir(d):
                if any(f.startswith(x.split("/")[1] + ".") for x in PY_DROP if x.startswith("lib-dynload/")):
                    os.remove(os.path.join(d, f))
    # the bundled launcher loads libpython directly; the executables in
    # bin/ are not used
    if target != "windows":
        shutil.rmtree(os.path.join(rt, "bin"), ignore_errors=True)
    for f in ("python.exe", "pythonw.exe"):
        pass   # tiny, and handy for debugging on Windows
    for d in PY_DROP:
        p = os.path.join(lib, d)
        if os.path.isfile(p):
            os.remove(p)
    shutil.rmtree(os.path.join(rt, "tcl"), ignore_errors=True)
    shutil.rmtree(os.path.join(rt, "include"), ignore_errors=True)
    shutil.rmtree(os.path.join(rt, "share"), ignore_errors=True)
    for root, dirs, files in os.walk(lib):
        for f in files:
            if f.startswith("_tkinter") or f.startswith("libtcl") or f.startswith("libtk"):
                os.remove(os.path.join(root, f))
    for p in [os.path.join(rt, "lib", "libtcl8.6.dylib"), os.path.join(rt, "lib", "libtk8.6.dylib")]:
        if os.path.exists(p):
            os.remove(p)


def site_packages(rt, target):
    if target == "windows":
        return os.path.join(rt, "Lib", "site-packages")
    return os.path.join(rt, "lib", "python" + PY_SHORT, "site-packages")


def install_wheels(sp, target):
    for w in wheels(target):
        with zipfile.ZipFile(w) as z:
            for info in z.infolist():
                out = os.path.join(sp, info.filename)
                if info.is_dir():
                    continue
                os.makedirs(os.path.dirname(out), exist_ok=True)
                with z.open(info) as src, open(out, "wb") as dst:
                    shutil.copyfileobj(src, dst)
                mode = info.external_attr >> 16
                if mode & 0o111:
                    os.chmod(out, 0o755)
    prune_qt(os.path.join(sp, "PySide6"), target)


def prune_qt(ps, target=None):
    drop = set(QT_DROP) | (set(QT_DROP_WINDOWS) if target == "windows" else set())
    drop_prefix = ("Qml", "Quick", "Pdf", "Designer", "Help", "UiTools", "UiPlugin", "Sql",
                   "Test", "Concurrent", "OpenGL", "ShaderTools", "Labs", "VirtualKeyboard",
                   "JsonRpc", "LanguageServer", "ExampleIcons", "Graphs", "Charts",
                   "DataVisualization", "Multimedia", "WebEngine", "3D")

    def module_of(name):
        for pre in ("Qt6", "libQt6", "Qt"):
            if name.startswith(pre):
                rest = name[len(pre):]
                m = rest.split(".")[0]
                if m in drop or m.startswith(drop_prefix):
                    return m
                return "keep:" + m
        if name.startswith(("pyside6qml", "libpyside6qml")) or "virtualkeyboard" in name \
                or name.startswith(("qpdf", "libqpdf")):
            return "Qml"
        return None

    for root, dirs, files in os.walk(ps, topdown=True):
        for d in list(dirs):
            m = module_of(d)
            if (d.endswith(".framework") and m and not m.startswith("keep:")) or d in ("qml", "translations", "include", "resources",
                                                               "typesystems", "glue", "examples",
                                                               "scripts", "metatypes", "doc"):
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)
                dirs.remove(d)
            elif d.endswith(".app"):
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)
                dirs.remove(d)
        for f in files:
            m = module_of(f)
            p = os.path.join(root, f)
            if (m and not m.startswith("keep:")) or f.endswith((".exe", ".pyi", ".lib")) \
                    or f == "opengl32sw.dll":
                os.remove(p)
    plug = None
    for cand in (os.path.join(ps, "Qt", "plugins"), os.path.join(ps, "plugins")):
        if os.path.isdir(cand):
            plug = cand
    if plug:
        for d in os.listdir(plug):
            if d not in QT_KEEP_PLUGINS:
                shutil.rmtree(os.path.join(plug, d), ignore_errors=True)
        pl = os.path.join(plug, "platforms")
        if os.path.isdir(pl):
            for f in os.listdir(pl):
                base = f.split(".")[0].replace("lib", "", 1) if f.startswith("lib") else f.split(".")[0]
                if not base.startswith(QT_PLATFORM_PLUGINS):
                    os.remove(os.path.join(pl, f))
    for d in ("Qt/libexec", "Qt/bin"):
        p = os.path.join(ps, d)
        if os.path.isdir(p) and not any(x.startswith("Qt6") for x in os.listdir(p)):
            shutil.rmtree(p, ignore_errors=True)
    for f in os.listdir(ps):
        if f in ("designer", "assistant", "linguist", "lrelease", "lupdate", "uic", "rcc",
                 "qmllint", "qmlls", "qmlformat", "qmlimportscanner", "qmltyperegistrar",
                 "qmlcachegen", "balsam", "balsamui", "qsb", "svgtoqml"):
            p = os.path.join(ps, f)
            if os.path.isfile(p):
                os.remove(p)


def build_core(target):
    outs = []
    for zt in ZIG_TARGETS[target]:
        name = {"windows": "xppcore.dll", "macos": "libxppcore.dylib"}.get(target, "libxppcore.so")
        out = os.path.join(BUILD, "core-" + zt, name)
        log("build core", zt)
        subprocess.check_call([sys.executable, os.path.join(ROOT, "core", "build_core.py"),
                               "--target", "macos" if target == "macos" else target,
                               "--cc", "%s -m ziglang cc -target %s" % (sys.executable, zt),
                               "--out", out])
        outs.append(out)
    if target == "macos":
        uni = os.path.join(BUILD, "core-universal", "libxppcore.dylib")
        os.makedirs(os.path.dirname(uni), exist_ok=True)
        open(uni, "wb").write(lipo([open(p, "rb").read() for p in outs]))
        return uni
    return outs[0]


def build_launcher(target, dest):
    src = os.path.join(HERE, "launcher.c")
    zig = [sys.executable, "-m", "ziglang", "cc", "-O2"]
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if target == "windows":
        ico = os.path.join(HERE, "xppgui.ico")
        if not os.path.exists(ico):
            make_ico(ico)
        subprocess.check_call(zig + ["-target", "x86_64-windows-gnu", "-municode", src,
                                     os.path.join(HERE, "xppgui.rc"), "-o", dest,
                                     "-lshell32", "-luser32", "-Wl,--subsystem,windows"],
                              cwd=HERE)
        pdb = os.path.splitext(dest)[0] + ".pdb"
        if os.path.exists(pdb):
            os.remove(pdb)
    elif target == "macos":
        parts = []
        for zt in ZIG_TARGETS["macos"]:
            out = os.path.join(BUILD, "launcher-" + zt)
            subprocess.check_call(zig + ["-target", zt, src, "-o", out])
            parts.append(open(out, "rb").read())
        open(dest, "wb").write(lipo(parts))
        os.chmod(dest, 0o755)
    else:
        subprocess.check_call(zig + ["-target", "x86_64-linux-gnu", src, "-o", dest, "-ldl"])


def install_app(sp, target, corelib):
    pkg = os.path.join(sp, "xppgui")
    shutil.rmtree(pkg, ignore_errors=True)
    shutil.copytree(os.path.join(ROOT, "xppgui"), pkg,
                    ignore=shutil.ignore_patterns("__pycache__", "lib", "data", "*.pyc"))
    os.makedirs(os.path.join(pkg, "lib"))
    shutil.copy(corelib, os.path.join(pkg, "lib"))
    up = os.path.join(ROOT, "upstream", "xppaut")
    data = os.path.join(pkg, "data")
    shutil.copytree(os.path.join(up, "help"), os.path.join(data, "help"))
    os.makedirs(os.path.join(data, "ode"))
    for f in os.listdir(os.path.join(up, "ode")):
        if f.endswith((".ode", ".ani", ".tab", ".set", ".dat")):
            shutil.copy(os.path.join(up, "ode", f), os.path.join(data, "ode"))
    for f in ("xpp_doc.pdf", "xpp_sum.pdf"):
        if os.path.exists(os.path.join(up, f)):
            shutil.copy(os.path.join(up, f), data)


def compile_pyc(sp, rt_lib):
    """Byte-compile with a host CPython 3.12 so first start is fast and
    read-only installs (e.g. /Applications) need no cache writes."""
    host = os.path.join(BUILD, "host-python")
    if not os.path.exists(os.path.join(host, "bin", "python3")):
        if sys.platform.startswith("linux"):
            extract_python("x86_64-unknown-linux-gnu", host)
        elif sys.platform == "darwin":
            extract_python("aarch64-apple-darwin" if os.uname().machine == "arm64" else
                           "x86_64-apple-darwin", host)
        else:
            return
    py = os.path.join(host, "bin", "python3")
    # -b writes foo.pyc beside foo.py; the sources are then dropped (the
    # runtime loads the .pyc directly), halving the library's size
    subprocess.call([py, "-m", "compileall", "-b", "-q", "-j", "0", "-x", r"(test|tests)[/\\]",
                     rt_lib], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for root, dirs, files in os.walk(rt_lib):
        if "__pycache__" in dirs:
            shutil.rmtree(os.path.join(root, "__pycache__"))
            dirs.remove("__pycache__")
        for f in files:
            if f.endswith(".py") and os.path.exists(os.path.join(root, f + "c")):
                os.remove(os.path.join(root, f))


def make_icns(path):
    """Render the app icon (theme.app_icon) into an .icns file."""
    code = r'''
import os, sys, struct
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, %r)
from PySide6.QtGui import QGuiApplication
from PySide6.QtCore import QBuffer, QIODevice, QSize
app = QGuiApplication([])
from xppgui.theme import app_icon
ic = app_icon()
chunks = b""
for tag, px in ((b"ic07", 128), (b"ic08", 256), (b"ic09", 512), (b"ic10", 1024)):
    pm = ic.pixmap(QSize(px, px))
    buf = QBuffer(); buf.open(QIODevice.WriteOnly); pm.save(buf, "PNG")
    data = bytes(buf.data())
    chunks += tag + struct.pack(">I", len(data) + 8) + data
open(%r, "wb").write(b"icns" + struct.pack(">I", len(chunks) + 8) + chunks)
''' % (ROOT, path)
    subprocess.check_call([sys.executable, "-c", code])


def make_ico(path):
    code = r'''
import os, sys, struct
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, %r)
from PySide6.QtGui import QGuiApplication
from PySide6.QtCore import QBuffer, QIODevice, QSize
app = QGuiApplication([])
from xppgui.theme import app_icon
ic = app_icon(); imgs = []
for px in (16, 32, 48, 256):
    buf = QBuffer(); buf.open(QIODevice.WriteOnly); ic.pixmap(QSize(px, px)).save(buf, "PNG")
    imgs.append((px, bytes(buf.data())))
head = struct.pack("<HHH", 0, 1, len(imgs)); off = 6 + 16 * len(imgs); ent = b""; body = b""
for px, d in imgs:
    ent += struct.pack("<BBBBHHII", px %% 256, px %% 256, 0, 0, 1, 32, len(d), off + len(body)); body += d
open(%r, "wb").write(head + ent + body)
''' % (ROOT, path)
    subprocess.check_call([sys.executable, "-c", code])


INFO_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>XPPGUI</string>
  <key>CFBundleDisplayName</key><string>XPPGUI</string>
  <key>CFBundleIdentifier</key><string>io.github.youngmp.xppgui</string>
  <key>CFBundleExecutable</key><string>XPPGUI</string>
  <key>CFBundleIconFile</key><string>XPPGUI.icns</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>{v}</string>
  <key>CFBundleVersion</key><string>{v}</string>
  <key>LSMinimumSystemVersion</key><string>11.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSPrincipalClass</key><string>NSApplication</string>
  <key>LSArchitecturePriority</key><array><string>arm64</string><string>x86_64</string></array>
  <key>CFBundleDocumentTypes</key><array><dict>
    <key>CFBundleTypeName</key><string>XPPAUT ODE file</string>
    <key>CFBundleTypeRole</key><string>Editor</string>
    <key>CFBundleTypeExtensions</key><array><string>ode</string></array>
    <key>LSHandlerRank</key><string>Owner</string>
  </dict></array>
</dict></plist>
"""


def zip_tree(base, top, out):
    """Zip `top` (a directory inside base) keeping symlinks and modes."""
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for root, dirs, files in os.walk(os.path.join(base, top)):
            for name in sorted(dirs) + sorted(files):
                p = os.path.join(root, name)
                arc = os.path.relpath(p, base).replace(os.sep, "/")
                st = os.lstat(p)
                if os.path.islink(p):
                    zi = zipfile.ZipInfo(arc)
                    zi.create_system = 3
                    zi.external_attr = (stat.S_IFLNK | 0o755) << 16
                    z.writestr(zi, os.readlink(p))
                elif os.path.isdir(p):
                    zi = zipfile.ZipInfo(arc + "/")
                    zi.create_system = 3
                    zi.external_attr = (stat.S_IFDIR | 0o755) << 16 | 0x10
                    z.writestr(zi, b"")
                else:
                    zi = zipfile.ZipInfo.from_file(p, arc)
                    zi.create_system = 3
                    zi.external_attr = (st.st_mode & 0xFFFF) << 16
                    zi.compress_type = zipfile.ZIP_DEFLATED
                    with open(p, "rb") as f:
                        z.writestr(zi, f.read(), compresslevel=9)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", required=True, choices=["macos", "windows", "linux"])
    ap.add_argument("--no-archive", action="store_true")
    ap.add_argument("--title", action="version", version=TITLE, help="print the release title")
    a = ap.parse_args()
    t = a.target
    stage = os.path.join(BUILD, "bundle-" + t)
    shutil.rmtree(stage, ignore_errors=True)
    os.makedirs(stage)

    if t == "macos":
        app = os.path.join(stage, "XPPGUI.app")
        contents = os.path.join(app, "Contents")
        rt = os.path.join(contents, "Resources", "python")
        arm, x86 = os.path.join(BUILD, "py-arm64"), os.path.join(BUILD, "py-x86_64")
        extract_python(PBS_TRIPLES["macos"][0], arm)
        extract_python(PBS_TRIPLES["macos"][1], x86)
        prune_python(arm, t)
        prune_python(x86, t)
        log("merge arm64 + x86_64 runtimes")
        merge_trees(arm, x86, rt)
        launcher = os.path.join(contents, "MacOS", "XPPGUI")
        top = "XPPGUI.app"
        archive = os.path.join(DIST, "XPPGUI-macOS-universal.zip")
    elif t == "windows":
        top = "XPPGUI"
        rt = os.path.join(stage, top, "runtime")
        extract_python(PBS_TRIPLES[t][0], rt)
        prune_python(rt, t)
        launcher = os.path.join(stage, top, "XPPGUI.exe")
        archive = os.path.join(DIST, "XPPGUI-Windows-x64.zip")
    else:
        top = "XPPGUI"
        rt = os.path.join(stage, top, "runtime")
        extract_python(PBS_TRIPLES[t][0], rt)
        prune_python(rt, t)
        launcher = os.path.join(stage, top, "XPPGUI")
        archive = os.path.join(DIST, "XPPGUI-Linux-x86_64.tar.xz")

    sp = site_packages(rt, t)
    log("install PySide6", PYSIDE)
    install_wheels(sp, t)
    corelib = build_core(t)
    install_app(sp, t, corelib)
    build_launcher(t, launcher)
    compile_pyc(sp, os.path.dirname(sp))
    if t == "linux" and shutil.which("strip"):
        # python-build-standalone's Linux libpython keeps ~14 MB of symbols
        for root, dirs, files in os.walk(rt):
            for f in files:
                p = os.path.join(root, f)
                if (".so" in f) and not os.path.islink(p) and open(p, "rb").read(4) == b"\x7fELF":
                    subprocess.call(["strip", "--strip-unneeded", p], stderr=subprocess.DEVNULL)

    if t == "macos":
        open(os.path.join(contents, "Info.plist"), "w").write(INFO_PLIST.format(v=APP_VERSION))
        open(os.path.join(contents, "PkgInfo"), "w").write("APPL????")
        make_icns(os.path.join(contents, "Resources", "XPPGUI.icns"))
    if t == "windows":
        with open(os.path.join(stage, top, "README.txt"), "w") as f:
            f.write("%s\r\n\r\nRun XPPGUI.exe. Keep the runtime folder next to it.\r\n"
                    "Example models are in runtime\\Lib\\site-packages\\xppgui\\data\\ode.\r\n" % TITLE)

    if a.no_archive:
        log("staged in", stage)
        return
    os.makedirs(DIST, exist_ok=True)
    if archive.endswith(".zip"):
        zip_tree(stage, top, archive)
    else:
        with tarfile.open(archive, "w:xz", preset=9) as tf:
            tf.add(os.path.join(stage, top), top)
    log("wrote", archive, "(%.1f MB)" % (os.path.getsize(archive) / 1e6))


if __name__ == "__main__":
    main()
