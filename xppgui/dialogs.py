"""
Native dialogs for the questions XPP asks (menus, prompts, forms,
yes/no, messages, file names, check lists).

The core calls these on the XPP thread.  QtUI hands each request to the
GUI thread and blocks the XPP thread until the user answers, so from
XPP's point of view the call is as modal as its own X dialogs were.
"""
import os
import re
import threading

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtGui import QCursor, QAction
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QFileDialog, QFormLayout,
                               QHBoxLayout, QLabel, QLineEdit,
                               QMenu, QMessageBox, QRadioButton,
                               QScrollArea, QVBoxLayout, QWidget, QButtonGroup,
                               QWidgetAction)

from . import core as X


def clean_label(s, key=None):
    """Display form of XPP's menu labels, which mark the shortcut letter:
    '(R)ange' -> 'Range', 's(H)oot' -> 'Shoot', 'S(V)G' -> 'SVG',
    'phAsespace' (key a) -> 'Phasespace', 'DoPri(5)' -> 'DoPri5'."""
    out = []
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "(" and i + 2 < len(s) and s[i + 2] == ")":
            c = s[i + 1]
            prev = out[-1] if out else ""
            out.append(c.lower() if prev.islower() else c)
            i += 3
            continue
        out.append(ch)
        i += 1
    t = "".join(out).strip()
    if key and key.isalpha():
        k = key.upper()
        for j in range(1, len(t)):
            if t[j] == k and t[j - 1].islower():
                t = t[:j] + t[j].lower() + t[j + 1:]
                break
    t = t.replace("[Esc]-", "")
    return t[:1].upper() + t[1:] if t else s


def key_label(k):
    if k == "\x1b":
        return "Esc"
    if k == "\r":
        return "Enter"
    return k.upper() if k.isalpha() else k


class _MenuRow(QWidget):
    """A pop-up menu row: label, hint underneath, shortcut key on the right."""

    def __init__(self, label, key, hint, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 2, 8, 2)
        col = QVBoxLayout()
        col.setSpacing(0)
        a = QLabel(label)
        a.setObjectName("menuLabel")
        col.addWidget(a)
        if hint:
            h = QLabel(hint)
            h.setObjectName("menuHint")
            col.addWidget(h)
        lay.addLayout(col, 1)
        k = QLabel(key_label(key))
        k.setObjectName("keycap")
        k.setAlignment(Qt.AlignCenter)
        lay.addWidget(k)


def run_popup(title, items, keys, hints, default, pos=None, parent=None):
    """Show XPP's pop-up list as a menu; return the chosen key code or 27."""
    m = QMenu(parent)
    m.setObjectName("xppPopup")
    m.setToolTipsVisible(True)
    head = QAction(clean_label(title).strip() or "Menu", m)
    head.setEnabled(False)
    m.addAction(head)
    m.addSeparator()
    chosen = {}
    first = None
    for i, (label, key) in enumerate(zip(items, keys)):
        hint = hints[i] if i < len(hints) else ""
        act = QWidgetAction(m)
        row = _MenuRow(clean_label(label, key), key, hint)
        act.setDefaultWidget(row)
        act.setData(ord(key))
        m.addAction(act)
        chosen[key.lower()] = act
        if i == default:
            first = act
    # typing the key letter picks the entry, as in XPP
    def key_filter(ev, _m=m):
        return False
    m.installEventFilter(_KeyPicker(m, chosen))
    if first:
        m.setActiveAction(first)
    act = m.exec(pos or QCursor.pos())
    if act is None:
        return getattr(m, "_picked", 27)
    d = act.data()
    return int(d) if d is not None else 27


class _KeyPicker(QObject):
    def __init__(self, menu, mapping):
        super().__init__(menu)
        self.menu, self.mapping = menu, mapping

    def eventFilter(self, obj, ev):
        if ev.type() == ev.Type.KeyPress:
            t = ev.text()
            if t.lower() in self.mapping:
                self.menu._picked = int(self.mapping[t.lower()].data())
                self.menu.close()
                return True
            if len(t) == 1 and "!" <= t <= "~":
                # XPP takes any key as the answer, so a letter that is not in
                # the menu closes it (arrows, Enter and Space work the menu)
                self.menu._picked = ord(t)
                self.menu.close()
                return True
            if ev.key() == Qt.Key_Escape:
                self.menu._picked = 27
        return False


