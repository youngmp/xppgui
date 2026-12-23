"""
The AUTO window (File > Auto).

XPP builds its AUTO window out of X windows: a column of buttons, the
bifurcation-diagram canvas, a stability circle, an info line and a hint
line.  Here the buttons are native and press XPP's own buttons (so XPP's
handlers run exactly as before), while the canvas, stability circle and
info line show what XPP draws into them.  Clicks and keys on the diagram
go to XPP, which is how Grab, point picking and the arrow-key traversal
work.

On the right is a list of the special points; clicking one grabs it.  Under
the diagram a notice explains why a run ended early, with what can be done
about it.  These are not part of XPP (see core/auto_help.c).
"""
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QDialogButtonBox, QFrame,
                               QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QMainWindow, QPushButton, QSizePolicy, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from . import core as X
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


VERDICTS = {0: "fails again", 1: "gets past the point", 2: "creeps forward only",
            3: "only goes back along the branch"}


def _table(headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectRows)
    t.setSelectionMode(QAbstractItemView.SingleSelection)
    return t


def _fill(table, rows):
    table.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, text in enumerate(row):
            table.setItem(i, j, QTableWidgetItem(text))
    table.resizeColumnsToContents()


class RemedyDialog(QDialog):
    """What xpp_auto_diagnose() found.  `choice` is the remedy to use."""

    def __init__(self, results, pname, parent=None):
        super().__init__(parent)
        self.setWindowTitle("What helps against this MX")
        self.choice = None
        self.results = results
        good = [r for r in results if r[2] == 1]
        lay = QVBoxLayout(self)
        if good:
            text = ("Each setting was tried from the MX point for a short run, which was then removed "
                    "from the diagram. Choose one to go on with.")
        else:
            text = ("None of these settings gets past the point. If the branch should not end here, "
                    "compute it again from its start with a larger Ntst: a mesh that is too coarse "
                    "also spoils the points before this one.")
        label = QLabel(text)
        label.setWordWrap(True)
        lay.addWidget(label)
        self.table = _table(["Setting", "Result", "Steps", pname + " reached"])
        _fill(self.table, [(r[4], VERDICTS[r[2]], str(r[1]), "%.7g" % r[3]) for r in results])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        lay.addWidget(self.table)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        self.use = bb.addButton("Use and go on", QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self._use)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.table.itemSelectionChanged.connect(self._selected)
        if good:
            self.table.selectRow(results.index(good[0]))
        self._selected()
        self.resize(640, 420)

    def _selected(self):
        r = self.table.currentRow()
        self.use.setEnabled(0 <= r < len(self.results) and self.results[r][2] == 1)

    def _use(self):
        self.choice = self.results[self.table.currentRow()][0]
        self.accept()


