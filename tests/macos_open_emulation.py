"""
Run XPP from source, emulating macOS: AppKit turns file names on the
command line into "open file" events delivered shortly after start-up.
Used by test_open_windows.py; logs to $EMU_LOG.
"""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer, QCoreApplication
from PySide6.QtGui import QFileOpenEvent
from PySide6.QtWidgets import QApplication
files = [a for a in sys.argv[1:] if not a.startswith("-")]
def echo():
    app = QApplication.instance()
    if app is None:
        QTimer.singleShot(50, echo); return
    for f in files:
        QCoreApplication.postEvent(app, QFileOpenEvent(f))
_orig_exec = QApplication.exec
def exec_(self):
    QTimer.singleShot(600, echo)                    # after the window is up
    QTimer.singleShot(2500, lambda: open(os.environ["EMU_LOG"] + ".models", "a").write(
        "%d shows %s\n" % (os.getpid(), self.window.model_name)))
    if os.environ.pop("EMU_BURST", None):            # 6 opens at once: limiter
        QTimer.singleShot(3000, lambda: [self.window.open_path(os.environ["EMU_SECOND"]) for _ in range(6)])
    if os.environ.pop("EMU_OPEN_SECOND", None):      # first process: File > Open
        QTimer.singleShot(3000, lambda: self.window.open_path(os.environ["EMU_SECOND"]))
    return _orig_exec(self)
QApplication.exec = exec_
with open(os.environ["EMU_LOG"], "a") as f:
    f.write("%d %s\n" % (os.getpid(), files))
import xppgui.app as A
A.main(sys.argv[1:])
