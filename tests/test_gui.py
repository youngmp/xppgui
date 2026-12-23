"""The window (gui_cases.py), each case in its own process; command lines."""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
from xppgui.app import split_args  # noqa: E402


def run(args, tmp_path, **kw):
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen", XDG_STATE_HOME=str(tmp_path / "state"),
               XDG_CONFIG_HOME=str(tmp_path / "config"), PYTHONPATH=ROOT)
    return subprocess.run([sys.executable] + args, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120, **kw)


@pytest.mark.parametrize("cases", [
    ["about"], ["quit_keys"], ["menu_keys"], ["panel_keys"], ["auto_keys"], ["panel_cancel"], ["slider_typing"], ["reopen_windows"], ["close_while_computing"],
    ["names_with_accents"], ["auto_crash", "auto_restore"]], ids=lambda c: c[-1])
def test_window(cases, tmp_path):
    for case in cases:
        r = run([os.path.join(HERE, "gui_cases.py"), case, str(tmp_path)], tmp_path)
        assert r.returncode == 0, r.stdout.decode("utf-8", "replace")[-3000:]


def test_command_line():
    here = os.getcwd()
    assert split_args(["m.ode"]) == (["m.ode"], [])
    assert split_args(["-setfile", "a.set", "m.ode", "-runnow"]) == (
        ["m.ode"], ["-setfile", os.path.join(here, "a.set"), "-runnow"])
    assert split_args(["m.ode", "-with", "a=1"]) == (["m.ode"], ["-with", "a=1"])


def test_batch_mode(tmp_path):
    """-silent writes the output file and ends, without a window."""
    (tmp_path / "m.ode").write_text("x'=-x\ninit x=1\n@ total=1\ndone\n")
    r = run(["-m", "xppgui", "m.ode", "-silent", "-outfile", "out.dat"], tmp_path, cwd=str(tmp_path))
    assert r.returncode == 0, r.stdout
    last = (tmp_path / "out.dat").read_text().split("\n")[-2].split()
    assert abs(float(last[1]) - 0.367879) < 1e-5
