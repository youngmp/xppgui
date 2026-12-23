"""
Side panels: the windows behind XPP's top buttons (ICs, BCs, Delay,
Param, Eqns, Data), the three parameter sliders, and the log.

Every button here performs the action of XPP's button of the same name
(Ok, Cancel, Default, Go, xvt, pp, arry, the browser's Find/Get/...),
by calling into XPP on its own thread.  The panels repaint from a
snapshot XPP hands over whenever it becomes idle.
"""
from PySide6.QtCore import Qt, Signal, QTimer, QAbstractTableModel, QModelIndex
from PySide6.QtGui import QFont, QColor, QBrush
from PySide6.QtWidgets import (QAbstractItemDelegate, QAbstractItemView, QCheckBox, QComboBox, QFrame,
                               QGridLayout, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QSlider,
                               QTableView, QTableWidget, QTableWidgetItem,
                               QToolButton, QVBoxLayout, QWidget, QSizePolicy,
                               QStyledItemDelegate, QTabWidget)

from .render import mono_family

IC, PAR, BC, DELAY = 0, 1, 2, 3
_TITLES = {IC: "Initial conditions", PAR: "Parameters", BC: "Boundary conditions",
           DELAY: "Delay initial data"}


def _button(text, tip="", primary=False):
    b = QPushButton(text)
    b.setToolTip(tip)
    if primary:
        b.setObjectName("primary")
    b.setCursor(Qt.PointingHandCursor)
    return b


class _FieldKeys(QStyledItemDelegate):
    """XPP's keys in the value fields: Enter sets the value and goes to the
    next field, Tab applies all of them, Esc leaves (Enter and Tab are
    swapped by -msstyle).  Tab and Esc give the keyboard back to the plot."""

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.row = None          # the row being edited

    def createEditor(self, parent, option, index):
        ed = super().createEditor(parent, option, index)
        self.row = index.row() if ed else None
        return ed

    def destroyEditor(self, ed, index):
        if self.row == index.row():
            self.row = None
        super().destroyEditor(ed, index)

    def eventFilter(self, ed, ev):
        enter = ev.type() == ev.Type.KeyPress and ev.key() in (Qt.Key_Return, Qt.Key_Enter)
        tab = ev.type() == ev.Type.KeyPress and ev.key() == Qt.Key_Tab
        esc = ev.type() == ev.Type.KeyPress and ev.key() == Qt.Key_Escape
        if not (enter or tab or esc):
            return super().eventFilter(ed, ev)
        row = self.row
        if esc:
            self.closeEditor.emit(ed, QAbstractItemDelegate.EndEditHint.RevertModelCache)
            self.panel.main.canvas.setFocus()
            return True
        self.commitData.emit(ed)
        self.closeEditor.emit(ed, QAbstractItemDelegate.EndEditHint.NoHint)
        if enter != bool(self.panel.core.lib.xpp_ms_style()):
            self.panel._set_and_next(row)
        else:
            self.panel._apply(False)
            self.panel.main.canvas.setFocus()
        return True


