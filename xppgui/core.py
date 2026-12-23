"""
ctypes binding to the headless XPP core (libxppcore) and the XPP thread.

XPP keeps all of its state in C globals and runs its own event loop, so it
lives on one dedicated thread for the life of the process.  Everything
the GUI wants from XPP goes through this module:

* events (keys, clicks, motion, resizes) are pushed into the core's event
  queue with push_key/push_button/...; XPP's own handlers consume them;
* work items (run(fn)) execute on the XPP thread the next time XPP is idle
  in its main loop, so reading or changing XPP state never races it;
* when XPP needs an answer (a menu, a prompt, a file name) the core calls
  back into `host`, which hands the request to the `ui` object and waits
  for its reply on the XPP thread.

The display lists (what XPP drew in each window) are read from any thread
with ops(); the core locks them.
"""
import ctypes as C
import os
import queue
import sys
import threading

(XOP_LINE, XOP_POINT, XOP_RECT, XOP_FILLRECT, XOP_ARC, XOP_FILLARC, XOP_TEXT,
 XOP_FILLPOLY) = range(1, 9)

(REQ_WAIT, REQ_POPUP, REQ_STRING, REQ_SBOX, REQ_TWO, REQ_RESPOND, REQ_DIALOG,
 REQ_CHOICE, REQ_FILE, REQ_LOG, REQ_BELL, REQ_EXIT, REQ_MESSAGE, REQ_GONE,
 REQ_OPEN) = range(1, 16)

DONE_ALL, FORGET_ALL = 2, 0

# X event masks and key symbols used by the GUI
KeyPressMask, ButtonPressMask, ButtonReleaseMask = 1 << 0, 1 << 2, 1 << 3
EnterWindowMask, LeaveWindowMask, PointerMotionMask = 1 << 4, 1 << 5, 1 << 6
ButtonMotionMask = 1 << 13
ShiftMask, ControlMask = 1, 4
XK = {
    "Return": 0xFF0D, "Escape": 0xFF1B, "BackSpace": 0xFF08, "Tab": 0xFF09,
    "Delete": 0xFFFF, "Home": 0xFF50, "Left": 0xFF51, "Up": 0xFF52, "Right": 0xFF53,
    "Down": 0xFF54, "PageUp": 0xFF55, "PageDown": 0xFF56, "End": 0xFF57,
    "KP_Enter": 0xFF8D,
}


class Op(C.Structure):
    _fields_ = [("type", C.c_int), ("x", C.c_int), ("y", C.c_int), ("x2", C.c_int),
                ("y2", C.c_int), ("w", C.c_int), ("h", C.c_int), ("a1", C.c_int),
                ("a2", C.c_int), ("fg", C.c_uint), ("lw", C.c_short), ("dash", C.c_short),
                ("font", C.c_int), ("text", C.c_int), ("tlen", C.c_int)]


class WInfo(C.Structure):
    _fields_ = [("id", C.c_ulong), ("parent", C.c_ulong), ("kind", C.c_int),
                ("x", C.c_int), ("y", C.c_int), ("w", C.c_int), ("h", C.c_int),
                ("bw", C.c_int), ("bg", C.c_uint), ("border", C.c_uint),
                ("mapped", C.c_int), ("stack", C.c_int), ("mask", C.c_long),
                ("cursor", C.c_int), ("nops", C.c_int), ("nxops", C.c_int),
                ("ntxt", C.c_int), ("gen", C.c_uint), ("serial", C.c_uint),
                ("title", C.c_char * 128)]


class Req(C.Structure):
    _fields_ = [("kind", C.c_int), ("n", C.c_int), ("def_", C.c_int), ("maxchar", C.c_int),
                ("stride", C.c_int), ("valsize", C.c_int), ("win", C.c_ulong),
                ("title", C.c_char_p), ("msg", C.c_char_p), ("s1", C.c_char_p),
                ("s2", C.c_char_p), ("keys", C.c_char_p),
                ("items", C.POINTER(C.c_char_p)), ("hints", C.POINTER(C.c_char_p)),
                ("value", C.c_void_p), ("values", C.c_void_p), ("checks", C.POINTER(C.c_int)),
                ("result", C.c_int)]


