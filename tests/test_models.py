"""Every example model that comes with XPP loads and integrates."""
import concurrent.futures as cf
import glob
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

# XPP itself refuses these: errors in the model, or a library that is not there
BROKEN = {"candelator.ode", "clustor.ode", "hedge.ode", "pHtools_ml.ode", "pHtools_sillen.ode",
          "pHtools_simple.ode", "tstar.ode", "tstdll2.ode"}

SCRIPT = """
import os, sys
sys.path.insert(0, sys.argv[1])
from xppgui.core import Core, HeadlessUI
class UI(HeadlessUI):
    def log(self, text): pass
core = Core(UI())
core.start([sys.argv[2]])
if not core.wait_idle(20):
    os._exit(3)
core.press("i", "g")
if not core.wait_idle(60):
    os._exit(4)
os._exit(0 if core.call(core.browser)["rows"] > 0 else 5)
"""


def test_example_models(tmp_path):
    folder = str(tmp_path / "ode")
    shutil.copytree(os.path.join(ROOT, "upstream", "xppaut", "ode"), folder)

    def run(name):
        r = subprocess.run([sys.executable, "-c", SCRIPT, ROOT, name], cwd=folder, timeout=100,
                           stdin=subprocess.DEVNULL, capture_output=True)
        return name, r.returncode

    names = sorted(os.path.basename(p) for p in glob.glob(os.path.join(folder, "*.ode")))
    assert len(names) > 100
    with cf.ThreadPoolExecutor(os.cpu_count() or 2) as pool:
        failed = {name: code for name, code in pool.map(run, names) if code}
    assert set(failed) == BROKEN, {n: c for n, c in failed.items() if n not in BROKEN}
