#!/usr/bin/env python3
"""
Press every XPP command headless (no Qt) and check that each one returns
to XPP's main loop: python tests/sweep.py [model.ode]

Every leaf of xppgui/menus.json is sent as its key sequence.  Questions
get XPP's defaults (Enter), file prompts and menus are cancelled, and a
command that waits for the mouse gets a click in the middle of the plot
(then Esc).  Prints one line per command and a summary; the exit status
is the number of commands that did not come back.
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from xppgui.core import Core, HeadlessUI, DONE_ALL  # noqa: E402

SKIP = {("f", "q"),          # Quit
        ("f", "x"),          # opens ~/.xpprc in an editor
        ("f", "h"),          # opens the help in a browser
        ("f", "u"),          # tutorial loops through tips
        }


class Defaults(HeadlessUI):
    def __init__(self):
        self.asked = []

    def popup(self, q):
        self.asked.append(("popup", q.title))
        q.result = 27

    def string(self, q):
        self.asked.append(("string", q.msg))
        q.result = 1

    def sbox(self, q):
        self.asked.append(("sbox", q.title))
        q.result = DONE_ALL

    def two(self, q):
        self.asked.append(("two", q.msg))
        q.result = ord(q.keys[1]) if len(q.keys) > 1 else 27

    def respond(self, q):
        self.asked.append(("respond", q.msg))

    def dialog(self, q):
        self.asked.append(("dialog", q.title))
        q.result = 0

    def choice(self, q):
        self.asked.append(("choice", q.title))
        q.result = DONE_ALL

    def file(self, q):
        self.asked.append(("file", q.title))
        q.result = 0

    def log(self, t):
        pass


CANCEL_WORDS = ("cancel", "close", "done", "ok", "quit", "kill", "exit")


def dismiss_windows(core, main_id):
    """Click a Cancel/Close/Done button in any XPP window that is up (what
    a user does in the GUI's window for it).  Returns True if clicked."""
    from xppgui.mainwindow import window_text
    for top in core.children(1):
        info = core.info(top)
        if not info or not info.mapped or top == main_id:
            continue
        stack = [top]
        found = []
        while stack:
            w = stack.pop()
            stack.extend(core.children(w))
            t = window_text(core, w).strip().lower()
            if t in CANCEL_WORDS:
                found.append((CANCEL_WORDS.index(t), w))
        if found:
            found.sort()
            core.click(found[0][1])
            return True
    return False


def leaves(tree):
    out = []

    def rec(items, prefix):
        for it in items:
            keys = prefix + [it["key"]]
            if it.get("submenu"):
                rec(it["submenu"]["items"], keys)
            elif it.get("panel"):
                rec(it["panel"], keys)
            else:
                out.append((keys, it["label"]))
    rec(tree, [])
    return out


def main():
    ode = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "upstream", "xppaut", "ode", "lecar.ode")
    os.chdir(os.path.dirname(os.path.abspath(ode)))
    ui = Defaults()
    core = Core(ui)
    core.start([ode])
    if not core.wait_idle(30):
        print("XPP did not start")
        return 1
    tree = json.load(open(os.path.join(ROOT, "xppgui", "menus.json")))
    draw = core.window("draw")
    bad = []
    cmds = [c for c in leaves(tree) if tuple(c[0]) not in SKIP and c[0][-1] != "\x1b"]
    for keys, label in cmds:
        t0 = time.time()
        if core.call(lambda: core.lib.xpp_menu_state(), 5) != 0:
            core.press("Escape")
            core.wait_idle(5)
        core.press(*keys)
        ok = core.wait_idle(4)
        tries = 0
        stuck_note = ""
        while not ok and tries < 8 and core.running:
            # waiting for the mouse or a key in one of XPP's own windows
            info = core.info(draw)
            if dismiss_windows(core, core.window("main")):
                pass
            elif tries < 2 and info:
                core.click(draw, info.w // 2, info.h // 2)
            else:
                core.press("Escape", win=draw)
            ok = core.wait_idle(3)
            tries += 1
        status = "ok" if ok else ("CRASHED" if not core.running else "STUCK")
        print("%-8s %-28s %5.1fs %s" % (" ".join(keys), label, time.time() - t0, status), flush=True)
        if not ok:
            bad.append((keys, label, status))
            if not core.running:
                break
    print("\n%d commands, %d did not return" % (len(cmds), len(bad)))
    for b in bad:
        print("  ", b)
    os._exit(len(bad))


if __name__ == "__main__":
    sys.exit(main())
