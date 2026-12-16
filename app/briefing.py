"""Build the bot's messages: the morning briefing, the task list and the evening check."""
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape

import jdatetime
from sqlalchemy import Connection

from app import config, db, tasks, weather
from app.telegram import Telegram


@dataclass
class Reply:
    text: str
    keyboard: dict | None = None


def _label(task: tasks.Task, streak: int) -> str:
    icon = "✅" if task.done else "⏭" if task.status == "skipped" else "⬜"
    return f"{icon} {task.name}" + (f"  🔥{streak}" if streak >= 2 else "")


def task_list(conn: Connection, day: date, evening: bool = False) -> Reply:
    """The day's tasks as a message with one button per task.

    The evening version has its own header and a "skip the rest" button.
    """
    items = tasks.for_day(conn, day)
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


def weekly_report(conn: Connection, day: date) -> Reply | None:
    """Last 7 days per task, with a text bar chart. None if there's nothing to report."""
    rows = tasks.stats(conn, day)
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


async def send_morning(telegram: Telegram) -> None:
    """Two messages: the header, then the task list. Only the list is edited when a button is tapped."""
    day = tasks.today()
    await telegram.send_message(config.OWNER_ID, morning_header(day, await weather.fetch_today()))
    with db.connect() as conn:
        reply = task_list(conn, day)
    await telegram.send_message(config.OWNER_ID, reply.text, reply.keyboard)


async def send_evening(telegram: Telegram) -> None:
    """Remind about open tasks. Stay quiet on days with no tasks."""
    day = tasks.today()
    with db.connect() as conn:
        items = tasks.for_day(conn, day)
        reply = task_list(conn, day, evening=True)
    if not items:
        return
    if not any(task.open for task in items):
        reply = Reply("🌙 <b>Evening check</b>\nEverything is done or skipped today. 🎉")
    await telegram.send_message(config.OWNER_ID, reply.text, reply.keyboard)


async def send_weekly(telegram: Telegram) -> None:
    with db.connect() as conn:
        reply = weekly_report(conn, tasks.today())
    if reply:
        await telegram.send_message(config.OWNER_ID, reply.text)
