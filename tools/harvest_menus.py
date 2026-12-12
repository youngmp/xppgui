#!/usr/bin/env python3
"""
Record XPP's complete menu tree (labels, shortcut keys, hints) by walking
it headless, and write xppgui/menus.json, which the GUI turns into its
menu bar.  Run after changing the upstream sources:

    python tools/harvest_menus.py [model.ode]

For each entry of the main, File and nUmerics menus the walker sends the
entry's key and records the pop-up list XPP opens (if any), answering
Esc; then it repeats with each item of that list to find second- and
third-level lists.  Every other question is cancelled so commands have
no lasting effect.
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from xppgui.core import Core, HeadlessUI, FORGET_ALL  # noqa: E402


class Recorder(HeadlessUI):
    def __init__(self):
        self.popups = []

    def popup(self, q):
        self.popups.append(dict(title=q.title, items=q.items, keys=q.keys[:q.n],
                                hints=q.hints, default=q.default))
        q.result = 27

    def string(self, q): q.result = 0
    def sbox(self, q): q.result = FORGET_ALL
    def dialog(self, q): q.result = FORGET_ALL
    def choice(self, q): q.result = FORGET_ALL
    def file(self, q): q.result = 0
    def two(self, q): q.result = ord(q.keys[1]) if len(q.keys) > 1 else 27
    def log(self, t): pass


def settle(core, timeout=3.0):
    """Wait for idle, pressing Esc if XPP is stuck waiting for the mouse."""
    for _ in range(20):
        if core.wait_idle(timeout):
            return True
        core.push_key("Escape", core.window("draw"))
    return core.wait_idle(timeout)


def to_main(core):
    for _ in range(4):
        if core.call(lambda: core.lib.xpp_menu_state()) == 0:
            return
        core.push_key("Escape")
        settle(core)


def probe(core, rec, menu_key, prefix):
    """Send menu_key (in the main menu) or the File/nUmerics switch + key,
    then the prefix keys; return the first pop-up list XPP asks about."""
    to_main(core)
    rec.popups.clear()
    keys = list(menu_key) + list(prefix)
    core.press(*keys)
    settle(core)
    to_main(core)
    return rec.popups[0] if rec.popups else None


# key paths whose item opens a further pop-up list.  Walking every item
# would also run commands that open XPP windows with their own event
# loops (calculator, torus chooser, ...), so deeper levels are listed.
NESTED = {("g", "f"), ("g", "c"), ("g", "f", "k"), ("t", "e")}
# File / nUmerics panel entries that open a pop-up list
PANEL_POPUPS = {("f", "e"), ("f", "g"), ("u", "m"), ("u", "h"), ("u", "p"), ("u", "c"),
                ("u", "a"), ("u", "k"), ("u", "v")}


def walk(core, rec, menu_key, prefix, depth):
    path = tuple(menu_key) + tuple(prefix)
    if prefix and path not in NESTED:
        return None
    p = probe(core, rec, menu_key, prefix)
    if not p:
        return None
    node = dict(title=p["title"], default=p["default"], items=[])
    for i, (label, key) in enumerate(zip(p["items"], p["keys"])):
        item = dict(label=label, key=key, hint=p["hints"][i] if i < len(p["hints"]) else "")
        if depth < 3:
            sub = walk(core, rec, menu_key, prefix + [key], depth + 1)
            if sub:
                item["submenu"] = sub
        node["items"].append(item)
    return node


def main():
    ode = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "upstream", "xppaut", "ode", "lecar.ode")
    rec = Recorder()
    core = Core(rec)
    core.start([ode])
    if not settle(core, 20):
        sys.exit("XPP did not start")
    tree = []
    # main, File (key f) and nUmerics (key u) panels
    main_menu = core.call(core.menu)[1]
    for key, label, hint in main_menu:
        entry = dict(label=label, key=key, hint=hint)
        if key in ("f", "u"):
            core.press(key)
            settle(core)
            panel = core.call(core.menu)[1]
            to_main(core)
            entry["panel"] = []
            for k2, l2, h2 in panel:
                if k2 == "\x1b":
                    continue
                sub_entry = dict(label=l2, key=k2, hint=h2)
                if (key, k2) in PANEL_POPUPS:
                    sub = walk(core, rec, [key, k2], [], 2)
                    if sub:
                        sub_entry["submenu"] = sub
                entry["panel"].append(sub_entry)
        else:
            sub = walk(core, rec, [key], [], 1)
            if sub:
                entry["submenu"] = sub
        tree.append(entry)
        print("harvested", label, file=sys.stderr)
    out = os.path.join(ROOT, "xppgui", "menus.json")
    json.dump(tree, open(out, "w"), indent=1)
    print("wrote", out)
    os._exit(0)


if __name__ == "__main__":
    main()
