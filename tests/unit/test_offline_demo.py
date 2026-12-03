"""The offline demo runs end to end on synthetic data, without network access."""

import subprocess
import sys
from pathlib import Path

DEMO = Path(__file__).resolve().parents[2] / "examples" / "offline_demo.py"


def test_offline_demo_runs():
    # A separate process keeps the demo's logging setup out of this test session.
    result = subprocess.run(
        [sys.executable, str(DEMO)], capture_output=True, text=True, timeout=60, check=False
    )
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert "destination calendars after dry run: 0" in out
    assert "created '[Work] Team standup'" in out
    assert "Private appointment" not in out
    assert "deleted '[Work] Team standup'" in out
    assert "updated '[Work] Design review (moved)'" in out
