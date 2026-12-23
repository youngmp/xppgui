"""
A copy of the AUTO diagram, kept while XPPGUI runs.

After every AUTO run the diagram is saved to a file in the user's state
folder.  The file is deleted when XPPGUI ends normally.  If it crashed or was
killed it is still there, and the next window that opens the same model
offers to restore it.
"""
import glob
import json
import os
import time
import zlib

from PySide6.QtCore import QLockFile

from .core import path_bytes


def folder():
    from .app import log_dir
    d = os.path.join(log_dir(), "auto-recovery")
    os.makedirs(d, exist_ok=True)
    return d


def _full(model):
    return os.path.realpath(os.path.abspath(model))


def _stem(model):
    """Start of the names of all copies made for this model."""
    return "%08x" % zlib.crc32(_full(model).encode("utf-8", "surrogateescape"))


class Recovery:
    """The copy that this window writes."""

    def __init__(self, core, model):
        self.core, self.model = core, model
        base = "%s-%d-%d" % (_stem(model), os.getpid(), int(time.time()))
        self.path = os.path.join(folder(), base + ".auto")
        self.lock = QLockFile(self.path + ".lock")
        self.lock.setStaleLockTime(0)      # stale only when this process is gone
        self.lock.tryLock(0)
        self._saved = None                 # the run the copy is from
        self._cost = 0.0                   # seconds the last save took
        self._time = 0.0

    def save(self, run, points):
        """Update the copy if there has been a run since the last one.
        Call on the XPP thread."""
        if run == self._saved:
            return
        now = time.monotonic()
        if now - self._time < 20 * self._cost:
            return                         # huge diagram: not after every run
        self._saved = run
        if points < 1:
            self.discard()
            return
        tmp = self.path + ".tmp"
        if self.core.lib.xpp_auto_save(path_bytes(tmp)):
            os.replace(tmp, self.path)
            with open(self.path + ".json", "w", encoding="utf-8") as f:
                json.dump(dict(model=_full(self.model), points=points, time=time.time()), f)
        self._time = time.monotonic()
        self._cost = self._time - now

    def discard(self):
        remove(self.path)

    def close(self):
        self.discard()
        self.lock.unlock()


def remove(path):
    """Delete a copy, and the lock if its owner is gone."""
    names = [path, path + ".json", path + ".tmp"]
    lock = QLockFile(path + ".lock")
    lock.setStaleLockTime(0)
    if lock.tryLock(0):
        lock.unlock()                      # deletes the lock file
    for p in names:
        try:
            os.remove(p)
        except OSError:
            pass


def find(model):
    """The newest copy left behind by an XPPGUI that ended unexpectedly with
    this model: dict(path, points, time), or None."""
    found = []
    for path in glob.glob(os.path.join(folder(), _stem(model) + "-*.auto")):
        lock = QLockFile(path + ".lock")
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            continue                       # that window is still open
        lock.unlock()
        try:
            with open(path + ".json", encoding="utf-8") as f:
                info = json.load(f)
            if info["model"] == _full(model):
                found.append(dict(path=path, points=info["points"], time=info["time"]))
        except (OSError, ValueError, KeyError):
            remove(path)
    return max(found, key=lambda i: i["time"]) if found else None
