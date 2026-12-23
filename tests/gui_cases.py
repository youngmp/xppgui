"""
The checks behind test_gui.py: the real window on Qt's offscreen platform.
python tests/gui_cases.py NAME FOLDER
"""
import os
import sys
import threading
import time
import traceback
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import driver  # noqa: E402  (sets sys.path)
from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QLineEdit  # noqa: E402

DECAY = "x'=a-x\npar a=1,b=2\ninit x=1\n@ total=5\ndone\n"


class Gui:
    """The test runs beside Qt's event loop; gui(fn) runs fn inside it."""

    def __init__(self, window):
        self.w, self.core, self.gui = window, window.core, window.ui._gui

    def idle(self, timeout=60):
        assert self.core.wait_idle(timeout), "XPP did not come back"
        time.sleep(.2)
        self.gui(lambda: None)

    def until(self, fn, what, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            r = self.gui(fn)
            if r:
                return r
            time.sleep(.05)
        raise AssertionError("no " + what)

    def dialog(self):
        return self.until(QApplication.activeModalWidget, "dialog")

    def keys(self, *keys):
        self.gui(lambda: self.w.send_keys(list(keys)))
        self.idle()


def panel_cancel(g, folder):
    p = g.w.panels["par"]
    g.gui(lambda: p.table.item(0, 1).setText("99"))
    g.gui(p.b_cancel.click)
    g.idle()
    assert g.gui(lambda: p.table.item(0, 1).text()) == "1"
    g.gui(lambda: p.table.item(0, 1).setText("3"))
    g.gui(p.b_ok.click)
    g.idle()
    assert g.core.call(lambda: g.core.box(1))[0] == ("a", "3")


def _type(g, key, widget=None):
    """A real key press, where the keyboard focus is."""
    def press():
        w = widget or QApplication.activePopupWidget()
        if w is None:
            top = QApplication.activeModalWidget() or g.w
            w = top.focusWidget() or top
        QTest.keyClick(w, key)
    QTimer.singleShot(0, g.w, press)      # it may open a dialog
    time.sleep(.3)
    g.gui(lambda: None)


def _menu(g):
    return g.gui(lambda: (g.w.snapshot.get("menu") or (0,))[0])


def quit_keys(g, folder):
    """F Q Y closes the program, F Q and any other key does not."""
    for no in ("n", "x", Qt.Key_Return, Qt.Key_Escape):
        _type(g, "f")
        g.idle()
        assert _menu(g) == 1
        _type(g, "q")
        g.dialog()
        _type(g, no)
        g.idle()
        assert not g.gui(QApplication.activeModalWidget) and g.core.running, no
    for k in "fqy":
        _type(g, k)
    g.until(lambda: not g.core.running, "end of XPP")


def menu_keys(g, folder):
    popup = QApplication.activePopupWidget
    _type(g, "i")
    g.until(popup, "menu")
    _type(g, "g")
    g.idle()
    g.gui(lambda: g.w.tabs.setCurrentWidget(g.w.panels["data"]))
    g.until(lambda: g.w.panels["data"].model.rows > 1, "solution")
    # a key that is not in the menu closes it
    _type(g, "i")
    g.until(popup, "menu")
    _type(g, "z")
    g.idle()
    assert not g.gui(popup)
    # a message closes with any key
    box = SimpleNamespace(msg="test", s1="OK")
    threading.Thread(target=lambda: g.w.ui.respond(box), daemon=True).start()
    g.dialog()
    _type(g, "k")
    g.idle()
    assert not g.gui(QApplication.activeModalWidget)


def panel_keys(g, folder):
    p = g.w.panels["par"]
    box = lambda: [v for _, v in g.core.call(lambda: g.core.box(1))]  # noqa: E731

    def edit(row):
        p.table.setCurrentCell(row, 1)
        if p.fields.row != row:
            p.table.editItem(p.table.item(row, 1))

    def replace(text):
        def go():
            e = QApplication.focusWidget()
            e.selectAll()
            QTest.keyClicks(e, text)
        g.gui(go)
    editor = lambda: g.gui(QApplication.focusWidget)  # noqa: E731
    g.gui(lambda: g.w.activateWindow())
    g.gui(lambda: edit(0))
    replace("3")
    _type(g, Qt.Key_Return, editor())           # set it, next field
    replace("7")                                # typing survives the refresh
    g.idle()
    assert box() == ["3", "2"] and p.fields.row == 1, box()
    assert g.gui(lambda: QApplication.focusWidget().text()) == "7"
    _type(g, Qt.Key_Tab, editor())              # apply all, back to the plot
    g.idle()
    assert box() == ["3", "7"], box()
    assert g.gui(g.w.canvas.hasFocus)
    g.gui(lambda: edit(0))
    replace("9")
    _type(g, Qt.Key_Escape, editor())
    g.idle()
    assert box() == ["3", "7"] and g.gui(g.w.canvas.hasFocus)
    # the data browser's keys: G takes the top row as initial data
    d = g.w.panels["data"]
    g.keys("i", "g")
    g.gui(lambda: g.w.tabs.setCurrentWidget(d))
    g.gui(d.view.setFocus)
    g.gui(lambda: d.view.selectRow(20))
    want = g.gui(lambda: d.model.cols[1][20])
    _type(g, "g")
    g.idle()
    got = float(g.core.call(lambda: g.core.box(0))[0][1])
    assert abs(got - want) < 1e-5, (got, want)
    _type(g, "f")
    g.dialog()                                  # Find, not the File menu
    _type(g, Qt.Key_Escape)
    g.idle()
    assert _menu(g) == 0
    # torn off, the panel's other keys still reach XPP
    g.gui(lambda: g.w.tabs.setCurrentWidget(p))
    g.gui(lambda: g.w.model_dock.setFloating(True))
    _type(g, "f", p.b_ok)
    g.idle()
    assert _menu(g) == 1


def auto_keys(g, folder):
    g.keys("f", "a")
    g.until(lambda: g.w.auto_win and g.w.auto_win.isVisible() and g.w.auto_win.ids, "AUTO window")
    g.idle()
    for widget in (g.w.auto_win.canvas, g.w.auto_win.buttons["run"], g.w.auto_win.buttons["grab"]):
        g.gui(widget.setFocus)
        _type(g, "f", widget)
        g.until(QApplication.activePopupWidget, "AUTO's File menu")
        _type(g, Qt.Key_Escape)
        g.idle()


def about(g, folder):
    from xppgui import __version__
    QTimer.singleShot(0, g.w, g.w._about)
    text = g.gui(g.dialog().text)
    assert "XPPGUI " + __version__ in text and "XPPAUT 8.5.2" in text, text


def slider_typing(g, folder):
    r = g.w.sliders.rows[0]

    def attach():
        r.name.setCurrentText("a")
        r.lo.setText("0")
        r.hi.setText("4")
        r._set()
    g.gui(attach)
    g.idle()

    def type_low():
        r.lo.selectAll()
        QTest.keyClicks(r.lo, "-5")
    g.gui(type_low)
    g.keys("i", "g")
    assert g.gui(r.lo.text) == "-5"
    g.gui(r.set.click)
    g.idle()
    assert g.core.call(g.core.sliders)[0]["lo"] == -5


def reopen_windows(g, folder):
    """The array plot and the animator can be closed and opened again."""
    g.keys("i", "g")
    for keys, what in ((("v", "t"), "animator"), (("v", "a"), "array plot")):
        def shown():
            d = QApplication.activeModalWidget()
            if d:
                d.accept()
            # (XPP picks a new title for the animator every time)
            return g.core.idle_event.is_set() and not d and \
                [x for x in g.w.generic.values() if x.isVisible()]
        for _ in range(2):
            g.gui(lambda: g.core.press(*keys))
            win = g.until(shown, what)[0]
            g.gui(win.close)
            g.until(lambda: not shown(), "end of the " + what)
            g.idle()


def close_while_computing(g, folder):
    g.gui(lambda: g.core.press("u", "t"))
    d = g.dialog()
    g.gui(lambda: (d.edit.setText("1e7"), d.accept()))
    g.idle()
    g.keys("Escape")
    g.gui(lambda: g.w.send_keys(["i", "g"]))
    time.sleep(.5)
    assert not g.core.idle_event.is_set()
    g.gui(g.w.close)
    assert "sure" in g.gui(g.dialog().text)


def names_with_accents(g, folder):
    """The model's folder and the chosen file have non-Latin names."""
    assert g.w.snapshot["file"] == "модель é.ode", g.w.snapshot["file"]
    g.keys("i", "g")
    g.gui(lambda: g.w.panels["data"]._action("write"))
    d = g.dialog()

    def choose():
        d.findChild(QLineEdit, "fileNameEdit").setText("данные é.dat")
        d.accept()
    g.gui(choose)
    g.idle()
    assert os.path.getsize(os.path.join(os.path.dirname(g.w.ode_path), "данные é.dat")) > 1000


def _diagram(g):
    g.keys("i", "g")
    g.keys("f", "a")
    g.until(lambda: g.w.auto_win and g.w.auto_win.isVisible(), "AUTO window")
    g.w.ui.popup = lambda q: setattr(q, "result", ord("s"))
    g.gui(lambda: g.w.auto_win.press("run"))
    g.idle()
    return g.w.auto_win._state


def auto_crash(g, folder):
    """Ends like a crash; auto_restore continues in the next process."""
    assert _diagram(g)["points"] > 5
    os._exit(0)


def auto_restore(g, folder):
    d = g.dialog()
    assert "ended unexpectedly" in g.gui(d.text)
    g.gui([b for b in d.buttons() if b.text() == "Restore"][0].click)
    g.until(lambda: g.w.auto_win and g.w.auto_win._state.get("points", 0) > 5, "restored diagram")
    # clicking a point in the list grabs it
    g.gui(lambda: g.w.auto_win._pick(0, 0))
    g.idle()
    g.gui(g.w.cleanup)
    from xppgui import recovery
    assert os.listdir(recovery.folder()) == []
    assert not os.path.exists(g.w.auto_dir)


def main():
    name, folder = sys.argv[1:]
    from xppgui.mainwindow import MainWindow
    app = QApplication([])
    app.setApplicationName("XPPGUI-test")
    model = os.path.join(folder, "model.ode")
    if name == "names_with_accents":
        os.makedirs(os.path.join(folder, "é ж"), exist_ok=True)
        model = os.path.join(folder, "é ж", "модель é.ode")
    with open(model, "w") as f:
        f.write(DECAY)
    w = MainWindow(model)
    w.show()

    def run():
        g = Gui(w)
        try:
            g.until(lambda: w.snapshot, "start of XPP", 30)
            if name != "auto_restore":
                g.idle()
            globals()[name](g, folder)
        except BaseException:
            traceback.print_exc()
            driver.finish(False)
        driver.finish()
    QTimer.singleShot(100, lambda: threading.Thread(target=run, daemon=True).start())
    app.exec()


if __name__ == "__main__":
    main()
