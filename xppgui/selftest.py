"""
End-to-end check of a build:  XPP --selftest [OUTDIR]

Opens the bundled Morris-Lecar model, then drives the real GUI the way a
user would: integrate (I G), nullclines (N N), equilibria (S G), a
Range integration through the form dialog, a slider, the data browser,
and an AUTO continuation from the steady state (File > Auto, Run,
Steady state).  Dialogs are answered programmatically.  Screenshots go to
OUTDIR; the exit status is the number of failed checks.
"""
import os
import sys
import time


def run(outdir=None):
    os.environ.setdefault("QT_QPA_PLATFORM", os.environ.get("XPP_SELFTEST_QPA", "offscreen"))
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from . import theme
    from .core import data_path, XOP_LINE
    from .mainwindow import MainWindow

    outdir = os.path.abspath(outdir or os.path.join(os.getcwd(), "xpp-selftest"))
    os.makedirs(outdir, exist_ok=True)
    app = QApplication.instance() or QApplication([sys.argv[0]])
    from PySide6.QtCore import qInstallMessageHandler
    qInstallMessageHandler(lambda m, c, t: sys.stderr and sys.stderr.write("qt: %s\n" % t))
    app.setStyle("Fusion")
    app.setStyleSheet(theme.stylesheet())
    ode = data_path("ode", "lecar.ode")
    w = MainWindow(ode)
    w.show()
    results = []

    def check(name, ok, detail=""):
        results.append((name + (" (%s)" % detail if detail else ""), bool(ok)))
        print("%-34s %s %s" % (name, "ok" if ok else "FAIL", detail), flush=True)

    # scripted answers to XPP's questions
    ui = w.ui
    asked = []
    o_popup, o_string, o_sbox = ui.popup, ui.string, ui.sbox

    def popup(q):
        asked.append(("popup", q.title.strip()))
        if q.title.strip() == "Start":
            q.result = ord("s")          # Steady state
            return
        q.result = 27

    def string(q):
        asked.append(("string", q.msg.strip()))
        if "otal" in q.msg:
            q.value = "300"
        q.result = 1

    def sbox(q):
        asked.append(("sbox", q.title))
        if q.title.startswith("Range"):
            vals = list(q.values)
            vals[0], vals[1], vals[2], vals[3] = "iapp", "4", "0", "0.1"
            q.values = vals
        from .core import DONE_ALL
        q.result = DONE_ALL

    def two(q):
        asked.append(("two", q.msg))
        q.result = ord(q.keys[0])

    def respond(q):
        asked.append(("respond", q.msg))

    def cancel(q):
        asked.append(("other", q.title))
        q.result = 0

    ui.popup, ui.string, ui.sbox, ui.two, ui.respond = popup, string, sbox, two, respond
    ui.dialog = ui.choice = ui.file = cancel
    core = w.core

    def ops_in_draw():
        d = core.window("draw")
        i = core.info(d)
        return i.nops if i else 0

    def wait(timeout=60):
        return core.wait_idle(timeout)

    G = ui._gui          # run on the GUI thread and wait

    def keys(*k):
        G(lambda: w.send_keys(list(k)))

    def shot(widget, name):
        time.sleep(0.6)  # let a few repaint ticks pass
        G(lambda: widget.grab().save(os.path.join(outdir, name + ".png")))

    def script():
        check("XPP started", wait(30))
        keys("i", "g")
        check("integrate (I G)", wait() and ops_in_draw() > 50, "%d primitives" % ops_in_draw())
        b = core.call(core.browser)
        check("data browser has rows", b and b["rows"] > 100, str(b))
        keys("n", "n")
        check("nullclines (N N)", wait())
        keys("s", "g")
        check("equilibria (S G)", wait() and any(k == "two" for k, _ in asked))
        keys("i", "r")
        check("range integrate form", wait() and ("sbox", "Range Integrate") in asked)
        keys("e")
        wait()
        keys("u", "t")
        check("numerics prompt (U T)", wait() and any(k == "string" for k, _ in asked))
        keys("Escape")
        wait()
        r = core.call(lambda: core.lib.xpp_slider_set(0, b"iapp", 0.0, 0.2, 0.05))
        check("slider attach", r == 1)
        core.run(lambda: core.lib.xpp_slider_move(0, 0.08, 1))
        check("slider drag reintegrates", wait())
        core.run(lambda: core.lib.xpp_slider_move(0, 0.0, 0))
        wait()
        shot(w, "main")
        # AUTO from the rest state
        keys("i", "g"); wait()
        keys("i", "l"); wait()
        keys("f", "a")
        check("AUTO window", wait())
        for _ in range(100):          # the window appears on the next GUI tick
            if w.auto_win is not None and w.auto_win.isVisible():
                break
            time.sleep(0.1)
        check("AUTO window shown", w.auto_win is not None and w.auto_win.isVisible())
        if w.auto_win:
            G(lambda: w.auto_win.press("run"))
            ok = wait(120)
            can = core.info(core.window("auto.canvas"))
            check("AUTO continuation", ok and can and can.nops > 20,
                  "%d primitives" % (can.nops if can else 0))
            shot(w.auto_win, "auto")
        time.sleep(0.3)
        out = G(lambda: (w.log._flush(), w.log.text.toPlainText())[1])
        check("console: XPP startup output", "All formulas are valid" in out)
        check("console: AUTO output table", "BR    PT  TY" in out and " HB " in out)
        G(lambda: w.log.set_expanded(False))
        h_closed = G(lambda: w.log_dock.height())
        G(lambda: w.log.set_expanded(True))
        time.sleep(0.3)
        h_open = G(lambda: w.log_dock.height())
        check("console collapses", h_closed < 50 < h_open, "%d -> %d px" % (h_closed, h_open))
        check("console has only XPP output", "selftest" not in out and "qt:" not in out
              and "integrate (I G)" not in out)
        shot(w, "console")
        # dialog keys as in XPP: Enter = next field, Tab = OK (swapped by -msstyle)
        def dialog_keys():
            from PySide6.QtCore import Qt as _Qt
            from PySide6.QtGui import QKeyEvent
            from PySide6.QtWidgets import QDialog
            from .dialogs import Form, Prompt

            def press(widget, key):
                QApplication.sendEvent(widget, QKeyEvent(QKeyEvent.Type.KeyPress, key, _Qt.NoModifier))

            out = {}
            for ms in (False, True):
                # like XPP's 2D View: axis fields are drop-downs of names
                d = Form("2D View", ["*0X-axis", "*0Y-axis", "Xmin"], ["T", "V", "0"],
                         {0: ["T", "V", "W"]}, w, ms)
                d.show()
                e, f = d.edits, d.inputs
                f[0].setFocus()
                e[0].setText("V")
                press(f[0], _Qt.Key_Tab if ms else _Qt.Key_Return)      # next field
                moved = d.focusWidget() in (f[1], e[1])
                e[1].setText("W")
                press(f[1], _Qt.Key_Return if ms else _Qt.Key_Tab)      # OK
                out[ms] = (moved, d.result() == QDialog.Accepted, d.values()[:2])
                d.close()
            p = Prompt("XPP", "Total", "20", w)
            p.show()
            press(p.edit, _Qt.Key_Tab)
            out["prompt"] = p.result() == QDialog.Accepted
            p.close()
            return out

        k = G(dialog_keys)
        check("form keys: Enter next field, Tab OK",
              k[False] == (True, True, ["V", "W"]), str(k[False]))
        check("form keys with -msstyle: Tab next, Enter OK",
              k[True] == (True, True, ["V", "W"]), str(k[True]))
        check("prompt: Tab accepts", k["prompt"])
        # File > Open: a second XPP window must start and load the chosen model
        second = data_path("ode", "fhn.ode")
        marker = os.path.join(outdir, "second-window.txt")
        if os.path.exists(marker):
            os.remove(marker)
        os.environ["XPP_REPORT_LOADED"] = marker
        try:
            G(lambda: w.open_path(second))
        finally:
            del os.environ["XPP_REPORT_LOADED"]
        loaded = None
        for _ in range(900):          # up to 90 s for a second process to start
            if os.path.exists(marker):
                time.sleep(0.2)
                loaded = open(marker, encoding="utf-8").read().strip()
                break
            time.sleep(0.1)
        check("File > Open loads the model in a new window",
              loaded is not None and os.path.basename(loaded) == "fhn.ode", repr(loaded))
        fails = sum(1 for _, ok in results if not ok)
        summary = "selftest: %d checks, %d failed; screenshots in %s" % (len(results), fails, outdir)
        print(summary, flush=True)
        # also on disk: on Windows the app has no console to print to
        with open(os.path.join(outdir, "results.txt"), "w") as f:
            for name, ok in results:
                f.write("%-34s %s\n" % (name, "ok" if ok else "FAIL"))
            f.write(summary + "\n")
        os._exit(fails)

    import threading

    def driver():
        try:
            script()
        except Exception:
            import traceback
            traceback.print_exc()
            os._exit(99)

    # the script blocks on XPP; run it beside the Qt event loop
    def start():
        t = threading.Thread(target=driver, daemon=True)
        t.start()
    QTimer.singleShot(300, start)
    QTimer.singleShot(300000, lambda: os._exit(98))
    app.exec()