class AutoLabel(C.Structure):
    """xpp_auto_label in core/auto_help.c"""
    _fields_ = [("branch", C.c_int), ("point", C.c_int), ("type", C.c_int), ("label", C.c_int),
                ("stable", C.c_int), ("par", C.c_double), ("par2", C.c_double),
                ("per", C.c_double), ("value", C.c_double)]


# point types of AUTO, as XPP names them
AUTO_TYPES = {1: "BP", 2: "LP", 3: "HB", 5: "LP", 6: "BP", 7: "PD", 8: "TR", 9: "EP",
              -4: "UZ", -9: "MX"}
AUTO_MX, AUTO_PERIOD, AUTO_STOPPED = 1, 2, 3        # outcomes of a run

HOSTFN = C.CFUNCTYPE(C.c_int, C.POINTER(Req))


# file names go to XPP's C code in the encoding its fopen() expects: the file
# system's on macOS and Linux, the ANSI code page on Windows
_PATH_ENC = "mbcs" if sys.platform == "win32" else sys.getfilesystemencoding()


def path_bytes(path):
    """A file name as XPP needs it.  Raises UnicodeEncodeError for a name
    the Windows code page cannot express."""
    return path.encode(_PATH_ENC, "strict" if sys.platform == "win32" else "surrogateescape")


def path_text(b):
    return b.decode(_PATH_ENC, "replace" if sys.platform == "win32" else "surrogateescape")


def _dec(b):
    if b is None:
        return ""
    return b.decode("latin-1") if isinstance(b, bytes) else str(b)


def lib_path():
    here = os.path.dirname(os.path.abspath(__file__))
    base = getattr(sys, "_MEIPASS", None)
    names = {"win32": "xppcore.dll", "darwin": "libxppcore.dylib"}
    name = names.get(sys.platform, "libxppcore.so")
    for d in ([os.path.join(base, "xppgui", "lib"), base] if base else []) + [os.path.join(here, "lib")]:
        p = os.path.join(d, name)
        if os.path.exists(p):
            return p
    raise FileNotFoundError("cannot find %s; run core/build_core.py" % name)


def data_path(*parts):
    """Bundled data (XPP help pages, example ODE files)."""
    base = getattr(sys, "_MEIPASS", None)
    here = os.path.dirname(os.path.abspath(__file__))
    for d in ([os.path.join(base, "xppgui", "data")] if base else []) + [
            os.path.join(here, "data"), os.path.join(os.path.dirname(here), "upstream", "xppaut")]:
        p = os.path.join(d, *parts)
        if os.path.exists(p):
            return p
    return None


class Request:
    """A question from XPP, in Python terms.  The UI fills `result` (and
    `value` / `values` / `checks` where present) and returns."""

    def __init__(self, r):
        self.raw = r
        self.kind = r.kind
        self.title = _dec(r.title)
        self.msg = _dec(r.msg)
        self.s1, self.s2 = _dec(r.s1), _dec(r.s2)
        self.keys = _dec(r.keys)
        self.n = r.n
        self.default = r.def_
        self.win = r.win
        self.items = [_dec(r.items[i]) for i in range(r.n)] if r.items and r.n else []
        self.hints = []
        if r.hints and r.n:
            try:
                self.hints = [_dec(r.hints[i]) for i in range(r.n)]
            except Exception:
                self.hints = []
        value = C.string_at(r.value) if r.value else b""
        self.value = path_text(value) if r.kind == REQ_FILE else value.decode("latin-1")
        self.values = []
        if r.values and r.n:
            for i in range(r.n):
                self.values.append(C.string_at(r.values + i * r.stride).decode("latin-1"))
        self.checks = [r.checks[i] for i in range(r.n)] if r.checks and r.n else []
        self.result = r.result

    def commit(self):
        r = self.raw
        r.result = int(self.result)
        if r.value and r.valsize:
            b = path_bytes(self.value) if r.kind == REQ_FILE else self.value.encode("latin-1", "replace")
            b = b[: r.valsize - 1] + b"\0"
            C.memmove(r.value, b, len(b))
        if r.values and r.n:
            for i, v in enumerate(self.values[: r.n]):
                b = v.encode("latin-1", "replace")[: r.stride - 1] + b"\0"
                C.memmove(r.values + i * r.stride, b, len(b))
        if r.checks and r.n:
            for i, v in enumerate(self.checks[: r.n]):
                r.checks[i] = int(v)