class AutoWindow(QMainWindow):
    closed = Signal()
    diagnosed = Signal(object)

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
        self.b_undo = QPushButton("Undo run")
        self.b_undo.setToolTip("Remove the points of the last run from the diagram")
        self.b_undo.clicked.connect(lambda: self._do(self.core.lib.xpp_auto_undo))
        self.b_reverse = QPushButton("Other way")
        self.b_reverse.setToolTip("Do the last run again from its first point, in the other direction")
        self.b_reverse.clicked.connect(lambda: self._do(self.core.lib.xpp_auto_reverse))
        for b in (self.b_undo, self.b_reverse):
            b.setEnabled(False)
            sv.addWidget(b)
        sv.addSpacing(8)
        self.stab = XCanvas(self.core, roots=[], toplevel=True)
        self.stab.fit = True          # center XPP's circle whatever its size
        self.stab.setFixedSize(112, 112)
        self.stab.setFocusPolicy(Qt.NoFocus)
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
        self.info.setFocusPolicy(Qt.NoFocus)
        self.info.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        right.addWidget(self.info)
        right.addWidget(self._build_notice())
        self.hint = QLabel("")
        self.hint.setObjectName("subtle")
        right.addWidget(self.hint)
        h.addLayout(right, 1)

        points = QVBoxLayout()
        title = QLabel("SPECIAL POINTS")
        title.setObjectName("sideTitle")
        points.addWidget(title)
        self.points = _table(["Type", "Lab", "Par"])
        self.points.setFixedWidth(230)
        self.points.setFocusPolicy(Qt.NoFocus)      # keys belong to the diagram
        self.points.setToolTip("Click a point to grab it; then press Run")
        self.points.cellClicked.connect(self._pick)
        points.addWidget(self.points, 1)
        h.addLayout(points)
        self._labels = None
        self._serial = None
        self._state = {}
        self.diagnosed.connect(self._show_remedies)
        self.setCentralWidget(central)
        self.resize(1300, 720)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(150)
        self._resize_timer.timeout.connect(self._send_resize)
        self._want = None
        self.canvas.setFocus()

    def keyPressEvent(self, ev):
        """Keys work in the whole AUTO window, not only on the diagram."""
        if self.canvas.hasFocus():
            super().keyPressEvent(ev)
        else:
            self.canvas.keyPressEvent(ev)

    # ---- special points, undo, notice ------------------------------------
    def _build_notice(self):
        self.notice = QFrame()
        self.notice.setObjectName("autoNotice")
        lay = QVBoxLayout(self.notice)
        self.notice_text = QLabel("")
        self.notice_text.setWordWrap(True)
        self.notice_text.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.notice_text)
        row = QHBoxLayout()
        self.b_helps = QPushButton("What helps?")
        self.b_helps.setToolTip("Try several numerics settings from this point and show which get past it")
        self.b_helps.clicked.connect(self._diagnose)
        self.b_homoclinic = QPushButton("Follow the homoclinic orbit in two parameters…")
        self.b_homoclinic.clicked.connect(self._homoclinic)
        dismiss = QPushButton("Dismiss")
        dismiss.clicked.connect(self.notice.hide)
        for b in (self.b_helps, self.b_homoclinic, dismiss):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.notice.hide()
        return self.notice

    def update_from(self, state):
        """state: Core.auto_state(), whenever XPP becomes idle."""
        self._state = state
        self.b_undo.setEnabled(state["can_undo"])
        self.b_reverse.setEnabled(state["can_reverse"])
        main = state["pars"][state["main"]] if state["main"] < len(state["pars"]) else "Par"
        key = (main, state["labels"])
        if key != self._labels:
            self._labels = key
            self.points.setHorizontalHeaderLabels(["Type", "Lab", main])
            _fill(self.points, [(l[2], str(l[3]), "%.6g" % l[5]) for l in state["labels"]])
            for i, l in enumerate(state["labels"]):
                tip = "branch %d, point %d, %s" % (l[0], l[1], "stable" if l[4] else "unstable")
                if l[7]:
                    tip += ", period %.6g" % l[7]
                for j in range(3):
                    self.points.item(i, j).setToolTip(tip)
        if state["serial"] != self._serial:
            self._serial = state["serial"]
            self._show_notice(state)

    def _show_notice(self, state):
        text = state["text"]
        hom = state["infinite"] and state["end"].startswith("HOM")
        if state["infinite"] and state["end"].startswith("SNIC"):
            text += "\nIt is a SNIC (saddle-node on an invariant circle). In two parameters, follow the " \
                    "fold (LP) of the equilibria at the same place."
        elif hom:
            text += "\nIt is probably a homoclinic orbit: the last orbits pass close to a saddle."
        self.notice_text.setText(text)
        self.b_helps.setVisible(state["kind"] == X.AUTO_MX and not state["infinite"])
        self.b_homoclinic.setVisible(hom and len(state["pars"]) > 1)
        self.notice.setVisible(bool(text))

    def _do(self, fn):
        self.core.run(fn)
        self.canvas.setFocus()

    def _pick(self, row, _col):
        labels = self._state.get("labels", [])
        if row < len(labels):
            self._do(lambda: self.core.lib.xpp_auto_grab(labels[row][3]))

    def _diagnose(self):
        self.b_helps.setEnabled(False)
        self.main.flash("Trying settings… (Esc stops)")
        self.core.run(lambda: self.diagnosed.emit(self.core.auto_diagnose()))
        self.canvas.setFocus()

    def _show_remedies(self, results):
        self.b_helps.setEnabled(True)
        if not results:
            return
        d = RemedyDialog(results, self._labels[0], self)
        if d.exec() == QDialog.Accepted and d.choice is not None:
            self._do(lambda: self.core.lib.xpp_auto_remedy(d.choice))

    def _homoclinic(self):
        pars, main = self._state["pars"], self._state["main"]
        others = [p for i, p in enumerate(pars) if i != main]
        name, ok = QInputDialog.getItem(self, "Homoclinic orbit", "Second parameter:", others, 0, False)
        if ok:
            self._do(lambda: self.core.lib.xpp_auto_homoclinic(pars.index(name)))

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
