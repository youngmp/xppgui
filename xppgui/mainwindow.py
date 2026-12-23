"""
The main window.

Layout
  menu bar     every XPP command, grouped (Integrate, Phase plane, Graphics,
               Numerics, File); each item shows its XPP key sequence and
               sends exactly those keys, so XPP runs the same code as when
               the keys are typed or its menus clicked
  tool bar     the commands used most (Go, Continue, Erase, Restore, Fit,
               Nullclines, Direction field, Equilibria, Xi vs t, AUTO, Stop)
  left         XPP's live menu panel (main / File / Numerics), with keys
  centre       XPP's graphics window(s)
  right        Parameters, Initial conditions, Equations, Data, BCs, Delays
  bottom       the three parameter sliders, and the console: everything
               XPP and AUTO print to the terminal, collapsible
  status bar   XPP's info line (hints, coordinates) and its state

Typing on the plot sends keys straight to XPP, so XPP's keyboard
shortcuts (I G, N N, W F, ...) work as they always did.
"""
import json
import os
import subprocess
import shutil
import sys
import tempfile
import time

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QAction, QCursor, QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QDockWidget, QFileDialog,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMessageBox,
                               QSizePolicy, QTabWidget, QToolBar,
                               QToolButton, QVBoxLayout, QWidget)

from . import __version__
from . import core as X
from . import theme
from .autowin import AutoWindow
from .dialogs import QtUI, clean_label, key_label, _MenuRow
from .panels import (BC, DELAY, IC, PAR, BoxPanel, DataPanel, EquationsPanel,
                     ConsolePanel, SliderPanel)
from .recovery import Recovery, find as find_recovery, remove as remove_recovery
from .render import XCanvas

HERE = os.path.dirname(os.path.abspath(__file__))


def app_launcher():
    """The XPPGUI application executable when running as the bundled app,
    else None (running from source with a normal Python).

    The launcher records itself in XPPGUI_LAUNCHER; on Windows that variable
    used to be invisible to Python, so also recognise the launcher itself as
    the interpreter (sys.executable is XPPGUI.exe / XPPGUI when the app embeds
    Python).  Passing "-m xppgui" to the launcher made XPP read "-m" as an
    option and "xppgui" as the model name."""
    launcher = os.environ.get("XPPGUI_LAUNCHER")
    if launcher and os.path.isfile(launcher):
        return launcher
    exe = sys.executable or ""
    if os.path.isfile(exe) and os.path.splitext(os.path.basename(exe))[0].lower() == "xppgui":
        return exe
    return None


class WInfoNone:
    parent = None

NATIVE_TOPLEVELS = ("main", "auto.base", "ic.base", "par.base", "bc.base",
                    "delay.base", "eq.base", "browser.base")
AUTO_PARTS = ("base", "canvas", "info", "stab", "hint", "kill", "param", "axes",
              "numerics", "run", "grab", "per", "clear", "redraw", "file", "abort")


def load_menus():
    p = os.path.join(getattr(sys, "_MEIPASS", HERE), "xppgui", "menus.json")
    if not os.path.exists(p):
        p = os.path.join(HERE, "menus.json")
    with open(p) as f:
        return json.load(f)


def window_text(core, win):
    """The strings XPP drew in a window, left to right, line by line."""
    gen, ops, txt = core.ops(win)
    items = [(o.y, o.x, txt[o.text:o.text + o.tlen].decode("latin-1", "replace"))
             for o in ops if o.type == X.XOP_TEXT]
    items.sort()
    lines, cur, cy = [], [], None
    for y, x, s in items:
        if cy is not None and abs(y - cy) > 4:
            lines.append(" ".join(cur))
            cur = []
        cy = y
        cur.append(s.strip())
    if cur:
        lines.append(" ".join(cur))
    return "  ·  ".join(l for l in lines if l)


