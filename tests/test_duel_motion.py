"""Numerical display-motion regressions, exercised with Node's built-in test runner."""

import shutil
import subprocess
from pathlib import Path

import pytest


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is required for frontend motion checks")
def test_continuous_path_progress_and_camera_motion():
    root = Path(__file__).resolve().parent.parent
    subprocess.run(["node", "--test", "tests/js/duel_motion.test.cjs"], cwd=root,
                   check=True, capture_output=True, text=True, timeout=30)
