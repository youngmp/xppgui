"""Drives the core without a window: scripted answers, and AUTO by name."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from xppgui.core import Core, HeadlessUI, DONE_ALL, path_bytes  # noqa: E402

ODES = os.path.join(ROOT, "upstream", "xppaut", "ode")


class Answers(HeadlessUI):
    """menus: {title: key}; forms: {(title, field): value}; texts: {part of
    a prompt: value}; files: {title: path}.  Everything else gets Enter."""

    def __init__(self):
        self.menus, self.forms, self.texts, self.files = {}, {}, {}, {}
        self.asked, self.output = [], []

    def popup(self, q):
        self.asked.append(q.title.strip())
        q.result = ord(self.menus.get(q.title.strip(), "\x1b"))

    def sbox(self, q):
        self.asked.append(q.title)
        values = list(q.values)
        for i, name in enumerate(q.items):
            name = name.lstrip("*0123456789") if name.startswith("*") else name
            if (q.title, name) in self.forms:
                values[i] = str(self.forms[(q.title, name)])
        q.values, q.result = values, DONE_ALL

    def string(self, q):
        self.asked.append(q.msg)
        for part, value in self.texts.items():
            if part in q.msg:
                q.value = value
        q.result = 1

    def file(self, q):
        self.asked.append(q.title)
        q.value = self.files.get(q.title, "")
        q.result = 1 if q.value else 0

    def two(self, q):
        q.result = ord(q.keys[0])

    def respond(self, q):
        self.asked.append(q.msg)

    def log(self, text):
        self.output.append(text)


class Xpp:
    def __init__(self, folder, ode, name="model.ode", options=()):
        path = os.path.join(str(folder), name)
        with open(path, "w") as f:
            f.write(ode)
        os.chdir(str(folder))
        self.ui = Answers()
        self.core = Core(self.ui)
        self.lib = self.core.lib
        self.lib.xpp_auto_set_dir(path_bytes(str(folder)))
        self.core.start([name] + list(options))
        assert self.core.wait_idle(30), "XPP did not start"

    def idle(self, timeout=60):
        assert self.core.wait_idle(timeout), "XPP did not come back"

    def keys(self, *keys):
        self.core.press(*keys)
        self.idle()

    def call(self, fn, *args):
        return self.core.call(lambda: fn(*args), 60)

    # AUTO
    def open_auto(self, **axes):
        self.keys("f", "a")
        self.ui.menus["Plot Type"] = "i"
        self.ui.forms.update({("AutoPlot", k): v for k, v in axes.items()})
        self.button("axes")

    def button(self, name):
        self.core.click(self.core.window("auto." + name))
        self.idle()

    def numerics(self, **values):
        self.ui.forms.update({("AutoNum", k.replace("_", " ")): v for k, v in values.items()})
        self.button("numerics")

    def run(self, **menus):
        self.ui.menus.update({k.replace("_", " "): v for k, v in menus.items()})
        self.button("run")
        return self.state()

    def state(self):
        s = self.call(self.core.auto_state)
        # NaN (no second parameter) does not even equal itself
        s["labels"] = [tuple(None if v != v else v for v in b) for b in s["labels"]]
        return s

    def labels(self, kind=None):
        """[(type, label, parameter, second parameter)]"""
        return [(b[2], b[3], b[5], b[6]) for b in self.state()["labels"] if kind in (None, b[2])]

    def grab(self, kind, n=0):
        assert self.call(self.lib.xpp_auto_grab, self.labels(kind)[n][1])


def finish(ok=True):
    """XPP keeps C state on its thread: leave without unwinding it."""
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0 if ok else 1)