class _AnyKey(QObject):
    """XPP's message and yes/no boxes take any key as the answer: `answer`
    becomes its code (0 for keys without a character)."""

    MODIFIERS = (Qt.Key_Shift, Qt.Key_Control, Qt.Key_Alt, Qt.Key_Meta, Qt.Key_CapsLock,
                 Qt.Key_AltGr, Qt.Key_NumLock)

    def __init__(self, box, keys=""):
        super().__init__(box)
        self.box, self.keys, self.answer = box, keys or "", None
        # the system's own message box (macOS) would not show its keys to us
        box.setOption(QMessageBox.Option.DontUseNativeDialog, True)
        for w in [box] + box.buttons():
            w.installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() != ev.Type.KeyPress or ev.key() in self.MODIFIERS or \
                ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier):
            return False
        if self.answer is None and not ev.isAutoRepeat():
            t = ev.text()
            match = [c for c in self.keys if t and c.lower() == t.lower()]
            self.answer = ord((match or [t or "\0"])[0][0])
            self.box.done(0)
        return True


class _DialogKeys(QObject):
    """XPP's keys in its dialogs: in a form, Enter moves to the next field
    (wrapping round) and Tab accepts the whole form (swapped by XPP's
    -msstyle option); in one-field prompts and check lists both accept.
    Esc cancels (QDialog's own handling)."""

    def __init__(self, dialog, fields=(), ms_style=False):
        super().__init__(dialog)
        self.dialog = dialog
        self.fields = list(fields)
        self.ms_style = ms_style

    def watch(self, w):
        w.installEventFilter(self)
        if isinstance(w, QComboBox) and w.lineEdit() is not None:
            w.lineEdit().installEventFilter(self)

    def eventFilter(self, obj, ev):
        if ev.type() != ev.Type.KeyPress or ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            return False
        k = ev.key()
        if k not in (Qt.Key_Tab, Qt.Key_Return, Qt.Key_Enter):
            return False
        if len(self.fields) < 2:
            self.dialog.accept()          # one field or a check list: accept
            return True
        accept_key = (k in (Qt.Key_Return, Qt.Key_Enter)) if self.ms_style else (k == Qt.Key_Tab)
        if accept_key:
            self.dialog.accept()
        else:
            i = self._index(obj)
            nxt = self.fields[(i + 1) % len(self.fields)]
            nxt.setFocus(Qt.TabFocusReason)
            edit = nxt.lineEdit() if isinstance(nxt, QComboBox) else nxt
            if edit is not None:
                edit.selectAll()
        return True

    def _index(self, obj):
        # a field is a line edit or an editable drop-down; keys can arrive
        # at the drop-down or at the line edit inside it
        for i, f in enumerate(self.fields):
            if obj is f or (isinstance(f, QComboBox) and obj is f.lineEdit()):
                return i
        return -1


def _key_hint(form, ms_style):
    h = QLabel(("Enter: OK   ·   Tab: next field" if ms_style else
                "Enter: next field   ·   Tab: OK") + "   ·   Esc: cancel"
               if form else "Enter or Tab: OK   ·   Esc: cancel")
    h.setObjectName("subtle")
    return h


