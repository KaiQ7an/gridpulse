"""Reproduce a direct Streamlit launch without editable installation or repo cwd."""

import subprocess
import sys
from pathlib import Path


def test_direct_script_import(tmp_path):
    app = Path(__file__).resolve().parents[1] / "gridpulse/pitwall/app.py"
    subprocess.run(
        [
            sys.executable,
            "-I",
            "-c",
            "import runpy,sys; sys.path.insert(0,sys.argv[2]); runpy.run_path(sys.argv[1])",
            str(app),
            str(app.parent),
        ],
        cwd=tmp_path,
        check=True,
        timeout=60,
    )
