"""
The checks behind test_gui.py: the real window on Qt's offscreen platform.
python tests/gui_cases.py NAME FOLDER
"""
import os
import sys
import threading
import time
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import driver  # noqa: E402  (sets sys.path)
from PySide6.QtCore import QTimer  # noqa: E402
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