class BoxPanel(QWidget):
    """The ICs / Param / BCs / Delay windows as an editable table."""

    def __init__(self, main, kind):
        super().__init__()
        self.main, self.core, self.kind = main, main.core, kind
        self._rows = []
        self._editing = False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        top = QHBoxLayout()
        self.filter = QLineEdit()
        self.filter.setPlaceholderText("Filter…")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._apply_filter)
        top.addWidget(self.filter)
        lay.addLayout(top)
        cols = 3 if kind == IC else 2
        self.table = QTableWidget(0, cols)
        hdr = ["Variable", "Value", "Plot"] if kind == IC else \
            ["Parameter", "Value"] if kind == PAR else ["Variable", "Condition" if kind == BC else "Initial data"]
        self.table.setHorizontalHeaderLabels(hdr)
        self.table.verticalHeader().setVisible(False)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        if kind == IC:
            self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
            self.table.horizontalHeaderItem(2).setToolTip(
                "Mark variables for the xvt / pp / arry buttons")
        self.table.setAlternatingRowColors(True)
        self.table.setEditTriggers(QAbstractItemView.AllEditTriggers)
        self.table.itemChanged.connect(self._changed)
        self.fields = _FieldKeys(self)
        self.table.setItemDelegate(self.fields)
        self.table.installEventFilter(self)
        mono = QFont(mono_family())
        self.table.setFont(mono)
        lay.addWidget(self.table, 1)

        btns = QGridLayout()
        btns.setSpacing(4)
        self.b_ok = _button("Ok", "Apply the edited values")
        self.b_go = _button("Go", "Apply and integrate", primary=True)
        self.b_cancel = _button("Cancel", "Discard edits")
        self.b_def = _button("Default", "Restore the values in the ode file")
        self.b_ok.clicked.connect(lambda: self._apply(False))
        self.b_go.clicked.connect(lambda: self._apply(True))
        self.b_cancel.clicked.connect(self._cancel)
        self.b_def.clicked.connect(self._default)
        row = [self.b_go, self.b_ok, self.b_cancel]
        if kind in (IC, PAR):
            row.append(self.b_def)
        for i, b in enumerate(row):
            btns.addWidget(b, 0, i)
        if kind == IC:
            for i, (t, tip) in enumerate([("xvt", "Plot marked variables against time"),
                                         ("pp", "Phase plane of the two marked variables"),
                                         ("arry", "Array plot of the marked range")]):
                b = _button(t, tip)
                b.clicked.connect(lambda _=False, k=i: self._plot(k))
                btns.addWidget(b, 1, i)
        lay.addLayout(btns)
        self._dirty = {}

    def set_rows(self, rows, checks=None):
        """rows: [(name, value)] from XPP."""
        if self._editing:
            return
        self._editing = True
        self.table.blockSignals(True)
        if len(rows) != self.table.rowCount():
            self.table.setRowCount(len(rows))
        for i, (nm, val) in enumerate(rows):
            it = self.table.item(i, 0)
            if it is None:
                it = QTableWidgetItem()
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                self.table.setItem(i, 0, it)
            it.setText(nm)
            v = self.table.item(i, 1)
            if v is None:
                v = QTableWidgetItem()
                self.table.setItem(i, 1, v)
            # leave alone what is being typed
            if i not in self._dirty and i != self.fields.row:
                v.setText(val)
                v.setForeground(QBrush())
            if self.kind == IC:
                c = self.table.item(i, 2)
                if c is None:
                    c = QTableWidgetItem()
                    c.setFlags(Qt.ItemIsEnabled | Qt.ItemIsUserCheckable)
                    self.table.setItem(i, 2, c)
                c.setCheckState(Qt.Checked if checks and checks[i] else Qt.Unchecked)
        self.table.blockSignals(False)
        self._editing = False
        self._rows = rows
        self._apply_filter(self.filter.text())

    def _apply_filter(self, text):
        t = text.lower()
        for i in range(self.table.rowCount()):
            it = self.table.item(i, 0)
            self.table.setRowHidden(i, bool(t) and (it is None or t not in it.text().lower()))

    def _changed(self, item):
        if self._editing:
            return
        r, c = item.row(), item.column()
        if c == 1:
            self._dirty[r] = item.text()
            item.setForeground(QBrush(QColor("#c77d00")))
        elif c == 2 and self.kind == IC:
            v = 1 if item.checkState() == Qt.Checked else 0
            self.core.run(lambda r=r, v=v: self.core.lib.xpp_ic_set_checked(r, v))

    def eventFilter(self, obj, ev):
        # a value is selected but not being typed in
        if obj is self.table and ev.type() == ev.Type.KeyPress and self.fields.row is None:
            if ev.key() == Qt.Key_Escape:
                self.main.canvas.setFocus()
                return True
        return super().eventFilter(obj, ev)

    def _set_and_next(self, row):
        text = self._dirty.pop(row, None)
        if text is not None:
            s = text.encode("latin-1", "replace")
            self.table.item(row, 1).setForeground(QBrush())
            self._dirty.pop(row, None)
            self.core.run(lambda: self.core.lib.xpp_box_commit(self.kind, row, s))
        n = self.table.rowCount()
        for r in [(row + k) % n for k in range(1, n + 1)]:
            if not self.table.isRowHidden(r):
                self.table.setCurrentCell(r, 1)      # this alone starts editing, if r is new
                if self.fields.row != r:
                    self.table.editItem(self.table.item(r, 1))
                return

    def _apply(self, go):
        edits = dict(self._dirty)
        self._dirty.clear()
        kind = self.kind

        def work():
            for i, s in edits.items():
                self.core.lib.xpp_box_set(kind, i, s.encode("latin-1", "replace"))
            self.core.lib.xpp_box_apply(kind, 1 if go else 0)
        self.core.run(work)

    def _cancel(self):
        self._dirty.clear()
        self.main.request_refresh()

    def _default(self):
        self._dirty.clear()
        self.core.run(lambda: self.core.lib.xpp_box_default(self.kind))

    def _plot(self, k):
        self.core.run(lambda: self.core.lib.xpp_ic_plot(k))


