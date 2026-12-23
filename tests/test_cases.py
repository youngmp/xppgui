"""The core and AUTO without a window (cases.py), each in its own process."""
import os
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
CASES = ["export_line", "cancelled_prompt", "panel_values", "script", "close_window",
         "many_labels", "internal_error", "snic", "homoclinic", "mx_tolerance", "mx_nan",
         "mx_jump", "mx_start", "undo_and_files"]


@pytest.mark.parametrize("case", CASES)
def test_case(case, tmp_path):
    r = subprocess.run([sys.executable, os.path.join(HERE, "cases.py"), case, str(tmp_path)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                       timeout=120)
    assert r.returncode == 0, r.stdout.decode("utf-8", "replace")[-3000:]