class GenericWindow(QDialog):
    """Any other XPP window (array plot, animator, calculator, text
    viewer, equation editor, ...), drawn as XPP draws it, with clicks,
    keys and resizes delivered to XPP."""

    def __init__(self, main, win):
        super().__init__(main)
        self.main, self.core, self.win = main, main.core, win
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.canvas = XCanvas(self.core, roots=[win], toplevel=True)
        self.canvas.wants_resize = self._resized
        lay.addWidget(self.canvas)
        info = self.core.info(win)
        self.setWindowTitle((info.title.decode("latin-1") if info and info.title else "XPPGUI"))
        if info:
            self.resize(max(info.w, 120), max(info.h, 60))
        self._t = QTimer(self)
        self._t.setSingleShot(True)
        self._t.setInterval(120)
        self._t.timeout.connect(self._send)
        self._want = None

    def _resized(self, w, h):
        self._want = (w, h)
        self._t.start()

    def _send(self):
        info = self.core.info(self.win)
        if info and self._want and self._want != (info.w, info.h):
            self.core.push_configure(self.win, *self._want)

    def closeEvent(self, ev):
        # Let XPP close the window, so that it knows it is gone: only hiding
        # it left XPP waiting for a click in it, or unable to show it again.
        # XPP destroys the window and _window_gone() then hides this one.
        if self.core.push_close(self.win):
            ev.ignore()
            return
        # a message shown while XPP waits for the mouse: closing it cancels
        if self.core.waiting_input:
            self.core.push_key("Escape", self.main.ids.get("draw") or None)
        self.core.lib.xpp_set_mapped(self.win, 0)
        super().closeEvent(ev)

    def reject(self):
        """Esc: Qt's dialogs hide themselves, which XPP would not notice."""
        self.close()


class CommandPanel(QFrame):
    """XPP's menu column: shows whichever of the main / File / Numerics
    menus XPP currently has up, with the key for each entry."""

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.setObjectName("commandPanel")
        self.setMinimumWidth(190)
        self.setMaximumWidth(250)
        v = QVBoxLayout(self)
        v.setContentsMargins(6, 6, 6, 6)
        v.setSpacing(2)
        head = QHBoxLayout()
        self.title = QLabel("MENU")
        self.title.setObjectName("sideTitle")
        head.addWidget(self.title)
        head.addStretch(1)
        self.back = QToolButton()
        self.back.setText("‹ Main")
        self.back.setToolTip("Back to the main menu [Esc]")
        self.back.clicked.connect(lambda: self.main.send_keys(["Escape"], raw=True))
        self.back.hide()
        head.addWidget(self.back)
        v.addLayout(head)
        self.list = QListWidget()
        self.list.setObjectName("commandList")
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemClicked.connect(self._clicked)
        v.addWidget(self.list, 1)
        self._key = None

    def update_from(self, state, entries):
        key = (state, tuple(entries))
        if key == self._key:
            return
        self._key = key
        self.title.setText({0: "MAIN MENU", 1: "FILE", 2: "NUMERICS"}.get(state, "MENU"))
        self.back.setVisible(state in (1, 2))
        self.list.clear()
        for k, name, hint in entries:
            it = QListWidgetItem()
            it.setData(Qt.UserRole, k)
            it.setToolTip(hint)
            row = _MenuRow(clean_label(name, k), k, "")
            it.setSizeHint(QSize(160, 27))
            self.list.addItem(it)
            self.list.setItemWidget(it, row)

    def _clicked(self, it):
        k = it.data(Qt.UserRole)
        self.main.send_keys(["Escape" if k == "\x1b" else k], raw=True)


