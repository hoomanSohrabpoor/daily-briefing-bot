"""Build the bot's messages: the morning briefing, the task list and the evening check."""
import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from html import escape

import jdatetime
from sqlalchemy import Connection

from app import alerts, db, tasks, users, weather
from app.telegram import Telegram, TelegramError

logger = logging.getLogger(__name__)


@dataclass
class Reply:
    text: str
    keyboard: dict | None = None
    # Extra messages to other people, as (chat_id, text). For example: telling someone they were removed.
    notify: list[tuple[int, str]] = field(default_factory=list)


def _label(task: tasks.Task, streak: int) -> str:
    icon = "✅" if task.done else "⏭" if task.status == "skipped" else "⬜"
    return f"{icon} {task.name}" + (f"  🔥{streak}" if streak >= 2 else "")


def task_list(conn: Connection, user_id: int, day: date, evening: bool = False) -> Reply:
    """The user's tasks for the day as a message with one button per task.

    The evening version has its own header and a "skip the rest" button.
    """
    items = tasks.for_day(conn, user_id, day)
    day_text = f"{day:%A, %b} {day.day}"
    header = f"🌙 <b>Evening check</b> – {day_text}" if evening else f"<b>Tasks for {day_text}</b>"
    if not items:
        return Reply(f"{header}\nNothing to do. Add a task with /add Gym daily")

    done = sum(task.done for task in items)
    skipped = sum(task.status == "skipped" for task in items)
    still_open = len(items) - done - skipped
    text = f"{header}\n{done} of {len(items)} done"
    if skipped:
        text += f", {skipped} skipped"
    if done == len(items):
        text += " 🎉"

    view = "e" if evening else "m"
    rows = [
        # Button labels are plain text (no HTML), so no escaping is needed here.
        # The day is part of the button data, so tapping yesterday's list changes yesterday.
        [{"text": _label(task, tasks.streak(conn, task, day)), "callback_data": f"toggle:{task.id}:{day}:{view}"}]
        for task in items
    ]
    if evening and still_open:
        rows.append([
            {"text": "⏰ Remind me in 1 hour", "callback_data": "snooze:60"},
            {"text": "⏭ Skip the rest today", "callback_data": f"skip:{day}"},
        ])
    return Reply(text, {"inline_keyboard": rows})


def _bar(percent: int, width: int = 10) -> str:
    filled = round(percent / 100 * width)
    return "█" * filled + "░" * (width - filled)


def weekly_report(conn: Connection, user_id: int, day: date) -> Reply | None:
    """Last 7 days per task, with a text bar chart. None if there's nothing to report."""
    rows = tasks.stats(conn, user_id, day)
    if not rows:
        return None
    first_day = day - timedelta(days=6)
    lines = [f"📊 <b>Last 7 days</b> – {first_day:%b} {first_day.day} to {day:%b} {day.day}"]
    for row in rows:
        streak = f"  🔥{row.streak}" if row.streak >= 2 else ""
        lines.append(f"\n<b>{escape(row.name)}</b>{streak}\n{_bar(row.percent)} {row.percent}% ({row.done}/{row.due})")
    total_done = sum(row.done for row in rows)
    total_due = sum(row.due for row in rows)
    lines.append(f"\nOverall: {round(100 * total_done / total_due)}% of due tasks done")
    return Reply("\n".join(lines))


PERSIAN_MONTHS = [
    "فروردین", "اردیبهشت", "خرداد", "تیر", "مرداد", "شهریور",
    "مهر", "آبان", "آذر", "دی", "بهمن", "اسفند",
]
# Indexed by date.weekday(): Monday is 0. "‌" is the zero-width non-joiner (half-space).
PERSIAN_WEEKDAYS = ["دوشنبه", "سه‌شنبه", "چهارشنبه", "پنج‌شنبه", "جمعه", "شنبه", "یکشنبه"]
PERSIAN_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def persian_date(day: date) -> str:
    """date(2026, 12, 16) -> 'چهارشنبه ۲۵ آذر ۱۴۰۵'"""
    jalali = jdatetime.date.fromgregorian(date=day)
    text = f"{PERSIAN_WEEKDAYS[day.weekday()]} {jalali.day} {PERSIAN_MONTHS[jalali.month - 1]} {jalali.year}"
    return text.translate(PERSIAN_DIGITS)


def morning_header(day: date, weather_today: weather.Weather | None) -> str:
    return (
        "☀️ <b>Good morning!</b>\n"
        f"{persian_date(day)}\n"
        f"{day:%A, %B} {day.day}, {day.year}\n\n"
        f"{weather.render(weather_today)}"
    )


def _recipients(only: users.User | None) -> list[users.User]:
    """One user (a command or a snooze), or everyone (a scheduled job). Only people who are still members."""
    with db.connect() as conn:
        if only:
            # Checked again now: a snooze set earlier must not reach someone who was removed since.
            member = users.get(conn, only.id)
            return [member] if member else []
        return users.all_active(conn)


async def _send_each(telegram: Telegram, recipients: list[users.User], build) -> None:
    """Send each user their own messages. One failing user must not stop the others."""
    for user in recipients:
        try:
            with db.connect() as conn:
                messages = build(conn, user)
            for reply in messages:
                await telegram.send_message(user.chat_id, reply.text, reply.keyboard)
        except TelegramError as error:
            if error.code == 403:  # the user blocked the bot: stop sending to them
                with db.connect() as conn:
                    users.deactivate(conn, user.id)
                logger.info("User %s blocked the bot; deactivated", user.id)
            else:
                logger.exception("Could not send to user %s", user.id)
                await alerts.alert(telegram, f"sending a scheduled message to {user.id}", error)
        except Exception as error:
            logger.exception("Could not send to user %s", user.id)
            await alerts.alert(telegram, f"preparing a scheduled message for {user.id}", error)


async def send_morning(telegram: Telegram, only: users.User | None = None) -> None:
    """Two messages per user: the header, then their task list (only the list is edited on taps)."""
    day = tasks.today()
    header = Reply(morning_header(day, await weather.fetch_today()))  # one weather call for everyone

    def build(conn, user):
        return [header, task_list(conn, user.id, day)]

    await _send_each(telegram, _recipients(only), build)


async def send_evening(telegram: Telegram, only: users.User | None = None, day: date | None = None) -> None:
    """Remind each user about open tasks. Stay quiet for users with no tasks that day.

    `day` is set by a snooze, so a reminder that arrives after midnight is still about the evening it came from.
    """
    day = day or tasks.today()

    def build(conn, user):
        items = tasks.for_day(conn, user.id, day)
        if not items:
            return []
        if not any(task.open for task in items):
            return [Reply("🌙 <b>Evening check</b>\nEverything is done or skipped today. 🎉")]
        return [task_list(conn, user.id, day, evening=True)]

    await _send_each(telegram, _recipients(only), build)


async def send_weekly(telegram: Telegram, only: users.User | None = None) -> None:
    day = tasks.today()

    def build(conn, user):
        report = weekly_report(conn, user.id, day)
        return [report] if report else []

    await _send_each(telegram, _recipients(only), build)
