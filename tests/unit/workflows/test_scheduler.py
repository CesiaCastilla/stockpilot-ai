"""When the scheduler runs each job. Built, never started: no test waits for 06:00."""

from datetime import UTC, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from stockpilot.core.config import Settings
from stockpilot.workflows import daily_detection, sync_dealer_locations
from stockpilot.workflows.scheduler import (
    DAILY_DETECTION,
    MISFIRE_GRACE_SECONDS,
    SYNC_DEALER_LOCATIONS,
    build_scheduler,
)

STARTED = datetime(2026, 11, 30, 15, 30, tzinfo=UTC)


def _jobs(settings: Settings) -> dict[str, Any]:
    return {job.id: job for job in build_scheduler(settings, now=STARTED).get_jobs()}


def _next_run(settings: Settings, job_id: str, after: datetime) -> datetime:
    fire: datetime = _jobs(settings)[job_id].trigger.get_next_fire_time(None, after)
    return fire.astimezone(UTC)


def test_the_location_sync_comes_before_the_detection() -> None:
    assert list(_jobs(Settings(_env_file=None))) == [SYNC_DEALER_LOCATIONS, DAILY_DETECTION]


def _utc(month: int, day: int, hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2026, month, day, hour, minute, second, tzinfo=UTC)


@pytest.mark.parametrize(
    ("job_id", "now", "next_run"),
    [
        # Argentina has no daylight saving: 02:00 and 06:00 there are 05:00 and
        # 09:00 UTC all year.
        (DAILY_DETECTION, _utc(11, 26, 8, 59), _utc(11, 26, 9, 0)),
        (DAILY_DETECTION, _utc(11, 26, 9, 0, 1), _utc(11, 27, 9, 0)),
        (DAILY_DETECTION, _utc(7, 1, 23, 0), _utc(7, 2, 9, 0)),
        (SYNC_DEALER_LOCATIONS, _utc(11, 26, 4, 59), _utc(11, 26, 5, 0)),
        (SYNC_DEALER_LOCATIONS, _utc(11, 26, 5, 0, 1), _utc(11, 27, 5, 0)),
    ],
)
def test_runs_every_day_at_its_hour_in_buenos_aires(
    job_id: str, now: datetime, next_run: datetime
) -> None:
    assert _next_run(Settings(_env_file=None), job_id, now) == next_run


def test_the_location_sync_also_runs_when_the_scheduler_starts() -> None:
    jobs = _jobs(Settings(_env_file=None))

    assert jobs[SYNC_DEALER_LOCATIONS].next_run_time == STARTED
    # The detection calls the AI model: only at its hour, never because of a restart.
    assert getattr(jobs[DAILY_DETECTION], "next_run_time", None) is None


def test_times_and_time_zone_come_from_the_settings() -> None:
    settings = Settings(
        _env_file=None,
        dealer_location_sync_at=time(1, 15),
        daily_detection_at=time(21, 30),
        scheduler_timezone=ZoneInfo("UTC"),
    )
    noon = datetime(2026, 11, 26, 12, tzinfo=UTC)

    assert _next_run(settings, DAILY_DETECTION, noon) == datetime(2026, 11, 26, 21, 30, tzinfo=UTC)
    assert _next_run(settings, SYNC_DEALER_LOCATIONS, noon) == datetime(
        2026, 11, 27, 1, 15, tzinfo=UTC
    )


def test_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DEALER_LOCATION_SYNC_AT", "03:45")
    monkeypatch.setenv("DAILY_DETECTION_AT", "07:15")
    monkeypatch.setenv("SCHEDULER_TIMEZONE", "America/Argentina/Cordoba")

    settings = Settings(_env_file=None)

    assert settings.dealer_location_sync_at == time(3, 45)
    assert settings.daily_detection_at == time(7, 15)
    assert settings.scheduler_timezone == ZoneInfo("America/Argentina/Cordoba")


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("DAILY_DETECTION_AT", "25:00"),
        ("DEALER_LOCATION_SYNC_AT", "2am"),
        ("SCHEDULER_TIMEZONE", "America/Atlantis"),
    ],
)
def test_a_wrong_time_or_zone_fails_at_startup(
    monkeypatch: pytest.MonkeyPatch, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)

    with pytest.raises(ValidationError):
        Settings(_env_file=None)


@pytest.mark.parametrize("job_id", [SYNC_DEALER_LOCATIONS, DAILY_DETECTION])
def test_never_two_at_once_and_missed_days_run_once(job_id: str) -> None:
    job = _jobs(Settings(_env_file=None))[job_id]

    assert job.max_instances == 1
    assert job.coalesce is True
    assert job.misfire_grace_time == MISFIRE_GRACE_SECONDS


@pytest.mark.parametrize(
    ("job_id", "run"),
    [
        (SYNC_DEALER_LOCATIONS, sync_dealer_locations.run),
        (DAILY_DETECTION, daily_detection.run),
    ],
)
def test_each_job_runs_its_workflow_with_the_settings(job_id: str, run: object) -> None:
    settings = Settings(_env_file=None)

    job = _jobs(settings)[job_id]

    assert job.func is run
    assert job.args == (settings,)
