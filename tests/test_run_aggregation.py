"""Exit code of scripts/run_aggregation.py, run as a separate process as from a terminal."""

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_aggregation.py"
VALID_ENTRY = {"item": {"id": 765}, "quantity": 1, "unit_price": 100}


def run_script(cwd: Path) -> subprocess.CompletedProcess[str]:
    # The script reads data/raw relative to the working directory,
    # so cwd=tmp_path keeps it away from the real local data.
    return subprocess.run(
        [sys.executable, str(SCRIPT)],
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_script_exits_with_0_when_all_snapshots_succeed(tmp_path, write_snapshot):
    write_snapshot(tmp_path / "data" / "raw", [VALID_ENTRY])

    result = run_script(tmp_path)

    assert result.returncode == 0, result.stderr
    assert len(list((tmp_path / "data" / "aggregates").rglob("*.parquet"))) == 1


def test_script_exits_with_1_when_any_snapshot_fails(tmp_path, write_snapshot):
    write_snapshot(tmp_path / "data" / "raw", [VALID_ENTRY], endpoint="commodities")
    # No entries at all: an error of the whole snapshot (ValueError in offers_to_frame).
    write_snapshot(tmp_path / "data" / "raw", [], endpoint="auctions")

    result = run_script(tmp_path)

    assert result.returncode == 1, result.stderr
    assert "Aggregation failed for" in result.stderr
