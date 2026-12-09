"""Keeps the container alive and runs the pipeline on a cron schedule.

A laptop that is asleep at the scheduled time misses the cron tick, and a restarted
container forgets it. So besides the cron job, a check every few minutes asks: has the
most recent scheduled time passed without an attempt? If so, run once now. The time of
the last attempt is kept in DATA_DIR, so it survives restarts, and a failed attempt is
not repeated until the next scheduled time (no extra Skyward logins).
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path
from threading import Lock
from zoneinfo import ZoneInfo

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from .config import Settings
from .pipeline import refresh_dashboard, run_once

log = logging.getLogger(__name__)

CATCH_UP_EVERY_MINUTES = 5
LAST_ATTEMPT_FILE = "last_scheduled_attempt.txt"

_run_lock = Lock()


def last_attempt_path(settings: Settings) -> Path:
    return Path(settings.data_dir) / LAST_ATTEMPT_FILE


def read_last_attempt(path: Path, tz: ZoneInfo) -> datetime | None:
    try:
        value = datetime.fromisoformat(path.read_text(encoding="utf-8").strip())
    except (FileNotFoundError, ValueError):
        return None
    return value if value.tzinfo else value.replace(tzinfo=tz)


def latest_due(trigger: CronTrigger, now: datetime) -> datetime | None:
    """The most recent scheduled time at or before now (looking back up to 8 days)."""
    due = None
    t = trigger.get_next_fire_time(None, now - timedelta(days=8))
    while t is not None and t <= now:
        due = t
        t = trigger.get_next_fire_time(t, t + timedelta(seconds=1))
    return due


def is_overdue(trigger: CronTrigger, now: datetime, last_attempt: datetime | None) -> bool:
    due = latest_due(trigger, now)
    return due is not None and (last_attempt is None or last_attempt < due)


def _job(settings: Settings, reason: str) -> None:
    if not _run_lock.acquire(blocking=False):
        log.info("A run is already in progress; skipping %s run", reason)
        return
    try:
        tz = ZoneInfo(settings.timezone)
        path = last_attempt_path(settings)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(datetime.now(tz).isoformat(), encoding="utf-8")
        log.info("Starting %s run", reason)
        run_once(settings)
    except Exception:
        # Already logged in run_once; keep the scheduler alive for tomorrow.
        log.error("Scheduled run gave up after retries")
    finally:
        _run_lock.release()


def _catch_up(settings: Settings, trigger: CronTrigger) -> None:
    tz = ZoneInfo(settings.timezone)
    now = datetime.now(tz)
    if is_overdue(trigger, now, read_last_attempt(last_attempt_path(settings), tz)):
        log.info("Missed the scheduled run at %s (asleep or restarted); running now",
                 latest_due(trigger, now))
        _job(settings, "catch-up")


def start(settings: Settings) -> None:
    settings.require_credentials()
    tz = ZoneInfo(settings.timezone)
    scheduler = BlockingScheduler(timezone=tz)
    trigger = CronTrigger.from_crontab(settings.schedule_cron, timezone=tz)
    scheduler.add_job(
        _job, trigger, args=[settings, "scheduled"], id="gradebook",
        max_instances=1, coalesce=True, misfire_grace_time=600,
    )
    # Runs right after start-up too, so a restart after a missed run catches up.
    scheduler.add_job(
        _catch_up, "interval", minutes=CATCH_UP_EVERY_MINUTES, args=[settings, trigger],
        id="catch-up", max_instances=1, coalesce=True, misfire_grace_time=None,
        next_run_time=datetime.now(tz) + timedelta(seconds=30),
    )

    # Make sure the dashboard page exists (and shows the last check) as soon as we start.
    refresh_dashboard(settings)

    if settings.run_on_start:
        log.info("RUN_ON_START is set: running now")
        _job(settings, "start-up")
    elif read_last_attempt(last_attempt_path(settings), tz) is None:
        # First start with this version: count the newest saved scrape as the last
        # attempt, so upgrading doesn't trigger a login by itself.
        _seed_last_attempt(settings, tz)

    next_run = trigger.get_next_fire_time(None, datetime.now(tz))
    log.info("Scheduler started (%s, %s). Next run: %s", settings.schedule_cron, settings.timezone, next_run)
    scheduler.start()


def _seed_last_attempt(settings: Settings, tz: ZoneInfo) -> None:
    snapshots = sorted((Path(settings.data_dir) / "snapshots").glob("grades_*.csv"))
    if not snapshots:
        return
    stamp = datetime.fromtimestamp(snapshots[-1].stat().st_mtime, tz)
    last_attempt_path(settings).write_text(stamp.isoformat(), encoding="utf-8")
    log.info("Last scrape on record: %s", stamp)
