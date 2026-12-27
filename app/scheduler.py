"""Scheduled jobs: the morning briefing, the evening check, the weekly report and snoozes."""
import logging
from collections.abc import Awaitable, Callable
from datetime import datetime, time, timedelta

import httpx
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger
from apscheduler.triggers.interval import IntervalTrigger

from app import alerts, briefing, config, db, tasks, users
from app.telegram import Telegram

logger = logging.getLogger(__name__)

Sender = Callable[[Telegram], Awaitable[None]]
JOBS: dict[str, Sender] = {
    "morning": briefing.send_morning,
    "evening": briefing.send_evening,
    "weekly": briefing.send_weekly,
}

# The running scheduler, so a button tap can add a one-time job (snooze).
_scheduler: AsyncIOScheduler | None = None


def _parse(time_text: str) -> time:
    hour, minute = (int(part) for part in time_text.split(":"))
    return time(hour, minute)


def _at(time_text: str, day_of_week: str = "*") -> CronTrigger:
    """'08:00' -> a trigger that fires at 08:00 in our time zone (every day by default)."""
    at = _parse(time_text)
    return CronTrigger(day_of_week=day_of_week, hour=at.hour, minute=at.minute, timezone=config.TIMEZONE)


async def run_once(job: str, telegram: Telegram) -> None:
    """Send a scheduled message at most once per day.

    Both the scheduler and the startup catch-up call this, so the day it was sent
    is saved in the database and checked first.
    """
    key = f"{job}_sent"
    day = tasks.today().isoformat()
    try:
        with db.connect() as conn:
            if db.get_state(conn, key) == day:
                return
        await JOBS[job](telegram)
        with db.connect() as conn:
            db.set_state(conn, key, day)
    except Exception as error:
        # Without this, a failed briefing would only show up in the server logs.
        logger.exception("The %s job failed", job)
        await alerts.alert(telegram, f"sending the {job} message", error)


async def catch_up(telegram: Telegram) -> None:
    """After a restart, send today's message if its time already passed while the bot was off."""
    now = datetime.now(config.TIMEZONE)
    clock = now.time()
    try:
        if _parse(config.MORNING_TIME) <= clock < _parse(config.EVENING_TIME):
            await run_once("morning", telegram)
        elif clock >= _parse(config.EVENING_TIME):
            await run_once("evening", telegram)
        weekly_day = config.WEEKLY_REPORT_DAY.lower()[:3]
        if tasks.WEEKDAYS[now.weekday()] == weekly_day and clock >= _parse(config.WEEKLY_REPORT_TIME):
            await run_once("weekly", telegram)
    except Exception as error:
        logger.exception("Catch-up after restart failed")
        await alerts.alert(telegram, "catching up after a restart", error)


async def keep_awake() -> None:
    """Render's free plan sleeps after 15 minutes without requests.

    Calling our own public address goes out to the internet and back in through Render's front door,
    so it counts as a visitor. Every 10 minutes means the bot never sleeps. cron-job.org stays as a backup.
    """
    try:
        async with httpx.AsyncClient(timeout=30, proxy=config.PROXY_URL, trust_env=False) as client:
            await client.get(f"{config.PUBLIC_URL}/health")
    except httpx.HTTPError as error:
        logger.warning("Keep-awake ping failed: %r", error)


def next_runs() -> dict[str, datetime]:
    """When each scheduled job runs next (for /status). Empty if the scheduler isn't running."""
    if _scheduler is None:
        return {}
    return {job.id: job.next_run_time for job in _scheduler.get_jobs() if job.next_run_time}


def create_scheduler(telegram: Telegram) -> AsyncIOScheduler:
    global _scheduler
    scheduler = AsyncIOScheduler(timezone=config.TIMEZONE)
    # misfire_grace_time: if the computer was asleep at 08:00 and wakes up within
    # an hour, still send it. coalesce: if several runs were missed, send only one.
    options = {"misfire_grace_time": 3600, "coalesce": True}
    scheduler.add_job(run_once, _at(config.MORNING_TIME), args=["morning", telegram], id="morning", **options)
    scheduler.add_job(run_once, _at(config.EVENING_TIME), args=["evening", telegram], id="evening", **options)
    scheduler.add_job(
        run_once,
        _at(config.WEEKLY_REPORT_TIME, config.WEEKLY_REPORT_DAY),
        args=["weekly", telegram],
        id="weekly",
        **options,
    )
    if config.PUBLIC_URL:  # only on a server; locally there's nothing to keep awake
        scheduler.add_job(keep_awake, IntervalTrigger(minutes=10), id="keep_awake", coalesce=True)
    _scheduler = scheduler
    return scheduler


def snooze_evening(telegram: Telegram, user: users.User, minutes: int) -> datetime:
    """Send this user's evening check again in `minutes`. A new snooze replaces their older one.

    Snoozes live in memory only, so a server restart forgets them.
    """
    if _scheduler is None:
        raise RuntimeError("The scheduler is not running.")
    run_at = datetime.now(config.TIMEZONE) + timedelta(minutes=minutes)
    _scheduler.add_job(
        # The day is fixed now: a snooze from 23:20 must not show tomorrow's list at 00:20.
        briefing.send_evening, DateTrigger(run_at), args=[telegram, user, tasks.today()],
        id=f"snooze:{user.id}", replace_existing=True,
        misfire_grace_time=600,  # the default is 1 second; a busy moment shouldn't drop the reminder
    )
    return run_at