class SliderRow(QFrame):
    """One of XPP's three parameter sliders."""

    def __init__(self, main, index):
        super().__init__()
        self.main, self.core, self.index = main, main.core, index
        self.setObjectName("sliderRow")
        self._state = None
        self._busy = False
        self._pending = None
        lay = QGridLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setHorizontalSpacing(6)
        self.name = QComboBox()
        self.name.setEditable(True)
        self.name.setMinimumWidth(90)
        self.name.lineEdit().setPlaceholderText("parameter")
        self.lo = QLineEdit()
        self.hi = QLineEdit()
        for e in (self.lo, self.hi):
            e.setFixedWidth(58)
        self.lo.setPlaceholderText("low")
        self.hi.setPlaceholderText("high")
        self.value = QLabel("")
        self.value.setObjectName("sliderValue")
        self.value.setMinimumWidth(70)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 1000)
        self.slider.setEnabled(False)
        self.go = QToolButton()
        self.go.setText("Go")
        self.go.setToolTip("Integrate with the slider's value")
        self.set = QToolButton()
        self.set.setText("Set")
        self.set.setToolTip("Attach the slider to this parameter or variable with this range")
        lay.addWidget(self.name, 0, 0)
        lay.addWidget(self.value, 0, 1, 1, 1, Qt.AlignRight)
        lay.addWidget(self.set, 0, 2)
        lay.addWidget(self.go, 0, 3)
        lay.addWidget(self.lo, 1, 0, Qt.AlignLeft)
        lay.addWidget(self.slider, 1, 1)
        lay.addWidget(self.hi, 1, 2, 1, 2)
        lay.setColumnStretch(1, 1)
        lay.setVerticalSpacing(2)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)
        self.set.clicked.connect(self._set)
        self.name.activated.connect(lambda _i: self._set())
        self.go.clicked.connect(lambda: self.core.run(lambda: self.core.lib.xpp_slider_go(self.index)))
        self.slider.sliderMoved.connect(self._moved)
        self.slider.sliderReleased.connect(self._released)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self._flush)

    def set_names(self, names):
        cur = self.name.currentText()
        if [self.name.itemText(i) for i in range(self.name.count())] != names:
            self.name.blockSignals(True)
            self.name.clear()
            self.name.addItems(names)
            self.name.setCurrentText(cur)
            self.name.blockSignals(False)

    def set_state(self, s):
        self._state = s
        if self.slider.isSliderDown():
            return
        self.slider.setEnabled(s["use"])
        if s["use"]:
            # keep what the user has typed but not Set yet
            if not self.name.lineEdit().isModified():
                self.name.setCurrentText(s["name"])
            if not self.lo.isModified():
                self.lo.setText("%g" % s["lo"])
            if not self.hi.isModified():
                self.hi.setText("%g" % s["hi"])
            self.value.setText("%.6g" % s["val"])
            span = s["hi"] - s["lo"]
            pos = int(round(1000 * (s["val"] - s["lo"]) / span)) if span else 0
            self.slider.blockSignals(True)
            self.slider.setValue(pos)
            self.slider.blockSignals(False)
        else:
            self.value.setText("")

    def _val(self, pos):
        s = self._state
        return s["lo"] + (s["hi"] - s["lo"]) * pos / 1000.0

    def _set(self):
        name = self.name.currentText().strip()
        try:
            lo = float(self.lo.text() or 0)
            hi = float(self.hi.text() or 1)
        except ValueError:
            self.main.flash("Low and high must be numbers")
            return
        for e in (self.name.lineEdit(), self.lo, self.hi):
            e.setModified(False)
        cur = self._state["val"] if self._state and self._state["use"] and \
            self._state["name"].lower() == name.lower() else None
        i = self.index

        def work():
            v = cur
            if v is None:
                import ctypes as C
                z = C.c_double()
                if self.core.lib.xpp_get_value(name.encode(), C.byref(z)) == 1:
                    v = z.value
                else:
                    v = (lo + hi) / 2
            v = min(max(v, lo), hi)
            r = self.core.lib.xpp_slider_set(i, name.encode(), lo, hi, v)
            if r == -1:
                self.main.flash_signal.emit("Not a parameter or variable!")
            elif r == -2:
                self.main.flash_signal.emit("Need low <= value <= high")
        self.core.run(work)

    def _moved(self, pos):
        if not self._state or not self._state["use"]:
            return
        v = self._val(pos)
        self.value.setText("%.6g" % v)
        self._pending = v
        if not self._timer.isActive():
            self._timer.start()

    def _flush(self):
        # XPP re-integrates on every slider motion; coalesce so it keeps up
        if self._pending is None:
            return
        if not self.core.idle_event.is_set():
            self._timer.start()
            return
        v, self._pending = self._pending, None
        self.core.run(lambda: self.core.lib.xpp_slider_move(self.index, v, 1))

    def _released(self):
        v = self._val(self.slider.value())
        self._pending = None
        self.core.run(lambda: self.core.lib.xpp_slider_move(self.index, v, 0))


