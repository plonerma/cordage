"""Smoke test for the scale-check script."""

import json
import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "scale_check.py"


def test_scale_check_reports_counts(tmp_path):
    output = tmp_path / "runs"
    completed = subprocess.run(  # noqa: S603
        [sys.executable, str(SCRIPT), "--count", "5", "--output", str(output)],
        capture_output=True,
        text=True,
        check=True,
    )

    report = json.loads(completed.stdout)
    assert report["manifests"] == 5
    assert report["queries"]["count_runs"]["count"] == 5
    assert len(list(output.glob("run-*/manifest.json"))) == 5
