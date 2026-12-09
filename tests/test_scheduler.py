from datetime import datetime
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger

from gradebook.scheduler import is_overdue, latest_due, read_last_attempt

TZ = ZoneInfo("America/Chicago")
TRIGGER = CronTrigger.from_crontab("0 17 * * *", timezone=TZ)


def at(day, hour, minute=0):
    return datetime(2026, 12, day, hour, minute, tzinfo=TZ)


def test_latest_due_is_todays_run_after_five():
    assert latest_due(TRIGGER, at(8, 18, 8)) == at(8, 17)


def test_latest_due_is_yesterdays_run_before_five():
    assert latest_due(TRIGGER, at(8, 9)) == at(7, 17)


def test_missed_run_while_asleep_is_overdue():
    # Last scrape Dec 7 evening, laptop asleep through Dec 8 5 PM, woke at 6:08 PM.
    assert is_overdue(TRIGGER, at(8, 18, 8), at(7, 20, 5))


def test_not_overdue_after_todays_attempt():
    assert not is_overdue(TRIGGER, at(8, 18, 8), at(8, 17, 0))


def test_not_overdue_before_five_when_yesterday_ran():
    assert not is_overdue(TRIGGER, at(8, 16), at(7, 17, 1))


def test_never_attempted_is_overdue():
    assert is_overdue(TRIGGER, at(8, 18), None)


def test_read_last_attempt(tmp_path):
    p = tmp_path / "last.txt"
    assert read_last_attempt(p, TZ) is None
    p.write_text("garbage")
    assert read_last_attempt(p, TZ) is None
    p.write_text(at(8, 17).isoformat())
    assert read_last_attempt(p, TZ) == at(8, 17)