class SliderPanel(QWidget):
    def __init__(self, main):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 4, 6, 4)
        lay.setSpacing(8)
        self.rows = [SliderRow(main, i) for i in range(3)]
        for r in self.rows:
            lay.addWidget(r, 1)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Maximum)

    def update_from(self, snap):
        names = [n for n, _ in snap.get("params", [])] + [n for n, _ in snap.get("ics", [])]
        for r, s in zip(self.rows, snap.get("sliders", [])):
            r.set_names(names)
            r.set_state(s)


class EquationsPanel(QWidget):
    def __init__(self, main):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        tabs = QTabWidget()
        tabs.setDocumentMode(True)
        self.eqs = QPlainTextEdit()
        self.eqs.setReadOnly(True)
        self.src = QPlainTextEdit()
        self.src.setReadOnly(True)
        f = QFont(mono_family())
        self.eqs.setFont(f)
        self.src.setFont(f)
        self.eqs.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.src.setLineWrapMode(QPlainTextEdit.NoWrap)
        tabs.addTab(self.eqs, "Equations")
        tabs.addTab(self.src, "Source")
        lay.addWidget(tabs)
        self._last = None

    def update_from(self, snap):
        key = (tuple(snap.get("equations", [])), tuple(snap.get("source", [])))
        if key != self._last:
            self._last = key
            self.eqs.setPlainText("\n".join(key[0]))
            self.src.setPlainText("\n".join(key[1]))


class _DataModel(QAbstractTableModel):
    def __init__(self):
        super().__init__()
        self.names, self.cols, self.rows = [], [], 0
        self.mark = None

    def set_data(self, names, cols):
        self.beginResetModel()
        self.names, self.cols = names, cols
        self.rows = max((len(c) for c in cols), default=0)
        self.endResetModel()

    def rowCount(self, p=QModelIndex()):
        return 0 if p.isValid() else self.rows

    def columnCount(self, p=QModelIndex()):
        return 0 if p.isValid() else len(self.cols)

    def data(self, idx, role=Qt.DisplayRole):
        if role == Qt.DisplayRole:
            c = self.cols[idx.column()]
            return "%.6g" % c[idx.row()] if idx.row() < len(c) else ""
        if role == Qt.TextAlignmentRole:
            return int(Qt.AlignRight | Qt.AlignVCenter)
        if role == Qt.BackgroundRole and self.mark is not None and idx.row() == self.mark:
            return QBrush(QColor(42, 157, 143, 60))
        return None

    def headerData(self, s, o, role=Qt.DisplayRole):
        if role != Qt.DisplayRole:
            return None
        if o == Qt.Horizontal:
            return self.names[s] if s < len(self.names) else ""
        return str(s)


