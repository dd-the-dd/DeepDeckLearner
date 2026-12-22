"""The time Playbook v3.2's nets and tables take, printed in CI's log (`scripts/net_value_timings.py`)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import net_value_timings  # noqa: E402


@pytest.mark.skipif(not os.environ.get("CI"), reason="a timing for CI's log only")
def test_the_timings_are_printed(capsys: pytest.CaptureFixture[str]) -> None:
    with capsys.disabled():
        net_value_timings.report(lambda line: print("TIMING", line), profile=True)
