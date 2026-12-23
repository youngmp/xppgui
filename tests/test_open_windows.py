"""File > Open must start exactly one new XPPGUI window, never a cascade.

On macOS a file named on an app's command line also arrives as an "open
file" event; a new window used to treat that as a fresh request and start
another window, without end.  This test reproduces that behaviour on any
OS (tests/macos_open_emulation.py) and counts the processes started.
"""
import os
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ODE = os.path.join(ROOT, "upstream", "xppaut", "ode")


def run(tmp_path, mode, seconds=14):
    log = str(tmp_path / "started.log")
    launcher = tmp_path / "launcher.sh"
    launcher.write_text("#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable,
                        os.path.join(HERE, "macos_open_emulation.py")))
    launcher.chmod(0o755)
    env = dict(os.environ, XPPGUI_LAUNCHER=str(launcher), EMU_LOG=log,
               EMU_SECOND=os.path.join(ODE, "fhn.ode"), QT_QPA_PLATFORM="offscreen")
    env[mode] = "1"
    p = subprocess.Popen([sys.executable, os.path.join(HERE, "macos_open_emulation.py"),
                          os.path.join(ODE, "lecar.ode")], env=env, start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(seconds):
            time.sleep(1)
            n = len(open(log).read().splitlines()) if os.path.exists(log) else 0
            if n > 6:
                break
    finally:
        os.killpg(p.pid, signal.SIGKILL)
    models = open(log + ".models").read().split() if os.path.exists(log + ".models") else []
    return n, models


def test_file_open_starts_one_window(tmp_path):
    n, models = run(tmp_path, "EMU_OPEN_SECOND")
    assert n == 2, "expected the first window plus one, got %d processes" % n
    assert "fhn.ode" in models


def test_rapid_opens_are_capped(tmp_path):
    n, _ = run(tmp_path, "EMU_BURST")
    assert 2 <= n <= 4, "6 rapid opens started %d processes" % n
