"""Turn Telegram updates into actions. Used by both the webhook and the polling script."""
import logging
from datetime import date
from html import escape

from app import briefing, config, db, scheduler, tasks
from app.briefing import Reply, task_list
from app.telegram import Telegram, TelegramError

logger = logging.getLogger(__name__)

HELP = """<b>What I can do</b>
/tasks – today's tasks, tap one to mark it done
/add Gym daily – a task for every day
/add Gym mon,wed,fri – a task for some weekdays
/add Call bank – a one-time task for today
/done 2 or /done gym – mark a task done
/remove Gym – delete a task
/stats – the last 7 days, with streaks 🔥
/briefing – send the morning briefing now
/help – this message

Every day I send the briefing at {morning} and check what's left at {evening}.
Every {weekly_day} at {weekly_time} I send the weekly report."""


def cmd_help(conn, args: str, day: date) -> Reply:
    return Reply(HELP.format(
        morning=config.MORNING_TIME,
        evening=config.EVENING_TIME,
        weekly_day=config.WEEKLY_REPORT_DAY.capitalize(),
        weekly_time=config.WEEKLY_REPORT_TIME,
    ))


def cmd_tasks(conn, args: str, day: date) -> Reply:
    return task_list(conn, day)


def cmd_add(conn, args: str, day: date) -> Reply:
    task = tasks.add(conn, args, day)
    return Reply(f"Added <b>{escape(task.name)}</b> ({tasks.describe_schedule(task.schedule)}).")


def cmd_done(conn, args: str, day: date) -> Reply:
    if not args:
        raise tasks.TaskError("Which task? For example: /done 2 or /done gym")
    task = tasks.resolve(conn, args, day)
    tasks.set_done(conn, task.id, day, True)
    return Reply(f"✅ <b>{escape(task.name)}</b> is done.")


def cmd_remove(conn, args: str, day: date) -> Reply:
    if not args:
        raise tasks.TaskError("Which task? For example: /remove Gym")
    name = tasks.remove(conn, args)
    return Reply(f"Removed <b>{escape(name)}</b>.")


def cmd_stats(conn, args: str, day: date) -> Reply:
    return briefing.weekly_report(conn, day) or Reply("No stats yet. Add a task with /add Gym daily")


COMMANDS = {
    "/start": cmd_help,
    "/help": cmd_help,
    "/tasks": cmd_tasks,
    "/add": cmd_add,
    "/done": cmd_done,
    "done": cmd_done,  # "done gym" works without the slash too
    "/remove": cmd_remove,
    "/stats": cmd_stats,
}


async def handle_update(update: dict, telegram: Telegram) -> None:
    if "callback_query" in update:
        await handle_button(update["callback_query"], telegram)
        return

    message = update.get("message")
    if not message or "text" not in message:
        return
    user_id = message["from"]["id"]
    if user_id != config.OWNER_ID:
        logger.info("Ignored a message from user %s", user_id)
        return

    command, _, args = message["text"].strip().partition(" ")
    command = command.lower().split("@")[0]  # "/tasks@MyBot" -> "/tasks"
    if command == "/briefing":
        # Sends two messages, so it doesn't fit the one-reply pattern below.
        await briefing.send_morning(telegram)
        return
    handler = COMMANDS.get(command)
    if handler is None:
        reply = Reply("I don't know that one. Send /help to see what I can do.")
    else:
        try:
            with db.connect() as conn:
                reply = handler(conn, args.strip(), tasks.today())
        except tasks.TaskError as error:
            reply = Reply(escape(str(error)))
    await telegram.send_message(message["chat"]["id"], reply.text, reply.keyboard)


def _parse_button(data: str) -> tuple[str, int | None, date, bool]:
    """'toggle:3:2026-12-16:e' or 'skip:2026-12-16' -> (action, task_id, day, evening)."""
    parts = data.split(":")
    if parts[0] == "toggle" and len(parts) in (3, 4):  # 3 parts: buttons sent before Step 5
        return "toggle", int(parts[1]), date.fromisoformat(parts[2]), parts[3:] == ["e"]
    if parts[0] == "skip" and len(parts) == 2:
        return "skip", None, date.fromisoformat(parts[1]), True
    raise ValueError(data)


async def handle_button(query: dict, telegram: Telegram) -> None:
    if query["from"]["id"] != config.OWNER_ID:
        logger.info("Ignored a button tap from user %s", query["from"]["id"])
        return

    data = query.get("data", "")
    if data.startswith("snooze:"):
        minutes = data.removeprefix("snooze:")
        if not minutes.isdigit():
            await telegram.answer_callback(query["id"], "Unknown button.")
            return
        run_at = scheduler.snooze_evening(telegram, int(minutes))
        await telegram.answer_callback(query["id"], f"⏰ OK, I'll remind you at {run_at:%H:%M}")
        return

    try:
        action, task_id, day, evening = _parse_button(data)
        with db.connect() as conn:
            if action == "toggle":
                popup = "Done ✅" if tasks.toggle(conn, task_id, day) else "Marked as not done"
            else:
                popup = f"Skipped {tasks.skip_open(conn, day)} task(s)"
            reply = task_list(conn, day, evening)
    except tasks.TaskError as error:
        await telegram.answer_callback(query["id"], str(error))
        return
    except ValueError:  # button data we don't understand
        await telegram.answer_callback(query["id"], "Unknown button.")
        return

    await telegram.answer_callback(query["id"], popup)
    message = query.get("message")
    if message:
        try:
            await telegram.edit_message(message["chat"]["id"], message["message_id"], reply.text, reply.keyboard)
        except TelegramError as error:
            # Two fast taps can try to set the same text twice. That's harmless.
            if "message is not modified" not in str(error):
                raise
