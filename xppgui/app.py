"""Entry point: python -m xppgui [file.ode] [xppaut options]."""
import os
import sys


# XPP's command-line options that are followed by a value (upstream comline.c),
# and those whose value is a file name
VALUE_OPTIONS = {"-" + o for o in (
    "setfile smallfont bigfont parfile outfile icfile forecolor backcolor backimage grads "
    "width height mwcolor dwcolor bell internset uset rset include quiet logfile anifile "
    "plotfmt dfdraw ncdraw readset with equil script D").split()}
FILE_OPTIONS = {"-" + o for o in (
    "setfile parfile outfile icfile backimage include logfile anifile readset script").split()}


def split_args(argv):
    """Split a command line into (models, options for XPP).  File names in
    the options are made absolute, because XPP runs in the model's folder."""
    models, options = [], []
    args = iter(argv)
    for a in args:
        if not a.startswith("-"):
            models.append(a)
            continue
        options.append(a)
        if a in VALUE_OPTIONS:
            value = next(args, None)
            if value is not None:
                options.append(os.path.abspath(value) if a in FILE_OPTIONS else value)
    return models, options


def run_batch(argv):
    """XPP's own batch mode (-silent), without a window."""
    from .core import Core
    core = Core()
    core.start(argv)
    core.thread.join()
    sys.stdout.flush()
    return core.exit_code


def _norm(path):
    try:
        return os.path.normcase(os.path.realpath(os.path.abspath(path)))
    except Exception:
        return path


def log_dir():
    """Where XPPGUI writes its crash log (xppgui-crash.log)."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        d = os.path.join(base, "XPPGUI")
    elif sys.platform == "darwin":
        d = os.path.expanduser("~/Library/Logs/XPPGUI")
    else:
        d = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "xppgui")
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        import tempfile
        d = tempfile.gettempdir()
    return d


def _install_crash_log():
    """Record Python errors and hard crashes (faulthandler) in a file and
    show Python errors in a dialog, so a failure never just vanishes --
    a double-clicked app has no terminal to print to."""
    import faulthandler
    import traceback
    path = os.path.join(log_dir(), "xppgui-crash.log")
    try:
        f = open(path, "w", buffering=1, encoding="utf-8")
    except OSError:
        return
    faulthandler.enable(f, all_threads=True)

    def hook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        f.write(text)
        f.flush()
        if sys.stderr is not None:
            try:
                sys.stderr.write(text)
            except Exception:
                pass
        try:
            from PySide6.QtWidgets import QApplication, QMessageBox
            if QApplication.instance() is not None:
                QMessageBox.critical(None, "XPPGUI error",
                                     "XPPGUI hit an unexpected error.\n\n%s\n\nDetails were saved to:\n%s"
                                     % (text.strip().splitlines()[-1], path))
        except Exception:
            pass
    sys.excepthook = hook
    import threading
    threading.excepthook = lambda a: hook(a.exc_type, a.exc_value, a.exc_traceback)
    return path


def main(argv=None):
    _install_crash_log()
    try:
        return _main(argv)
    except SystemExit:
        raise
    except BaseException:
        sys.excepthook(*sys.exc_info())
        os._exit(1)


def _main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--selftest"]:
        from .selftest import run
        return run(argv[1] if len(argv) > 1 else None)
    if "-silent" in argv or "-version" in argv:
        return run_batch(argv)
    from PySide6.QtCore import QEvent, QTimer, QEventLoop
    from PySide6.QtWidgets import QApplication, QFileDialog
    from . import theme
    from .mainwindow import MainWindow
    from .core import data_path

    # XPP looks for ~/.xpprc and friends through $HOME
    if not os.environ.get("HOME"):
        os.environ["HOME"] = os.environ.get("USERPROFILE") or os.path.expanduser("~")

    class App(QApplication):
        """Receives the files macOS Finder asks us to open."""
        opened = []
        window = None

        started_with = set()     # files this process was asked to open at launch

        def event(self, ev):
            if ev.type() == QEvent.FileOpen:
                path = _norm(ev.file())
                # macOS also turns file names on the command line into these
                # events; those (and the model already shown) are not new
                # requests -- treating them as such made each new window
                # open another one, without end
                if path in self.started_with or (
                        self.window is not None and path == _norm(self.window.ode_path)):
                    if self.window is not None:
                        self.window.raise_()
                        self.window.activateWindow()
                    return True
                if self.window is None:
                    self.started_with.add(path)
                    self.opened.append(path)
                else:
                    self.window.open_path(path)
                return True
            return super().event(ev)

    app = QApplication.instance() or App([sys.argv[0]])

    # Qt's diagnostics go to Python's stderr (the real terminal), not to
    # the console, which is reserved for XPP's own output
    from PySide6.QtCore import qInstallMessageHandler

    def qt_messages(mode, ctx, msg):
        if sys.stderr is not None:
            try:
                sys.stderr.write("qt: %s\n" % msg)
            except Exception:
                pass
    qInstallMessageHandler(qt_messages)
    app.setApplicationName("XPPGUI")
    app.setOrganizationName("XPPGUI")
    app.setStyle("Fusion")
    app.setWindowIcon(theme.app_icon())
    app.setStyleSheet(theme.stylesheet())

    models, extra = split_args(argv)
    ode = models[0] if models else None
    # a window opened from File > Open gets its model this way (see
    # MainWindow.open_path), not on the command line
    handed = os.environ.pop("XPPGUI_OPEN_FILE", None)
    if handed:
        # opened from another window's File > Open: this is the model, and
        # nothing else on the command line is meant for XPP
        ode, extra = handed, []
    if isinstance(app, App):
        for f in [ode] + models:
            if f:
                app.started_with.add(_norm(f))
    if ode is None and isinstance(app, App):
        # a Finder double-click arrives as an event just after start-up
        loop = QEventLoop()
        QTimer.singleShot(400, loop.quit)
        loop.exec()
        if app.opened:
            ode = app.opened.pop(0)
    if ode is None:
        start = data_path("ode") or os.path.expanduser("~")
        ode, _ = QFileDialog.getOpenFileName(None, "Open an ODE file", start,
                                             "ODE files (*.ode);;All files (*)")
        if not ode:
            return 0
    ode = os.path.abspath(ode)
    w = MainWindow(ode, extra)
    if isinstance(app, App):
        app.window = w
        for p in app.opened:
            w.open_path(p)
    w.show()
    code = app.exec()
    w.cleanup()
    os._exit(code)   # XPP's thread holds C state; leave without unwinding it


if __name__ == "__main__":
    sys.exit(main())
