"""
The AUTO window (File > Auto).

XPP builds its AUTO window out of X windows: a column of buttons, the
bifurcation-diagram canvas, a stability circle, an info line and a hint
line.  Here the buttons are native and press XPP's own buttons (so XPP's
handlers run exactly as before), while the canvas, stability circle and
info line show what XPP draws into them.  Clicks and keys on the diagram
go to XPP, which is how Grab, point picking and the arrow-key traversal
work.
"""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMainWindow,
                               QPushButton, QSizePolicy, QVBoxLayout, QWidget)

from .render import XCanvas


AUTO_BUTTONS = [
    ("param", "Parameter", "A", "Choose the parameters AUTO may vary"),
    ("axes", "Axes", "", "What to plot: hi/norm/lo, period, two-parameter, ..."),
    ("numerics", "Numerics", "N", "Ntst, Nmax, Ds, Dsmin, Dsmax, Par min/max, ..."),
    ("run", "Run", "R", "Start a continuation from the current point"),
    ("grab", "Grab", "G", "Pick a point of the diagram (arrows / Tab, Enter)"),
    ("per", "Usr Function", "U", "User-defined functions and periods to mark"),
    ("clear", "Clear", "C", "Clear the screen"),
    ("redraw", "reDraw", "D", "Redraw the diagram"),
    ("file", "File", "", "Import/export diagrams, postscript, SVG, ..."),
    ("abort", "ABORT", "", "Stop the computation"),
]


class AutoWindow(QMainWindow):
    closed = Signal()

    def __init__(self, main):
        super().__init__(main)
        self.main, self.core = main, main.core
        self.setWindowTitle("AUTO — " + main.model_name)
        self.setObjectName("autoWindow")
        self.ids = {}
        central = QWidget()
        h = QHBoxLayout(central)
        h.setContentsMargins(10, 10, 10, 10)
        h.setSpacing(10)
        side = QFrame()
        side.setObjectName("autoSide")
        sv = QVBoxLayout(side)
        sv.setContentsMargins(8, 8, 8, 8)
        sv.setSpacing(4)
        title = QLabel("AUTO")
        title.setObjectName("sideTitle")
        sv.addWidget(title)
        self.buttons = {}
        for name, label, key, tip in AUTO_BUTTONS:
            b = QPushButton(label)
            b.setToolTip(tip + (("  [%s]" % key) if key else ""))
            b.setCursor(Qt.PointingHandCursor)
            if name == "run":
                b.setObjectName("primary")
            if name == "abort":
                b.setObjectName("danger")
            b.clicked.connect(lambda _=False, n=name: self.press(n))
            sv.addWidget(b)
            self.buttons[name] = b
        sv.addSpacing(8)
        self.stab = XCanvas(self.core, roots=[], toplevel=True)
        self.stab.fit = True          # center XPP's circle whatever its size
        self.stab.setFixedSize(112, 112)
        self.stab.setToolTip("Stability: eigenvalues/Floquet multipliers at the current point")
        sv.addWidget(self.stab, 0, Qt.AlignHCenter)
        sv.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        sv.addWidget(close)
        h.addWidget(side)

        right = QVBoxLayout()
        self.canvas = XCanvas(self.core, roots=[], toplevel=True)
        self.canvas.wants_resize = self._canvas_resized
        right.addWidget(self.canvas, 1)
        self.info = XCanvas(self.core, roots=[], toplevel=True)
        self.info.setFixedHeight(64)
        self.info.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        right.addWidget(self.info)
        self.hint = QLabel("")
        self.hint.setObjectName("subtle")
        right.addWidget(self.hint)
        h.addLayout(right, 1)
        self.setCentralWidget(central)
        self.resize(1080, 680)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(150)
        self._resize_timer.timeout.connect(self._send_resize)
        self._want = None
        self.canvas.setFocus()

    def bind(self, ids):
        """ids: {'base':…, 'canvas':…, 'info':…, 'stab':…, 'hint':…, button: …}"""
        self.ids = ids
        self.canvas.set_roots([ids["canvas"]])
        self.info.set_roots([ids["info"]])
        self.stab.set_roots([ids["stab"]])

    def _live_ids(self):
        """XPP's AUTO window ids, read now.  XPP creates the AUTO window
        before its buttons, so ids taken when the window first appears can
        still be 0."""
        from .mainwindow import AUTO_PARTS
        ids = {p: self.core.window("auto." + p) for p in AUTO_PARTS}
        if ids != self.ids and ids.get("base"):
            self.bind(ids)
        return self.ids

    def press(self, name):
        w = self._live_ids().get(name)
        if not w:
            return
        if name == "abort":
            # ABORT is read by AUTO's own polling while it runs
            self.core.click(w)
            self.core.push_key("Escape", self.ids.get("canvas"))
            return
        self.core.click(w)
        self.canvas.setFocus()

    def refresh(self, text_of):
        self._live_ids()
        self.canvas.refresh()
        self.info.refresh()
        self.stab.refresh()
        if self.ids.get("hint"):
            t = text_of(self.ids["hint"])
            self.hint.setText("" if t.strip().lower() == "hint" else t)

    def _canvas_resized(self, w, h):
        self._want = (w, h)
        self._resize_timer.start()

    def _send_resize(self):
        if not self._want or not self.ids:
            return
        base = self.core.info(self.ids["base"])
        can = self.core.info(self.ids["canvas"])
        if not base or not can:
            return
        w, h = self._want
        if (w, h) == (can.w, can.h):
            return
        self.core.push_configure(self.ids["base"], base.w + (w - can.w), base.h + (h - can.h))

    def closeEvent(self, ev):
        # same as XPP's Close button in the AUTO window
        if not getattr(self, "_gone", False) and self.ids.get("kill"):
            self.core.click(self.ids["kill"])
        self.closed.emit()
        super().closeEvent(ev)

    def xpp_closed(self):
        """XPP destroyed its AUTO window."""
        self._gone = True
        self.close()