class DataPanel(QWidget):
    """XPP's data browser."""

    ACTIONS = [("find", "Find", "Find the row where a column is closest to a value"),
               ("get", "Get", "Use the top row as initial conditions"),
               ("replace", "Replace", "Replace a column by a formula"),
               ("unreplace", "Unreplace", "Undo the last replace"),
               ("first", "First", "Mark the top row as the first to restore"),
               ("last", "Last", "Mark the top row as the last to restore"),
               ("restore", "Restore", "Redraw the marked range"),
               ("write", "Write", "Save the data to a file"),
               ("load", "Load", "Read data from a file"),
               ("addcol", "Add col", "Add a column given by a formula"),
               ("delcol", "Del col", "Delete a column"),
               ("table", "Table", "Make a lookup table from a column")]

    # the keys of XPP's data browser window
    KEYS = {"f": "find", "g": "get", "p": "replace", "u": "unreplace", "s": "first", "e": "last",
            "r": "restore", "w": "write", "l": "load", "a": "addcol", "d": "delcol", "t": "table"}

    def __init__(self, main):
        super().__init__()
        self.main, self.core = main, main.core
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        bar = QGridLayout()
        bar.setSpacing(4)
        for i, (a, t, tip) in enumerate(self.ACTIONS):
            key = next(k for k, v in self.KEYS.items() if v == a)
            b = _button(t, "%s  [%s]" % (tip, key.upper()))
            b.clicked.connect(lambda _=False, a=a: self._action(a))
            bar.addWidget(b, i // 6, i % 6)
        lay.addLayout(bar)
        self.model = _DataModel()
        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setFont(QFont(mono_family()))
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SingleSelection)
        self.view.horizontalHeader().setDefaultSectionSize(96)
        self.view.verticalHeader().setDefaultSectionSize(20)
        self.view.clicked.connect(self._pick)
        self.view.installEventFilter(self)
        lay.addWidget(self.view, 1)
        self.status = QLabel("")
        self.status.setObjectName("subtle")
        lay.addWidget(self.status)
        self._key = None

    def eventFilter(self, obj, ev):
        if obj is self.view and ev.type() == ev.Type.KeyPress and self._browser_key(ev):
            return True
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev):          # keys the buttons above do not use
        if not self._browser_key(ev):
            super().keyPressEvent(ev)

    def _browser_key(self, ev):
        """While the data has the keyboard, XPP's data browser keys work.
        Other letters do nothing there, and Esc goes back to the plot."""
        if ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return False
        if ev.key() == Qt.Key_Escape:
            self.main.canvas.setFocus()
            return True
        t = ev.text().lower()
        if t in self.KEYS and t:
            self._action(self.KEYS[t])
        return len(t) == 1 and "!" <= t <= "~"

    def _pick(self, idx):
        r = idx.row()
        self.core.run(lambda: self.core.lib.xpp_browser_set_row0(r))
        self.model.mark = r

    def _action(self, a):
        sel = self.view.selectionModel().selectedRows()
        r = sel[0].row() if sel else None

        def work():
            if r is not None:
                self.core.lib.xpp_browser_set_row0(r)
            self.core.lib.xpp_browser_action(a.encode())
        self.core.run(work)

    def update_from(self, snap):
        b = snap.get("browser")
        if not b:
            return
        key = (b["serial"], b["rows"], b["cols"])
        if key != self._key:
            self._key = key
            self.model.set_data(b["names"], b["data"])
        self.model.mark = b["row0"]
        self.status.setText("%d rows × %d columns · top row %d" % (b["rows"], b["cols"], b["row0"]))
        if b["row0"] < self.model.rows:
            self.view.scrollTo(self.model.index(b["row0"], 0), QAbstractItemView.PositionAtTop)


