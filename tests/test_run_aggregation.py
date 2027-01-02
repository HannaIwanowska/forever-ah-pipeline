"""Exit codes, dates and default time window of scripts/run_aggregation.py, with a fake bucket and BigQuery.

The script runs in the test process, because the cloud clients cannot be replaced in a separate one.
"""

import datetime as datetime_module
import runpy
import sys
from collections.abc import Callable
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
from google.cloud import bigquery, storage

# Imported before the clock is frozen, so that the package and its libraries use the real datetime module.
import forever_ah_pipeline.pipeline  # noqa: F401

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_aggregation.py"
VALID_ENTRY = {"item": {"id": 765}, "quantity": 1, "unit_price": 100}
INVALID_ENTRY = {"item": {"id": 765}, "quantity": 0, "unit_price": 100}

# 23:30 on 20 December in UTC is already 00:30 on 21 December in Poland,
# so a script that used the local date would pick the wrong days.
NOW = datetime(2026, 12, 20, 23, 30, tzinfo=timezone.utc)
POLISH_TIME = timezone(timedelta(hours=1))


class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:
        if tz is None:
            return NOW.astimezone(POLISH_TIME).replace(tzinfo=None)
        return NOW.astimezone(tz)


def frozen_datetime_module() -> ModuleType:
    """A copy of the datetime module with a stopped clock.

    The real module stays unchanged, because the BigQuery library checks values with
    isinstance(value, datetime.datetime), which is False for a replaced class.
    """
    module = ModuleType("datetime")
    module.__dict__.update(vars(datetime_module))
    module.__dict__["datetime"] = FrozenDatetime
    return module


@pytest.fixture
def run_script(monkeypatch, bucket, warehouse) -> Callable[..., int]:
    """Runs the script as from a terminal, with the given arguments, and returns its exit code."""
    monkeypatch.setattr(storage, "Client", lambda: SimpleNamespace(bucket=lambda name: bucket))
    monkeypatch.setattr(bigquery, "Client", lambda location: warehouse)

    def run(*args: str) -> int:
        with monkeypatch.context() as patch:
            patch.setattr(sys, "argv", [str(SCRIPT), *args])
            # Only imports made from now on see the copy: the script's, not those of loaded libraries.
            patch.setitem(sys.modules, "datetime", frozen_datetime_module())
            try:
                runpy.run_path(str(SCRIPT), run_name="__main__")
            except SystemExit as error:
                assert isinstance(error.code, int)
                return error.code
        return 0

    return run


def test_script_exits_with_0_when_all_snapshots_succeed(run_script, warehouse, write_snapshot):
    write_snapshot([VALID_ENTRY])

    assert run_script() == 0
    assert len(warehouse.rows) == 1


def test_script_exits_with_1_when_bigquery_fails_and_next_run_recovers(
    run_script, warehouse, write_snapshot, caplog
):
    path = write_snapshot([VALID_ENTRY])

    warehouse.fail_loads = True
    assert run_script() == 1
    assert f"Aggregation failed for: {path}" in caplog.text

    warehouse.fail_loads = False
    assert run_script() == 0
    assert len(warehouse.rows) == 1


def test_rejected_snapshot_gives_exit_code_1_only_once(run_script, bucket, warehouse, write_snapshot):
    # 10% of the entries are invalid, above the limit of 5%.
    path = write_snapshot([INVALID_ENTRY] + [VALID_ENTRY] * 9)

    assert run_script() == 1
    assert warehouse.rows == []
    assert list(bucket.omitted) == [path]

    bucket.downloads.clear()
    assert run_script() == 0
    assert bucket.downloaded_snapshots == []
    assert warehouse.rows == []


def test_script_without_arguments_loads_yesterday_and_today_in_utc(run_script, warehouse, write_snapshot):
    before_yesterday = datetime(2026, 12, 18, 23, 59, 59, tzinfo=timezone.utc)
    start_of_yesterday = datetime(2026, 12, 19, 0, 0, tzinfo=timezone.utc)
    today = datetime(2026, 12, 20, 23, 0, tzinfo=timezone.utc)
    for when in (before_yesterday, start_of_yesterday, today):
        write_snapshot([VALID_ENTRY], when=when)

    assert run_script() == 0
    assert [row["snapshot_ts"] for row in warehouse.rows] == [start_of_yesterday, today]


def test_script_accepts_oldest_day_before_partitions_expire(run_script, warehouse, write_snapshot):
    when = datetime(2026, 11, 23, 12, 0, tzinfo=timezone.utc)
    write_snapshot([VALID_ENTRY], when=when)

    assert run_script("--start-date", "2026-11-23", "--end-date", "2026-11-23") == 0
    assert [row["snapshot_ts"] for row in warehouse.rows] == [when]


@pytest.mark.parametrize(
    ("args", "message"),
    [
        pytest.param(["--start-date", "2026-12-19"], "must be given together", id="only_start"),
        pytest.param(["--end-date", "2026-12-19"], "must be given together", id="only_end"),
        pytest.param(["--start-date", "2026-12-20", "--end-date", "2026-12-19"], "is later than", id="reversed"),
        # Already today in Poland, but still tomorrow in UTC.
        pytest.param(["--start-date", "2026-12-20", "--end-date", "2026-12-21"], "in the future", id="future"),
        pytest.param(["--start-date", "2026-11-22", "--end-date", "2026-11-23"], "is too old", id="too_old"),
        pytest.param(["--start-date", "20.12.2026", "--end-date", "2026-12-20"], "invalid", id="wrong_format"),
    ],
)
def test_script_rejects_invalid_dates_before_connecting(run_script, monkeypatch, capsys, args, message):
    def fail(**kwargs: object) -> None:
        raise AssertionError("The script connected to the cloud before checking the dates")

    monkeypatch.setattr(storage, "Client", fail)
    monkeypatch.setattr(bigquery, "Client", fail)

    assert run_script(*args) == 2
    assert message in capsys.readouterr().err
