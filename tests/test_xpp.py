"""pytest entry points: python -m pytest tests  (needs core/build_core.py run first)."""
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_every_command_returns():
    """All 175 XPP menu commands run headless and come back to the main loop."""
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "sweep.py")],
                       capture_output=True, text=True, timeout=1800)
    assert r.returncode == 0, r.stdout[-3000:]


def test_gui_selftest(tmp_path):
    """The GUI end to end: integrate, nullclines, forms, sliders, AUTO."""
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    r = subprocess.run([sys.executable, "-m", "xppgui", "--selftest", str(tmp_path)],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=600)
    assert r.returncode == 0, r.stdout[-3000:]
