"""The time Playbook v3.2's nets and tables take, printed in CI's log (`scripts/net_value_timings.py`)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "net_value_timings.py"


@pytest.mark.skipif(not os.environ.get("CI"), reason="a timing for CI's log only")
def test_the_timings_are_printed(capsys: pytest.CaptureFixture[str]) -> None:
    # a process of its own: other tests leave threads running in this one
    done = subprocess.run([sys.executable, str(SCRIPT), "--profile"], capture_output=True, text=True, timeout=600)
    with capsys.disabled():
        print("\n" + done.stdout)
    assert done.returncode == 0, done.stderr