class MainWindow(QMainWindow):
    log_signal = Signal(str)
    bell_signal = Signal()
    banner_signal = Signal(str, int)
    gone_signal = Signal(int)
    open_signal = Signal(str, int)
    exit_signal = Signal(int)
    idle_signal = Signal(object)
    flash_signal = Signal(str)

    def __init__(self, ode_path, extra_args=()):
        super().__init__()
        self.ode_path = ode_path
        self.model_name = os.path.basename(ode_path) if ode_path else "XPPGUI"
        self.setWindowTitle("XPPGUI — " + self.model_name)
        self.setWindowIcon(theme.app_icon())
        self.ui = QtUI(self)
        self.core = X.Core(self.ui)
        self.ui.core = self.core
        self.core.lib.xpp_set_mapped.argtypes = [X.C.c_ulong, X.C.c_int]
        self.ids = {}
        self.snapshot = {}
        self.generic = {}
        self.auto_win = None
        self._last_dirty = None
        self._sized = False
        self._resize_tries = 0
        self._want = None
        self._return_to_main = False
        self._banner_win = None
        self._busy_since = None
        self._closing = None       # when the user first closed the window

        self._build_central()
        self._build_docks()
        self._build_menus()
        self._build_toolbar()
        self._build_status()

        self.log_signal.connect(self.log.append)
        QTimer.singleShot(0, self._restore_console)
        self.bell_signal.connect(QApplication.beep)
        self.banner_signal.connect(self._show_banner)
        self.gone_signal.connect(self._window_gone)
        self.open_signal.connect(self._open_url)
        self.exit_signal.connect(self._xpp_exited)
        self.idle_signal.connect(self._on_idle)
        self.flash_signal.connect(self.flash)

        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

        os.environ.setdefault("XPPHELP", X.data_path("help", "xpphelp.html") or "")
        args = list(extra_args)
        if ode_path:
            # XPP gets the bare name: it copies the name into short buffers,
            # and the folder may have characters it cannot represent
            os.chdir(os.path.dirname(os.path.abspath(ode_path)) or ".")
            args.append(os.path.basename(ode_path))
        # AUTO's files (fort.*, <model>.b/.d/.s): in $HOME, as XPP does it, two
        # windows would overwrite each other's
        self.auto_dir = tempfile.mkdtemp(prefix="xppgui-auto-")
        self.core.lib.xpp_auto_set_dir(X.path_bytes(self.auto_dir))
        self.recovery = Recovery(self.core, ode_path) if ode_path else None
        self.core.capture_output()
        self.core.start(args)
        self.resize(1360, 860)

    # ---- layout -------------------------------------------------------
    def _build_central(self):
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)
        self.command_panel = CommandPanel(self)
        h.addWidget(self.command_panel)
        right = QVBoxLayout()
        right.setContentsMargins(10, 10, 10, 6)
        right.setSpacing(4)
        frame = QFrame()
        frame.setObjectName("plotFrame")
        fl = QVBoxLayout(frame)
        fl.setContentsMargins(1, 1, 1, 1)
        self.canvas = XCanvas(self.core)
        self.canvas.wants_resize = self._on_canvas_resize
        self.canvas.cursor_pos_cb = None
        fl.addWidget(self.canvas)
        self.banner = QLabel("", self.canvas)
        self.banner.setObjectName("banner")
        self.banner.hide()
        right.addWidget(frame, 1)
        self.info_line = QLabel("")
        self.info_line.setObjectName("infoLine")
        self.info_line.setTextInteractionFlags(Qt.TextSelectableByMouse)
        right.addWidget(self.info_line)
        h.addLayout(right, 1)
        self.setCentralWidget(w)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(150)
        self._resize_timer.timeout.connect(self._send_resize)

    def _build_docks(self):
        self.panels = {
            "par": BoxPanel(self, PAR), "ic": BoxPanel(self, IC),
            "eq": EquationsPanel(self), "data": DataPanel(self),
            "bc": BoxPanel(self, BC), "delay": BoxPanel(self, DELAY),
        }
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        for key, label in (("par", "Parameters"), ("ic", "ICs"), ("eq", "Equations"),
                           ("data", "Data"), ("bc", "BCs"), ("delay", "Delays")):
            self.tabs.addTab(self.panels[key], label)
        self._tab_keys = ["par", "ic", "eq", "data", "bc", "delay"]
        self._tab_key = "par"
        self.tabs.currentChanged.connect(self._tab_changed)
        d = QDockWidget("Model", self)
        d.setObjectName("modelDock")
        d.setWidget(self.tabs)
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable |
                      QDockWidget.DockWidgetClosable)
        d.setMinimumWidth(330)
        self.addDockWidget(Qt.RightDockWidgetArea, d)
        self.model_dock = d

        self.sliders = SliderPanel(self)
        ds = QDockWidget("Sliders", self)
        ds.setObjectName("sliderDock")
        ds.setWidget(self.sliders)
        ds.setMaximumHeight(110)
        self.addDockWidget(Qt.BottomDockWidgetArea, ds)
        for x in (d, ds):
            x.installEventFilter(self)
        self.slider_dock = ds

        # the console XPP used to print to, at the very bottom
        self.log = ConsolePanel()
        dl = QDockWidget("Console", self)
        dl.setObjectName("consoleDock")
        dl.setWidget(self.log)
        dl.setTitleBarWidget(QWidget())      # the console draws its own header
        dl.setFeatures(QDockWidget.NoDockWidgetFeatures)
        self.addDockWidget(Qt.BottomDockWidgetArea, dl)
        self.splitDockWidget(ds, dl, Qt.Vertical)
        self.log_dock = dl
        self._console_height = 200
        self.log.toggled.connect(self._console_toggled)
        sc = QShortcut(QKeySequence("Ctrl+`"), self)
        sc.activated.connect(lambda: self.log.set_expanded(not self.log.expanded))

    def _restore_console(self):
        from PySide6.QtCore import QSettings
        self.resizeDocks([self.log_dock], [self._console_height], Qt.Vertical)
        v = QSettings().value("console/expanded", True)
        if str(v).lower() in ("false", "0"):
            self.log.set_expanded(False)

    def _console_toggled(self, expanded):
        d = self.log_dock
        if expanded:
            d.setMinimumHeight(80)
            d.setMaximumHeight(16777215)
            self.resizeDocks([d], [self._console_height], Qt.Vertical)
        else:
            if d.height() > 80:
                self._console_height = d.height()
            h = self.log.header_height()
            d.setMinimumHeight(h)
            d.setMaximumHeight(h)
        try:
            from PySide6.QtCore import QSettings
            QSettings().setValue("console/expanded", expanded)
        except Exception:
            pass

    def _leaf(self, menu, label, keys, hint=""):
        text = clean_label(label, keys[-1])
        act = QAction(text + "\t" + " ".join(key_label(k) for k in keys), self)
        act.setStatusTip(hint)
        act.setToolTip(hint)
        act.triggered.connect(lambda _=False, ks=list(keys): self.send_keys(ks, from_menu=True))
        menu.addAction(act)
        self._cmd_actions.append(act)
        return act

    def _add_tree(self, menu, items, prefix):
        for it in items:
            keys = prefix + [it["key"]]
            sub = it.get("submenu")
            if sub:
                m = menu.addMenu(clean_label(it["label"], it["key"]))
                m.setToolTipsVisible(True)
                self._add_tree(m, sub["items"], keys)
            else:
                self._leaf(menu, it["label"], keys, it.get("hint", ""))

    def _build_menus(self):
        tree = {it["key"]: it for it in load_menus()}
        self._cmd_actions = []
        mb = self.menuBar()

        def entry(k):
            return tree.get(k)

        def add(menu, k, flatten=False):
            it = entry(k)
            if not it:
                return
            sub = it.get("submenu")
            if sub and flatten:
                self._add_tree(menu, sub["items"], [k])
            elif sub:
                m = menu.addMenu(clean_label(it["label"], k))
                m.setToolTipsVisible(True)
                self._add_tree(m, sub["items"], [k])
            else:
                self._leaf(menu, it["label"], [k], it.get("hint", ""))

        # File
        mf = mb.addMenu("&File")
        mf.setToolTipsVisible(True)
        a = QAction(theme.icon("open"), "Open ODE file…", self)
        a.setShortcut(QKeySequence.Open)
        a.triggered.connect(self.open_other)
        mf.addAction(a)
        mf.addSeparator()
        fitem = entry("f")
        for it in (fitem or {}).get("panel", []):
            if it["key"] == "q":
                continue
            if it.get("submenu"):
                m = mf.addMenu(clean_label(it["label"], it["key"]))
                self._add_tree(m, it["submenu"]["items"], ["f", it["key"]])
            else:
                self._leaf(mf, it["label"], ["f", it["key"]], it.get("hint", ""))
        mf.addSeparator()
        q = self._leaf(mf, "Quit", ["f", "q"], "Quit XPPGUI")
        q.setShortcut(QKeySequence.Quit)

        mi = mb.addMenu("&Integrate")
        mi.setToolTipsVisible(True)
        add(mi, "i", flatten=True)
        mi.addSeparator()
        add(mi, "c")
        add(mi, "p")
        mi.addSeparator()
        add(mi, "s")
        add(mi, "b")

        mp = mb.addMenu("&Phase plane")
        mp.setToolTipsVisible(True)
        for k in ("n", "d", "w", "a", "v"):
            add(mp, k)
        mp.addSeparator()
        for k in ("x", "3", "r", "e"):
            add(mp, k)

        mg = mb.addMenu("&Graphics")
        mg.setToolTipsVisible(True)
        add(mg, "g", flatten=True)
        mg.addSeparator()
        for k in ("t", "m", "k"):
            add(mg, k)

        mn = mb.addMenu("&Numerics")
        mn.setToolTipsVisible(True)
        uitem = entry("u")
        for it in (uitem or {}).get("panel", []):
            if it.get("submenu"):
                m = mn.addMenu(clean_label(it["label"], it["key"]))
                self._add_tree(m, it["submenu"]["items"], ["u", it["key"]])
            else:
                self._leaf(mn, it["label"], ["u", it["key"]], it.get("hint", ""))

        mv = mb.addMenu("&View")
        for i, label in enumerate(["Parameters", "Initial conditions", "Equations", "Data",
                                   "Boundary conditions", "Delays"]):
            act = QAction(label, self)
            act.setShortcut(QKeySequence("Ctrl+%d" % (i + 1)))
            act.triggered.connect(lambda _=False, i=i: self.show_tab(i))
            mv.addAction(act)
        mv.addSeparator()
        mv.addAction(self.model_dock.toggleViewAction())
        mv.addAction(self.slider_dock.toggleViewAction())
        act = QAction("Console", self)
        act.setShortcut(QKeySequence("Ctrl+`"))
        act.setShortcutContext(Qt.WidgetShortcut)    # the window shortcut handles it
        act.triggered.connect(lambda: self.log.set_expanded(not self.log.expanded))
        mv.addAction(act)
        mv.addSeparator()
        self.dark_plot = QAction("Dark plot background", self)
        self.dark_plot.setCheckable(True)
        self.dark_plot.toggled.connect(self._set_dark_plot)
        mv.addAction(self.dark_plot)
        act = QAction("Show AUTO window", self)
        act.triggered.connect(self.show_auto)
        mv.addAction(act)

        mh = mb.addMenu("&Help")
        for label, page in (("XPPAUT help", "xpphelp.html"), ("Keyboard shortcuts", "keys.html"),
                            ("Writing ODE files", "xppodes.html"), ("AUTO", "xppauto.html"),
                            ("Numerics", "xppnumerics.html")):
            act = QAction(label, self)
            act.triggered.connect(lambda _=False, p=page: self._help(p))
            mh.addAction(act)
        mh.addSeparator()
        act = QAction("About XPPGUI", self)
        act.triggered.connect(self._about)
        mh.addAction(act)

    def _build_toolbar(self):
        tb = QToolBar("Commands")
        tb.setObjectName("mainToolbar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        tb.setIconSize(QSize(18, 18))
        self.addToolBar(tb)

        def act(icon, text, keys, tip, obj=None):
            a = QAction(theme.icon(icon), text, self)
            a.setToolTip("%s  [%s]" % (tip, " ".join(key_label(k) for k in keys)))
            a.triggered.connect(lambda _=False: self.send_keys(keys))
            tb.addAction(a)
            if obj:
                tb.widgetForAction(a).setObjectName(obj)
            self._cmd_actions.append(a)
            return a

        act("run", "Go", ["i", "g"], "Integrate from the current initial conditions", "runButton")
        act("cont", "Continue", ["c"], "Continue integration")
        act("mouse", "Mouse", ["i", "m"], "Integrate from a point clicked in the plot")
        tb.addSeparator()
        act("erase", "Erase", ["e"], "Clear the screen")
        act("restore", "Restore", ["r"], "Redraw the graph")
        act("fit", "Fit", ["w", "f"], "Fit the window to the data")
        act("xvst", "Xi vs t", ["x"], "Plot a variable against time")
        tb.addSeparator()
        act("ncline", "Nullclines", ["n", "n"], "Draw nullclines")
        act("dfield", "Dir. field", ["d", "d"], "Direction field")
        act("eq", "Equilibria", ["s", "g"], "Find fixed points and their stability")
        tb.addSeparator()
        act("auto", "AUTO", ["f", "a"], "Open AUTO, the bifurcation package")
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)
        self.stop_act = QAction(theme.icon("stop"), "Stop", self)
        self.stop_act.setToolTip("Stop the computation / cancel [Esc]")
        self.stop_act.triggered.connect(self.abort)
        tb.addAction(self.stop_act)
        tb.widgetForAction(self.stop_act).setObjectName("stopButton")
        sc = QShortcut(QKeySequence("Ctrl+."), self)
        sc.activated.connect(self.abort)

    def _build_status(self):
        sb = self.statusBar()
        self.state_label = QLabel("Starting…")
        self.state_label.setObjectName("subtle")
        sb.addPermanentWidget(self.state_label)

    # ---- talking to XPP --------------------------------------------------
    def send_keys(self, keys, from_menu=False, raw=False):
        """Type keys at XPP, e.g. ["i", "g"].  Unless raw, the keys are
        meant for XPP's main menu, so leave the File/Numerics menu first."""
        if not self.core.running:
            return
        state = (self.snapshot.get("menu") or (0, []))[0]
        if not raw and state in (1, 2) and keys and keys[0] != "Escape":
            keys = ["Escape"] + list(keys)
        self._return_to_main = bool(from_menu and not raw and keys and
                                    [k for k in keys if k != "Escape"][:1] in (["u"], ["f"]))
        self.core.press(*keys, win=self.ids.get("draw") or None)
        self.canvas.setFocus()

    def abort(self):
        self.core.push_key("Escape", self.ids.get("draw") or None)

    def request_refresh(self):
        """Ask XPP for a fresh snapshot (panels repaint when it arrives)."""
        self.core.run(lambda: None)

    def popup_pos(self):
        p = QCursor.pos()
        if self.geometry().contains(self.mapFromGlobal(p) + self.pos()):
            return p
        return self.canvas.mapToGlobal(self.canvas.rect().center())

    def collect_snapshot(self):
        """Runs on the XPP thread whenever XPP goes idle."""
        c = self.core
        if not self.ids:
            for n in ("main", "draw", "command", "info") + NATIVE_TOPLEVELS:
                self.ids[n] = c.window(n)
        self.ids["draw"] = c.window("draw")
        snap = dict(menu=c.menu(), params=c.box(PAR), ics=c.box(IC),
                    sliders=c.sliders(), file=c.file_name())
        snap["ic_checks"] = [c.lib.xpp_ic_checked(i) for i in range(len(snap["ics"]))]
        tab = getattr(self, "_tab_key", "par")
        if tab == "bc":
            snap["bcs"] = c.box(BC)
        if tab == "delay":
            snap["delays"] = c.box(DELAY)
        if tab == "eq":
            snap["equations"] = c.equations()
            snap["source"] = c.source()
        if tab == "data":
            b = c.browser()
            names = c.browser_colnames(b["cols"])
            data = [c.browser_column(i, 0, b["rows"]) for i in range(b["cols"])]
            b.update(names=names, data=data, serial=c.dirty())
            snap["browser"] = b
        snap["auto"] = {p: c.window("auto." + p) for p in AUTO_PARTS}
        snap["auto_state"] = state = c.auto_state()
        if self.recovery:
            self.recovery.save((state["serial"], state["points"]), state["points"])
        return snap

    # ---- events from XPP ------------------------------------------------
    def _on_idle(self, snap):
        first = not self.snapshot
        self.snapshot = snap
        self._track_toplevels()
        report = os.environ.get("XPPGUI_REPORT_LOADED")
        if first and report:
            # self-test of File > Open: say which model this window loaded, quit
            try:
                with open(report, "w", encoding="utf-8") as f:
                    f.write(snap.get("file") or "")
            finally:
                os._exit(0)
        state, entries = snap["menu"]
        self.command_panel.update_from(state, entries)
        self.panels["par"].set_rows(snap["params"])
        self.panels["ic"].set_rows(snap["ics"], snap.get("ic_checks"))
        if "bcs" in snap:
            self.panels["bc"].set_rows(snap["bcs"])
        if "delays" in snap:
            self.panels["delay"].set_rows(snap["delays"])
        self.panels["eq"].update_from(snap)
        self.panels["data"].update_from(snap)
        self.sliders.update_from(snap)
        if self.auto_win:
            self.auto_win.update_from(snap["auto_state"])
        self._set_busy(False)
        if first:
            QTimer.singleShot(0, self._offer_recovery)
        # keep XPP's graphics window the size of the canvas (XPP lays out
        # its window from the main window's size, so this may take a
        # second round)
        di = self.core.info(self.ids.get("draw") or 0)
        if di and (di.w, di.h) != (self.canvas.width(), self.canvas.height()) and self._resize_tries < 3:
            self._resize_tries += 1
            self._canvas_resized(self.canvas.width(), self.canvas.height())
        if self._return_to_main and state in (1, 2):
            self._return_to_main = False
            self.core.push_key("Escape", self.ids.get("draw"))
        self._return_to_main = False
        if self._closing is not None:
            self._closing = None
            self.close()

    def _set_busy(self, busy):
        for a in self._cmd_actions:
            a.setEnabled(not busy)
        self.command_panel.list.setEnabled(not busy)
        self.state_label.setText("Working…  (Esc stops)" if busy else "Ready")

    def _tick(self):
        if not self.core.running:
            return
        d = self.core.dirty()
        busy = not self.core.idle_event.is_set()
        waiting = busy and self.core.waiting_input
        if (busy, waiting) != getattr(self, "_was_busy", None):
            self._was_busy = (busy, waiting)
            if busy:
                self._set_busy(True)
            if waiting:
                self.state_label.setText("Waiting for input — click in the plot or window, Esc cancels")
            self.canvas.setCursor(Qt.CrossCursor if waiting else Qt.ArrowCursor)
        if d == self._last_dirty:
            return
        self._last_dirty = d
        # graphics windows inside XPP's main window go on the canvas; the
        # ones Makewindow creates are top-level windows of their own
        graphs, cur = self.core.graph_windows()
        main = self.ids.get("main")
        inner = [g for g in graphs if (self.core.info(g) or WInfoNone).parent == main]
        if inner:
            self.canvas.set_roots(inner)
        self.canvas.refresh()
        if self.ids.get("info"):
            t = window_text(self.core, self.ids["info"])
            self.info_line.setText(t)
        self._track_toplevels()
        if self.auto_win and self.auto_win.isVisible():
            self.auto_win.refresh(lambda w: window_text(self.core, w))
        for g in self.generic.values():
            if g.isVisible():
                g.canvas.refresh()

    def _track_toplevels(self):
        if not self.ids:
            return
        native = {self.ids.get(n) for n in NATIVE_TOPLEVELS}
        # read XPP's AUTO window id now: the idle snapshot can be older than
        # the window, which left a new AUTO window unrecognised (seen on macOS)
        auto_base = self.core.window("auto.base")
        for w in self.core.children(1):
            info = self.core.info(w)
            if not info:
                continue
            if auto_base and w == auto_base:
                stray = self.generic.pop(w, None)   # shown before it was recognised
                if stray is not None:
                    stray.hide()
                    stray.deleteLater()
                if info.mapped and (not self.auto_win or not self.auto_win.isVisible()):
                    self.show_auto()
                continue
            if w in native:
                continue
            g = self.generic.get(w)
            if info.mapped:
                if g is None:
                    g = self.generic[w] = GenericWindow(self, w)
                if not g.isVisible():
                    g.show()
                    g.raise_()
            elif g is not None and g.isVisible():
                g.hide()

    def _window_gone(self, w):
        g = self.generic.pop(w, None)
        if g:
            g.hide()
            g.deleteLater()
        a = self.core.window("auto.base")
        if self.auto_win and a and w == a:
            self.auto_win.xpp_closed()
            self.auto_win = None
        if w == self._banner_win:
            self.banner.hide()
            self._banner_win = None

    def _show_banner(self, text, win):
        self._banner_win = win
        self.banner.setText(text + "   ·   Esc cancels")
        self.banner.adjustSize()
        self.banner.move(12, 12)
        self.banner.show()
        self.banner.raise_()

    def _open_url(self, target, edit):
        if not target:
            target = X.data_path("help", "xpphelp.html") or ""
        if edit and not os.path.exists(target):
            open(target, "a").close()
        QDesktopServices.openUrl(QUrl.fromLocalFile(target) if os.path.exists(target) else QUrl(target))

    def _xpp_exited(self, code):
        self._timer.stop()
        if not self.snapshot:
            # XPP gave up before it was ready (e.g. it could not read the
            # .ode file): show what it printed rather than just vanishing
            self.log._flush()
            lines = [l for l in self.log.text.toPlainText().splitlines() if l.strip()]
            tail = "\n".join(lines[-25:]) or "(no output)"
            mb = QMessageBox(self)
            mb.setIcon(QMessageBox.Warning)
            mb.setWindowTitle("XPPGUI")
            mb.setText("XPPAUT stopped while loading %s (exit code %d)." % (self.model_name, code))
            mb.setInformativeText("XPPAUT's last messages are below.")
            mb.setDetailedText(tail)
            mb.exec()
        QApplication.instance().quit()

    def _offer_recovery(self):
        """After a crash: the AUTO diagram of the last session."""
        old = find_recovery(self.ode_path) if self.ode_path else None
        if not old:
            return
        mb = QMessageBox(QMessageBox.Question, "XPPGUI", "XPPGUI ended unexpectedly the last time it had "
                         "%s open.\n\nRestore its AUTO diagram (%d points, saved %s)?"
                         % (self.model_name, old["points"], time.ctime(old["time"])), parent=self)
        restore = mb.addButton("Restore", QMessageBox.AcceptRole)
        discard = mb.addButton("Discard", QMessageBox.DestructiveRole)
        mb.addButton("Later", QMessageBox.RejectRole)
        mb.exec()
        if mb.clickedButton() is discard:
            remove_recovery(old["path"])
        elif mb.clickedButton() is restore:
            self.send_keys(["f", "a"])

            def load():
                if self.core.lib.xpp_auto_load(X.path_bytes(old["path"])):
                    remove_recovery(old["path"])
                    self.flash_signal.emit("AUTO diagram restored")
                else:
                    self.flash_signal.emit("The saved AUTO diagram could not be read")
            self.core.run(load)

    def cleanup(self):
        """Delete temporary files.  Call when the program ends normally."""
        if self.recovery:
            self.recovery.close()
        shutil.rmtree(self.auto_dir, ignore_errors=True)

    def show_auto(self):
        a = {p: self.core.window("auto." + p) for p in AUTO_PARTS}
        if not a.get("base"):
            self.send_keys(["f", "a"])
            return
        if self.auto_win is None:
            self.auto_win = AutoWindow(self)
        self.auto_win.bind(a)
        if "auto_state" in self.snapshot:
            self.auto_win.update_from(self.snapshot["auto_state"])
        self.auto_win.show()
        self.auto_win.raise_()

    # ---- geometry -----------------------------------------------------
    def _canvas_resized(self, w, h, user=False):
        self._want = (w, h)
        self._resize_timer.start()

    def _on_canvas_resize(self, w, h):
        self._resize_tries = 0
        self._canvas_resized(w, h)

    def _send_resize(self):
        main, draw = self.ids.get("main"), self.ids.get("draw")
        if not main or not draw:
            return
        mi, di = self.core.info(main), self.core.info(draw)
        if not mi or not di:
            return
        if not self._want:
            return
        w, h = self._want
        if (w, h) == (di.w, di.h):
            return
        self.core.push_configure(main, mi.w + (w - di.w), mi.h + (h - di.h))

    def _tab_changed(self, i):
        self._tab_key = self._tab_keys[i] if 0 <= i < len(self._tab_keys) else "par"
        if self.core.idle_event.is_set():
            self.request_refresh()

    # ---- misc -----------------------------------------------------------
    def show_tab(self, i):
        self.model_dock.show()
        self.tabs.setCurrentIndex(i)

    def _set_dark_plot(self, on):
        self.canvas.set_invert(on)

    def flash(self, text):
        self.statusBar().showMessage(text, 5000)

    def _help(self, page):
        p = X.data_path("help", page)
        if p:
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))

    def _about(self):
        QMessageBox.about(self, "About XPPGUI",
                          "<b>XPPGUI " + __version__ + "</b><br>"
                          "XPPAUT " + X._dec(self.core.lib.xpp_version()) +
                          " by G. Bard Ermentrout, with AUTO by E. Doedel.<br><br>This interface replaces the X11 windows with a "
                          "native one; the numerics and every command are XPPAUT's own.<br><br>"
                          "<b>Use at your own risk.</b> This interface is experimental and has "
                          "not been thoroughly tested. Check important results against the "
                          "original XPPAUT. It is provided without warranty of any kind.<br><br>"
                          "GPL-2.0")

    def open_other(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open ODE file", os.getcwd(),
                                              "ODE files (*.ode);;All files (*)")
        if path:
            self.open_path(path)

    def open_path(self, path):
        """XPP keeps one model per process, so another model opens in a
        new XPPGUI window (process)."""
        now = time.monotonic()
        recent = [t for t in getattr(self, "_launches", []) if now - t < 10.0]
        if len(recent) >= 3:
            # never let a window start windows in a loop
            self.flash("Not opening %s: too many windows opened in a short time"
                       % os.path.basename(path))
            return
        self._launches = recent + [now]
        launcher = app_launcher()
        if launcher:
            cmd = [launcher]
        else:   # running from source
            cmd = [sys.executable, "-m", "xppgui"]
        env = dict(os.environ)
        # the file goes in the environment, not on the command line: macOS
        # turns command-line file names into "open file" requests, which
        # used to make the new window open yet another one
        env["XPPGUI_OPEN_FILE"] = os.path.abspath(path)
        if not launcher:
            env["PYTHONPATH"] = os.path.dirname(HERE)
        subprocess.Popen(cmd, cwd=os.path.dirname(os.path.abspath(path)) or None, env=env)

    def eventFilter(self, obj, ev):
        # a panel torn off the window: the keys it does not use still go to XPP
        if ev.type() == ev.Type.KeyPress and obj in (self.model_dock, self.slider_dock):
            self.keyPressEvent(ev)
            return True
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev):
        # keys typed anywhere in the main window go to XPP, as in XPP
        from .render import qt_key_to_x
        if ev.key() == Qt.Key_Escape and isinstance(QApplication.focusWidget(), (QLineEdit, QComboBox)):
            self.canvas.setFocus()          # Esc leaves a text field
            return
        k = qt_key_to_x(ev)
        if k:
            self.core.push_key(k[0], self.ids.get("draw") or None, k[1])
            return
        super().keyPressEvent(ev)

    def closeEvent(self, ev):
        if not self.core.running:
            super().closeEvent(ev)
            return
        ev.ignore()
        if self.core.idle_event.is_set():
            self.send_keys(["f", "q"])
        elif self._closing is None:
            # XPP reads keys only as "stop" while it computes, so stop it
            # first and quit when it is idle (see _on_idle)
            self._closing = time.monotonic()
            self.abort()
            self.flash("Stopping the computation to quit…")
        elif time.monotonic() - self._closing > 3:
            self.abort()
            if QMessageBox.question(self, "XPPGUI", "The computation has not stopped yet. Quit anyway?\n\n"
                                    "Results that were not saved are lost.") == QMessageBox.Yes:
                self.cleanup()
                os._exit(1)
