"""Runs the jobs on their schedule, in a process of its own.

Not inside the API: every worker or replica of it would run each job again, and
a server that scales to zero would sleep through the night. On the cloud, a
scheduler service would start `python -m stockpilot.workflows.<job>` instead:
the same jobs, another clock.

Run it with: uv run python -m stockpilot.workflows.scheduler
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time

import structlog
from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.util import undefined

from stockpilot.core.config import Settings, get_settings
from stockpilot.core.logging import configure_logging
from stockpilot.workflows import daily_detection, sync_dealer_locations

logger = structlog.get_logger(__name__)

SYNC_DEALER_LOCATIONS = "sync_dealer_locations"
DAILY_DETECTION = "daily_detection"
# Woken up late, for example after the machine slept through the hour: still
# run within this many seconds; later, wait for the next day.
MISFIRE_GRACE_SECONDS = 3600


@dataclass(frozen=True)
class ScheduledJob:
    id: str
    run: Callable[[Settings], int]
    at: time
    # Also once when the scheduler starts. Only for a job that costs nothing
    # when there is nothing to do: a laptop is rarely on at 02:00.
    on_start: bool = False


def scheduled_jobs(settings: Settings) -> list[ScheduledJob]:
    return [
        # Before the detection: a dealer added during the day has coordinates
        # by morning, so the agent can measure distances to it. Without new
        # dealers it does not call Georef.
        ScheduledJob(
            SYNC_DEALER_LOCATIONS,
            sync_dealer_locations.run,
            settings.dealer_location_sync_at,
            on_start=True,
        ),
        ScheduledJob(DAILY_DETECTION, daily_detection.run, settings.daily_detection_at),
    ]


def build_scheduler(settings: Settings, *, now: datetime | None = None) -> BlockingScheduler:
    zone = settings.scheduler_timezone
    started = now or datetime.now(zone)
    scheduler = BlockingScheduler(timezone=zone)
    for job in scheduled_jobs(settings):
        scheduler.add_job(
            job.run,
            CronTrigger(hour=job.at.hour, minute=job.at.minute, timezone=zone),
            args=[settings],
            id=job.id,
            name=job.id,
            # Never two at once, and several missed days make one run, not a burst.
            max_instances=1,
            coalesce=True,
            misfire_grace_time=MISFIRE_GRACE_SECONDS,
            # undefined: at its hour. None would pause the job.
            next_run_time=started if job.on_start else undefined,
        )
    return scheduler


def main(settings: Settings) -> None:  # pragma: no cover - blocks until stopped
    configure_logging(settings)
    scheduler = build_scheduler(settings)
    now = datetime.now(settings.scheduler_timezone)
    for job in scheduler.get_jobs():
        # Set only on a job that also runs at start; the others wait for their hour.
        next_run = getattr(job, "next_run_time", None) or job.trigger.get_next_fire_time(None, now)
        logger.info("job_scheduled", job=job.id, next_run_at=next_run.isoformat())
    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("scheduler_stopped")


if __name__ == "__main__":  # pragma: no cover
    main(get_settings())