class Prompt(QDialog):
    """One value, as XPP's command-line prompts.  '%expr' is evaluated by
    XPP's calculator exactly as before."""

    def __init__(self, title, label, value, parent=None, ok="OK", cancel="Cancel"):
        super().__init__(parent)
        self.setWindowTitle(title or "XPPGUI")
        self.setObjectName("prompt")
        lay = QVBoxLayout(self)
        q = QLabel(label.strip().rstrip(":") if label else "")
        q.setObjectName("promptLabel")
        q.setWordWrap(True)
        lay.addWidget(q)
        self.edit = QLineEdit(value)
        self.edit.selectAll()
        self.edit.setMinimumWidth(320)
        lay.addWidget(self.edit)
        bb = QDialogButtonBox()
        bb.addButton(ok or "OK", QDialogButtonBox.AcceptRole)
        bb.addButton(cancel or "Cancel", QDialogButtonBox.RejectRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(_key_hint(False, False))
        lay.addWidget(bb)
        keys = _DialogKeys(self, [self.edit])
        keys.watch(self.edit)


class Form(QDialog):
    """XPP's multi-field boxes (Range integrate, AUTO numerics, ...)."""

    def __init__(self, title, names, values, lists, parent=None, ms_style=False):
        super().__init__(parent)
        self.setWindowTitle(title or "XPPGUI")
        self.setObjectName("form")
        outer = QVBoxLayout(self)
        h = QLabel(title)
        h.setObjectName("formTitle")
        outer.addWidget(h)
        inner = QWidget()
        grid = QFormLayout(inner)
        grid.setLabelAlignment(Qt.AlignRight)
        self.edits = []      # the line edits holding the values
        self.inputs = []     # the widgets that take focus (edit or drop-down)
        for i, (nm, val) in enumerate(zip(names, values)):
            choices = None
            label = nm
            if nm.startswith("*"):
                m = re.match(r"\*(\d+)(.*)", nm)
                if m:
                    choices = lists.get(int(m.group(1)))
                    label = m.group(2)
            if choices:
                w = QComboBox()
                w.setEditable(True)
                w.addItems(choices)
                w.setCurrentText(val)
                w.completer().setCaseSensitivity(Qt.CaseInsensitive)
                self.edits.append(w.lineEdit())
                self.inputs.append(w)
            else:
                w = QLineEdit(val)
                self.edits.append(w)
                self.inputs.append(w)
            grid.addRow(label.rstrip(":") + ":", w)
        if len(names) > 12:
            sc = QScrollArea()
            sc.setWidget(inner)
            sc.setWidgetResizable(True)
            sc.setMinimumHeight(420)
            outer.addWidget(sc)
        else:
            outer.addWidget(inner)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        outer.addWidget(_key_hint(len(self.edits) > 1, ms_style))
        outer.addWidget(bb)
        self.keys = _DialogKeys(self, self.inputs, ms_style)
        for e in self.inputs:
            self.keys.watch(e)
        if self.edits:
            self.edits[0].setFocus()
            self.edits[0].selectAll()

    def values(self):
        return [e.text() for e in self.edits]


class ChoiceDialog(QDialog):
    def __init__(self, title, names, checks, radio, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title or "XPPGUI")
        lay = QVBoxLayout(self)
        h = QLabel(title)
        h.setObjectName("formTitle")
        lay.addWidget(h)
        self.boxes = []
        group = QButtonGroup(self) if radio else None
        for nm, c in zip(names, checks):
            b = QRadioButton(nm) if radio else QCheckBox(nm)
            b.setChecked(bool(c))
            if group:
                group.addButton(b)
            lay.addWidget(b)
            self.boxes.append(b)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(_key_hint(False, False))
        lay.addWidget(bb)
        # Space toggles a box; Enter or Tab accepts
        self.keys = _DialogKeys(self, [])
        for b in self.boxes + bb.buttons():
            self.keys.watch(b)


class _Bridge(QObject):
    request = Signal(object)


class QtUI(X.HeadlessUI):
    """Answers the core's requests with Qt dialogs, on the GUI thread."""

    def __init__(self, win):
        self.win = win          # MainWindow
        self.core = None
        self._bridge = _Bridge()
        self._bridge.request.connect(self._on_request, Qt.QueuedConnection)

    # run fn on the GUI thread and wait for it
    def _gui(self, fn):
        if threading.current_thread() is threading.main_thread():
            return fn()
        box, done = [], threading.Event()
        self._bridge.request.emit((fn, box, done))
        done.wait()
        return box[0] if box else None

    @Slot(object)
    def _on_request(self, item):
        fn, box, done = item
        try:
            box.append(fn())
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            done.set()

    def _parent(self):
        return QApplication.activeWindow() or self.win

    # -- requests ----------------------------------------------------------
    def popup(self, q):
        q.result = self._gui(lambda: run_popup(q.title, q.items, q.keys[:q.n], q.hints,
                                               q.default, self.win.popup_pos(), self._parent()))

    def string(self, q):
        def ask():
            d = Prompt(self.win.windowTitle(), q.msg, q.value, self._parent())
            ok = d.exec() == QDialog.Accepted
            return ok, d.edit.text()
        ok, text = self._gui(ask)
        q.result = 1 if ok else 0
        if ok:
            q.value = text

    def sbox(self, q):
        lists = {}
        for nm in q.items:
            m = re.match(r"\*(\d+)", nm)
            if m:
                k = int(m.group(1))
                if k not in lists:
                    lists[k] = self.core.name_list(k) if 0 <= k <= 3 else None

        ms_style = bool(self.core.lib.xpp_ms_style())

        def ask():
            d = Form(q.title, q.items, q.values, lists, self._parent(), ms_style)
            ok = d.exec() == QDialog.Accepted
            return ok, d.values()
        ok, vals = self._gui(ask)
        if ok:
            q.values = vals
            q.result = X.DONE_ALL
        else:
            q.result = X.FORGET_ALL

    def two(self, q):
        def ask():
            mb = QMessageBox(self._parent())
            mb.setWindowTitle(q.title or "XPPGUI")
            mb.setText(q.msg)
            b1 = mb.addButton(clean_label(q.s1), QMessageBox.AcceptRole)
            b2 = mb.addButton(clean_label(q.s2), QMessageBox.RejectRole)
            codes = [ord(c) for c in q.keys[:2]] + [0, 0]    # some questions name one key only
            # as in XPP, only Y means yes: Enter, Esc and other keys do not
            mb.setDefaultButton(b2 if q.keys[:1] == "y" else b1)
            mb.setEscapeButton(b2)
            keys = _AnyKey(mb, q.keys)
            mb.exec()
            if keys.answer is not None:
                return keys.answer
            return codes[0] if mb.clickedButton() is b1 else codes[1]
        q.result = self._gui(ask)

    def respond(self, q):
        def ask():
            mb = QMessageBox(self._parent())
            mb.setWindowTitle("XPPGUI")
            mb.setText(q.msg)
            mb.addButton(clean_label(q.s1) or "OK", QMessageBox.AcceptRole)
            _AnyKey(mb)                       # any key closes it
            mb.exec()
        self._gui(ask)
        q.result = 0

    def dialog(self, q):
        def ask():
            d = Prompt(q.title, q.msg, q.value, self._parent(), q.s1, q.s2)
            ok = d.exec() == QDialog.Accepted
            return ok, d.edit.text()
        ok, text = self._gui(ask)
        q.result = X.DONE_ALL if ok else X.FORGET_ALL
        if ok:
            q.value = text

    def choice(self, q):
        def ask():
            d = ChoiceDialog(q.title, q.items, q.checks, q.default == 0, self._parent())
            ok = d.exec() == QDialog.Accepted
            return ok, [1 if b.isChecked() else 0 for b in d.boxes]
        ok, checks = self._gui(ask)
        if ok:
            q.checks = checks
            q.result = X.DONE_ALL
        else:
            q.result = X.FORGET_ALL

    def file(self, q):
        def ask():
            start = q.value or os.getcwd()
            pat = q.s1 or "*"
            filt = "%s (%s);;All files (*)" % (pat, pat) if pat != "*" else "All files (*)"
            dlg = QFileDialog(self._parent(), q.title or "File", start, filt)
            dlg.setFileMode(QFileDialog.AnyFile)
            dlg.setOption(QFileDialog.DontConfirmOverwrite, True)
            dlg.setAcceptMode(QFileDialog.AcceptOpen)
            if os.path.isdir(start):
                dlg.setDirectory(start)
            else:
                dlg.setDirectory(os.path.dirname(os.path.abspath(start)))
                dlg.selectFile(os.path.basename(start))
            if dlg.exec() == QDialog.Accepted and dlg.selectedFiles():
                return dlg.selectedFiles()[0]
            return None
        path = self._gui(ask)
        if path:
            # relative where possible: XPP has little room for file names
            here = os.path.join(os.getcwd(), "")
            q.value = path[len(here):] if path.startswith(here) else path
            q.result = 1
        else:
            q.result = 0

    def log(self, text):
        self.win.log.append(text)

    def console(self, text):
        self.win.log.append(text)

    def bell(self):
        self.win.bell_signal.emit()

    def message(self, text, win):
        self.win.banner_signal.emit(text, int(win))

    def window_gone(self, win):
        self.win.gone_signal.emit(int(win))

    def open_url(self, target, edit):
        self.win.open_signal.emit(target, int(edit))

    def exited(self, code):
        self.win.exit_signal.emit(int(code))

    def idle(self):
        snap = self.win.collect_snapshot()   # on the XPP thread
        self.win.idle_signal.emit(snap)