class HeadlessUI:
    """Default answers: what pressing Enter/Esc would do in XPP.  The GUI
    subclasses this; tests use it directly."""

    def popup(self, q): q.result = 27
    def string(self, q): q.result = 1
    def sbox(self, q): q.result = DONE_ALL
    def two(self, q): q.result = ord(q.keys[0]) if q.keys else 0
    def respond(self, q): q.result = 0
    def dialog(self, q): q.result = DONE_ALL
    def choice(self, q): q.result = DONE_ALL
    def file(self, q): q.result = 0
    def log(self, text): sys.stdout.write(text)
    def console(self, text): pass   # terminal output, when captured
    def bell(self): pass
    def message(self, text, win): pass
    def window_gone(self, win): pass
    def open_url(self, target, edit): pass
    def exited(self, code): pass
    def idle(self): pass


class Core:
    def __init__(self, ui=None, screen=(1600, 1000)):
        self.lib = C.CDLL(lib_path())
        self.ui = ui or HeadlessUI()
        self._wake = threading.Condition()
        self._work = queue.Queue()
        self.thread = None
        self.exit_code = None
        self.idle_event = threading.Event()   # set while XPP waits in its main loop
        self.busy = False
        self.waiting_input = False
        self._setup(screen)

    # -- prototypes ------------------------------------------------------
    def _setup(self, screen):
        L = self.lib
        L.xpp_set_host.argtypes = [HOSTFN]
        L.xpp_main.argtypes = [C.c_int, C.POINTER(C.c_char_p)]
        L.xpp_main.restype = C.c_int
        L.xpp_set_screen_size.argtypes = [C.c_int, C.c_int]
        L.xpp_dirty.restype = C.c_uint
        L.xpp_window_info.argtypes = [C.c_ulong, C.POINTER(WInfo)]
        L.xpp_children.argtypes = [C.c_ulong, C.POINTER(C.c_ulong), C.c_int]
        L.xpp_get_ops.argtypes = [C.c_ulong, C.c_int, C.c_int, C.POINTER(Op), C.c_int,
                                  C.c_char_p, C.c_int, C.POINTER(C.c_uint)]
        L.xpp_font_info.argtypes = [C.c_ulong] + [C.POINTER(C.c_int)] * 4
        L.xpp_push_key.argtypes = [C.c_ulong, C.c_ulong, C.c_uint]
        L.xpp_push_keys.argtypes = [C.c_ulong, C.POINTER(C.c_ulong), C.c_int]
        L.xpp_get_value.argtypes = [C.c_char_p, C.POINTER(C.c_double)]
        L.xpp_push_button.argtypes = [C.c_ulong, C.c_int, C.c_int, C.c_int, C.c_int, C.c_uint]
        L.xpp_push_motion.argtypes = [C.c_ulong, C.c_int, C.c_int, C.c_uint]
        L.xpp_push_crossing.argtypes = [C.c_ulong, C.c_int]
        L.xpp_push_configure.argtypes = [C.c_ulong, C.c_int, C.c_int]
        L.xpp_push_expose.argtypes = [C.c_ulong]
        L.xpp_push_close.argtypes = [C.c_ulong]
        L.xpp_named_window.argtypes = [C.c_char_p]
        L.xpp_named_window.restype = C.c_ulong
        L.xpp_graph_windows.argtypes = [C.POINTER(C.c_ulong), C.c_int, C.POINTER(C.c_int)]
        L.xpp_file_name.restype = C.c_char_p
        L.xpp_menu_entry.argtypes = [C.c_int, C.c_int, C.c_char_p,
                                     C.POINTER(C.c_char_p), C.POINTER(C.c_char_p)]
        L.xpp_box_name.restype = C.c_char_p
        L.xpp_box_value.restype = C.c_char_p
        L.xpp_box_set.argtypes = [C.c_int, C.c_int, C.c_char_p]
        L.xpp_slider_get.argtypes = [C.c_int, C.c_char_p] + [C.POINTER(C.c_double)] * 3
        L.xpp_slider_set.argtypes = [C.c_int, C.c_char_p, C.c_double, C.c_double, C.c_double]
        L.xpp_slider_move.argtypes = [C.c_int, C.c_double, C.c_int]
        L.xpp_eq_line.argtypes = [C.c_int, C.c_char_p, C.c_int]
        L.xpp_source_line.restype = C.c_char_p
        L.xpp_browser_info.argtypes = [C.POINTER(C.c_int)] * 4
        L.xpp_browser_colname.restype = C.c_char_p
        L.xpp_browser_column.argtypes = [C.c_int, C.c_int, C.c_int, C.POINTER(C.c_double)]
        L.xpp_name_list.argtypes = [C.c_int, C.c_int, C.POINTER(C.c_char_p)]
        L.xpp_box_commit.argtypes = [C.c_int, C.c_int, C.c_char_p]
        L.xpp_version.restype = C.c_char_p
        L.xpp_auto_set_dir.argtypes = [C.c_char_p]
        L.xpp_auto_outcome.argtypes = [C.POINTER(C.c_int)] * 2 + [C.POINTER(C.c_char_p)] * 2
        L.xpp_auto_parname.restype = C.c_char_p
        L.xpp_auto_diagnose.argtypes = [C.c_char_p, C.c_int]
        L.xpp_auto_save.argtypes = [C.c_char_p]
        L.xpp_auto_load.argtypes = [C.c_char_p]
        L.xpp_auto_labels.argtypes = [C.POINTER(AutoLabel), C.c_int]
        L.xpp_set_screen_size(*screen)
        self._hostfn = HOSTFN(self._host)
        L.xpp_set_host(self._hostfn)

    # -- life cycle ----------------------------------------------------------
    def capture_output(self):
        """Send everything XPP writes to stdout/stderr (what the original
        prints in the terminal) to ui.console().  Call before start()."""
        L = self.lib
        L.xpp_read_output.argtypes = [C.c_char_p, C.c_int]
        # Python's own output keeps going to the real terminal (if any),
        # so the console shows only what XPP prints
        # (only if there is a real terminal: a double-clicked Windows app
        # has no standard streams, and sys.stdout/stderr are None)
        saved = []
        for fd, stream in ((1, sys.stdout), (2, sys.stderr)):
            try:
                saved.append(os.dup(fd) if stream is not None else None)
            except OSError:
                saved.append(None)
        if not L.xpp_capture_output():
            for fd in saved:
                if fd is not None:
                    os.close(fd)
            return False
        for name, fd in zip(("stdout", "stderr"), saved):
            stream = None
            if fd is not None:
                try:
                    stream = open(fd, "w", buffering=1, encoding="utf-8",
                                  errors="replace", closefd=True)
                except OSError:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            setattr(sys, name, stream)
        import codecs
        dec = codecs.getincrementaldecoder("utf-8")(errors="replace")

        def reader():
            buf = C.create_string_buffer(8192)
            while True:
                n = L.xpp_read_output(buf, 8192)   # blocks, releases the GIL
                if n <= 0:
                    break
                text = dec.decode(buf.raw[:n])
                if text:
                    try:
                        self.ui.console(text)
                    except Exception:
                        pass
        threading.Thread(target=reader, name="xpp-console", daemon=True).start()
        return True

    def start(self, args):
        """Start XPP with command-line arguments (e.g. ["model.ode"])."""
        argv = [b"xppaut"] + [path_bytes(a) if isinstance(a, str) else a for a in args]
        self._argv = (C.c_char_p * (len(argv) + 1))(*argv, None)

        def run():
            code = self.lib.xpp_main(len(argv), self._argv)
            self.exit_code = code
            self.idle_event.set()
            self.ui.exited(code)

        # XPP and AUTO keep large arrays on the stack; secondary threads get
        # 512 KiB on macOS and 1 MiB on Windows by default, so ask for more.
        old = threading.stack_size()
        try:
            threading.stack_size(256 * 1024 * 1024)
        except (ValueError, RuntimeError):
            pass
        self.thread = threading.Thread(target=run, name="xpp", daemon=True)
        self.thread.start()
        try:
            threading.stack_size(old)
        except (ValueError, RuntimeError):
            pass

    @property
    def running(self):
        return self.thread is not None and self.thread.is_alive()

    # -- host callback (runs on the XPP thread) --------------------------
    def _host(self, rp):
        r = rp.contents
        k = r.kind
        try:
            if k == REQ_WAIT:
                self._wait(bool(r.n))
                return 1
            if k == REQ_LOG:
                self.ui.log(_dec(r.msg))
                return 1
            if k == REQ_BELL:
                self.ui.bell()
                return 1
            if k == REQ_MESSAGE:
                self.ui.message(_dec(r.msg), r.win)
                return 1
            if k == REQ_GONE:
                self.ui.window_gone(r.win)
                return 1
            if k == REQ_OPEN:
                self.ui.open_url(_dec(r.msg), r.n)
                return 1
            if k == REQ_EXIT:
                return 1
            q = Request(r)
            handler = {REQ_POPUP: self.ui.popup, REQ_STRING: self.ui.string,
                       REQ_SBOX: self.ui.sbox, REQ_TWO: self.ui.two,
                       REQ_RESPOND: self.ui.respond, REQ_DIALOG: self.ui.dialog,
                       REQ_CHOICE: self.ui.choice, REQ_FILE: self.ui.file}.get(k)
            if handler is None:
                return 0
            handler(q)
            q.commit()
            return 1
        except Exception:
            import traceback
            traceback.print_exc()
            return 0

    def _wait(self, in_main):
        if in_main:
            # run queued work items first, then report idle once
            ran = False
            while True:
                try:
                    fn = self._work.get_nowait()
                except queue.Empty:
                    break
                ran = True
                try:
                    fn()
                except Exception:
                    import traceback
                    traceback.print_exc()
                if self.lib.xpp_queue_length() > 0:
                    return
            if self.busy or ran or not self.idle_event.is_set():
                self.busy = False
                self.idle_event.set()
                try:
                    self.ui.idle()
                except Exception:
                    import traceback
                    traceback.print_exc()
        # outside its main loop XPP only waits like this for the user
        # (a click in the plot, a key, a button in one of its windows)
        self.waiting_input = not in_main
        with self._wake:
            if self.lib.xpp_queue_length() == 0 and (not in_main or self._work.empty()):
                self._wake.wait(0.05)
        if self.lib.xpp_queue_length() > 0:
            self.waiting_input = False
            self.busy = True
            self.idle_event.clear()

    def _notify(self):
        with self._wake:
            self._wake.notify_all()

    # -- talking to XPP ----------------------------------------------------
    def run(self, fn):
        """Run fn() on the XPP thread when XPP is next idle."""
        self.busy = True
        self.idle_event.clear()
        self._work.put(fn)
        self._notify()

    def call(self, fn, timeout=None):
        """Run fn() on the XPP thread and return its result (blocking)."""
        if threading.current_thread() is self.thread:
            return fn()
        box, done = [], threading.Event()

        def w():
            try:
                box.append(fn())
            finally:
                done.set()
        self.run(w)
        done.wait(timeout)
        return box[0] if box else None

    def push_key(self, key, win=None, state=0):
        """key: one character, or a name from XK ("Escape", "Return", ...)."""
        if win is None:
            win = self.window("main")
        ks = XK.get(key, ord(key) if isinstance(key, str) and len(key) == 1 else key)
        self.busy = True
        self.idle_event.clear()
        self.lib.xpp_push_key(win, ks, state)
        self._notify()

    def press(self, *keys, win=None):
        """Queue a key sequence at once (as if typed ahead), e.g.
        press("u", "m", "c") for Numerics > Method > CVODE."""
        if win is None:
            win = self.window("main")
        ks = [XK.get(k, ord(k) if isinstance(k, str) and len(k) == 1 else k) for k in keys]
        arr = (C.c_ulong * len(ks))(*ks)
        self.busy = True
        self.idle_event.clear()
        self.lib.xpp_push_keys(win, arr, len(ks))
        self._notify()

    def push_button(self, win, x, y, button=1, press=True, state=0):
        if press:
            self.busy = True
            self.idle_event.clear()
        self.lib.xpp_push_button(win, 1 if press else 0, int(x), int(y), button, state)
        self._notify()

    def click(self, win, x=2, y=2, button=1):
        self.push_button(win, x, y, button, True)
        self.push_button(win, x, y, button, False)

    def push_motion(self, win, x, y, state=0):
        self.lib.xpp_push_motion(win, int(x), int(y), state)
        self._notify()

    def push_crossing(self, win, enter):
        self.lib.xpp_push_crossing(win, 1 if enter else 0)
        self._notify()

    def push_configure(self, win, w, h):
        self.busy = True
        self.idle_event.clear()
        self.lib.xpp_push_configure(win, int(w), int(h))
        self._notify()

    def push_close(self, win):
        """The user closed this XPP window.  XPP presses the window's own
        Close or Cancel button.  Returns False if it has none."""
        ok = bool(self.lib.xpp_push_close(win))
        if ok:
            self.busy = True
            self.idle_event.clear()
            self._notify()
        return ok

    def push_expose(self, win):
        self.lib.xpp_push_expose(win)
        self._notify()

    def wait_idle(self, timeout=30.0):
        """Block until XPP is idle in its main loop (tests and scripts)."""
        import time
        t0 = time.time()
        while time.time() - t0 < timeout:
            if not self.running:
                return False
            if self.idle_event.wait(0.05) and not self.busy and self.lib.xpp_queue_length() == 0 \
                    and self._work.empty():
                return True
        return False

    # -- reading state (any thread) --------------------------------------
    def dirty(self):
        return self.lib.xpp_dirty()

    def window(self, name):
        return self.lib.xpp_named_window(name.encode())

    def info(self, win):
        w = WInfo()
        if self.lib.xpp_window_info(win, C.byref(w)):
            return w
        return None

    def children(self, parent=0):
        buf = (C.c_ulong * 8192)()
        n = self.lib.xpp_children(parent, buf, 8192)
        return list(buf[:n])

    def ops(self, win, start=0, xor=False, max_ops=None):
        """Display list of a drawable: (generation, [Op], text_pool_bytes)."""
        info = self.info(win)
        if info is None:
            return 0, [], b""
        cnt = (info.nxops if xor else info.nops) - start
        if max_ops is not None:
            cnt = min(cnt, max_ops)
        cnt = max(cnt, 0)
        buf = (Op * max(cnt, 1))()
        tsize = info.ntxt + 1
        txt = C.create_string_buffer(tsize)
        gen = C.c_uint()
        n = self.lib.xpp_get_ops(win, 1 if xor else 0, start, buf, cnt, txt, tsize, C.byref(gen))
        return gen.value, buf[:n], txt.raw

    def font(self, fid):
        w, h, a, s = C.c_int(), C.c_int(), C.c_int(), C.c_int()
        if self.lib.xpp_font_info(fid, C.byref(w), C.byref(h), C.byref(a), C.byref(s)):
            return w.value, h.value, a.value, bool(s.value)
        return 7, 13, 10, False

    def graph_windows(self):
        buf = (C.c_ulong * 32)()
        cur = C.c_int()
        n = self.lib.xpp_graph_windows(buf, 32, C.byref(cur))
        return list(buf[:n]), cur.value

    # The following read XPP globals: call them on the XPP thread
    # (inside run()/call(), or from ui.idle()).
    def menu(self):
        L = self.lib
        m = L.xpp_menu_state()
        out = []
        key = C.create_string_buffer(2)
        name, hint = C.c_char_p(), C.c_char_p()
        for i in range(L.xpp_menu_size(m)):
            if L.xpp_menu_entry(m, i, key, C.byref(name), C.byref(hint)):
                out.append((key.raw[:1].decode("latin-1"), _dec(name.value), _dec(hint.value)))
        return m, out

    def box(self, t):
        L = self.lib
        n = L.xpp_box_n(t)
        return [(_dec(L.xpp_box_name(t, i)), _dec(L.xpp_box_value(t, i))) for i in range(n)]

    def sliders(self):
        out = []
        for i in range(3):
            nm = C.create_string_buffer(32)
            lo, hi, v = C.c_double(), C.c_double(), C.c_double()
            use = self.lib.xpp_slider_get(i, nm, C.byref(lo), C.byref(hi), C.byref(v))
            out.append(dict(use=bool(use), name=_dec(nm.value), lo=lo.value, hi=hi.value, val=v.value))
        return out

    def equations(self):
        out = []
        buf = C.create_string_buffer(1024)
        for i in range(self.lib.xpp_neq()):
            if self.lib.xpp_eq_line(i, buf, 1024):
                out.append(_dec(buf.value))
        return out

    def source(self):
        return [_dec(self.lib.xpp_source_line(i)) for i in range(self.lib.xpp_source_lines())]

    def browser(self):
        mr, mc, r0, c0 = C.c_int(), C.c_int(), C.c_int(), C.c_int()
        flag = self.lib.xpp_browser_info(C.byref(mr), C.byref(mc), C.byref(r0), C.byref(c0))
        return dict(flag=flag, rows=mr.value, cols=mc.value, row0=r0.value, col0=c0.value)

    def browser_column(self, c, start=0, n=None):
        b = self.browser()
        if n is None:
            n = b["rows"] - start
        n = max(0, n)
        buf = (C.c_double * max(n, 1))()
        k = self.lib.xpp_browser_column(c, start, n, buf)
        return list(buf[:k])

    def browser_colnames(self, ncols):
        return [_dec(self.lib.xpp_browser_colname(i)) for i in range(ncols)]

    def name_list(self, k):
        nm = C.c_char_p()
        out = []
        for i in range(self.lib.xpp_name_list_n(k)):
            if self.lib.xpp_name_list(k, i, C.byref(nm)):
                out.append(_dec(nm.value))
        return out

    # AUTO (core/auto_help.c)
    def auto_state(self):
        """What the AUTO window shows besides XPP's drawings."""
        L = self.lib
        serial, infinite, text, end = C.c_int(), C.c_int(), C.c_char_p(), C.c_char_p()
        kind = L.xpp_auto_outcome(C.byref(serial), C.byref(infinite), C.byref(text), C.byref(end))
        n = L.xpp_auto_labels(None, 0)
        buf = (AutoLabel * max(n, 1))()
        L.xpp_auto_labels(buf, n)
        return dict(serial=serial.value, points=L.xpp_auto_points(), kind=kind,
                    infinite=bool(infinite.value), text=_dec(text.value), end=_dec(end.value),
                    can_undo=bool(L.xpp_auto_can_undo()),
                    can_reverse=bool(L.xpp_auto_can_reverse()), main=L.xpp_auto_mainpar(),
                    pars=[_dec(L.xpp_auto_parname(i)) for i in range(L.xpp_auto_npar())],
                    labels=[(b.branch, b.point, AUTO_TYPES.get(b.type, ""), b.label, bool(b.stable),
                             b.par, b.par2, b.per, b.value) for b in buf[:n]])

    def auto_diagnose(self):
        """Try the remedies for the MX point that ended the last run:
        [(number, steps, verdict, parameter reached, description)] or None.
        Verdicts: 0 failed again, 1 got past, 2 hardly moved, 3 went back."""
        buf = C.create_string_buffer(8192)
        if self.lib.xpp_auto_diagnose(buf, len(buf)) < 0:
            return None
        out = []
        for line in _dec(buf.value).splitlines():
            k, steps, verdict, par, what = line.split("\t")
            out.append((int(k), int(steps), int(verdict), float(par), what))
        return out

    def file_name(self):
        return path_text(self.lib.xpp_file_name() or b"")