class ConsolePanel(QWidget):
    """The terminal XPP used to print to: everything XPP and AUTO write
    to stdout/stderr, in order.  Collapses to its header bar."""

    toggled = Signal(bool)          # True = expanded

    def __init__(self):
        super().__init__()
        self.expanded = True
        self._unread = 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.header = QFrame()
        self.header.setObjectName("consoleHeader")
        hl = QHBoxLayout(self.header)
        hl.setContentsMargins(6, 2, 6, 2)
        hl.setSpacing(4)
        self.toggle_btn = QToolButton()
        self.toggle_btn.setObjectName("consoleToggle")
        self.toggle_btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.toggle_btn.setToolTip("Show or hide the console (Ctrl+`)")
        self.toggle_btn.clicked.connect(lambda: self.set_expanded(not self.expanded))
        hl.addWidget(self.toggle_btn)
        self.badge = QLabel("")
        self.badge.setObjectName("consoleBadge")
        self.badge.hide()
        hl.addWidget(self.badge)
        hl.addStretch(1)
        self.find = QLineEdit()
        self.find.setPlaceholderText("Find…")
        self.find.setClearButtonEnabled(True)
        self.find.setFixedWidth(180)
        self.find.returnPressed.connect(self._find_next)
        hl.addWidget(self.find)
        self.follow = QCheckBox("Follow")
        self.follow.setChecked(True)
        self.follow.setToolTip("Keep the newest output in view")
        hl.addWidget(self.follow)
        for text, tip, fn in (("Copy", "Copy all output", self._copy),
                              ("Save…", "Save the output to a text file", self._save),
                              ("Clear", "Clear the console", self.clear)):
            b = QToolButton()
            b.setText(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            hl.addWidget(b)
        self.tools = [self.find, self.follow] + [hl.itemAt(i).widget() for i in range(hl.count() - 3, hl.count())]
        outer.addWidget(self.header)

        self.text = QPlainTextEdit()
        self.text.setObjectName("console")
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.NoWrap)
        f = QFont(mono_family())
        f.setPointSizeF(max(8.0, f.pointSizeF() - 0.5))
        self.text.setFont(f)
        self.text.setMaximumBlockCount(50000)
        self.text.setUndoRedoEnabled(False)
        outer.addWidget(self.text, 1)

        self._buf = []
        self._t = QTimer(self)
        self._t.setInterval(60)
        self._t.timeout.connect(self._flush)
        self._t.start()
        self._update_header()

    # output arrives from other threads through append()
    def append(self, s):
        self._buf.append(s)

    def _flush(self):
        if not self._buf:
            return
        s = "".join(self._buf).replace("\r\n", "\n").replace("\r", "\n")
        self._buf.clear()
        bar = self.text.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 2
        c = self.text.textCursor()
        c.movePosition(c.MoveOperation.End)
        c.insertText(s)
        if self.follow.isChecked() or at_end:
            bar.setValue(bar.maximum())
        if not self.expanded:
            self._unread += s.count("\n") or 1
            self._update_header()

    def clear(self):
        self.text.clear()
        self._unread = 0
        self._update_header()

    def set_expanded(self, on):
        self.expanded = bool(on)
        self.text.setVisible(self.expanded)
        for w in self.tools:
            w.setVisible(self.expanded)
        if self.expanded:
            self._unread = 0
            bar = self.text.verticalScrollBar()
            bar.setValue(bar.maximum())
        self._update_header()
        self.toggled.emit(self.expanded)

    def _update_header(self):
        self.toggle_btn.setText(("▾  " if self.expanded else "▸  ") + "Console")
        if self._unread and not self.expanded:
            self.badge.setText("%d new line%s" % (self._unread, "" if self._unread == 1 else "s"))
            self.badge.show()
        else:
            self.badge.hide()

    def _find_next(self):
        t = self.find.text()
        if not t:
            return
        if not self.text.find(t):
            c = self.text.textCursor()
            c.movePosition(c.MoveOperation.Start)
            self.text.setTextCursor(c)
            self.text.find(t)
        self.follow.setChecked(False)

    def _copy(self):
        from PySide6.QtWidgets import QApplication
        QApplication.clipboard().setText(self.text.toPlainText())

    def _save(self):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, "Save console output", "xppgui-output.txt",
                                              "Text files (*.txt);;All files (*)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.text.toPlainText())

    def header_height(self):
        return self.header.sizeHint().height()


# kept for anything that still refers to the old name
LogPanel = ConsolePanel
