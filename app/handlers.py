"""Turn Telegram updates into actions. Used by both the webhook and the polling script."""
import asyncio
import logging
import time
from datetime import date
from html import escape

from sqlalchemy import text

from app import ai, alerts, briefing, config, db, scheduler, tasks, users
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

OWNER_HELP = """

<b>Only for you (the owner)</b>
/status – is the bot healthy? (checks the database live)
/users – who uses the bot
/kick 123456789 – remove a user by their ID"""

AI_HELP = """
🤖 AI chat – tap the button at the bottom (or /ai) to ask an AI anything; /exit to stop"""

NOT_A_MEMBER = "This is a private bot. If a friend gave you an invite code, send: /join CODE"
KICKED = "The owner removed you from this bot, so it won't answer you anymore. 👋"


# Every command gets the database connection, the user, the text after the command and today's date,
# and returns a Reply. It never sends anything itself, which keeps it easy to test.

def cmd_help(conn, user: users.User, args: str, day: date) -> Reply:
    text = HELP.format(
        morning=config.MORNING_TIME,
        evening=config.EVENING_TIME,
        weekly_day=config.WEEKLY_REPORT_DAY.capitalize(),
        weekly_time=config.WEEKLY_REPORT_TIME,
    )
    if user.id != config.OWNER_ID:
        return Reply(text)
    if ai.enabled():
        # The owner gets the 🤖 AI chat button at the bottom of the chat.
        return Reply(text + OWNER_HELP + AI_HELP, MAIN_KEYBOARD)
    return Reply(text + OWNER_HELP)


def cmd_tasks(conn, user: users.User, args: str, day: date) -> Reply:
    return task_list(conn, user.id, day)


def cmd_add(conn, user: users.User, args: str, day: date) -> Reply:
    task = tasks.add(conn, user.id, args, day)
    return Reply(f"Added <b>{escape(task.name)}</b> ({tasks.describe_schedule(task.schedule)}).")


def cmd_done(conn, user: users.User, args: str, day: date) -> Reply:
    if not args:
        raise tasks.TaskError("Which task? For example: /done 2 or /done gym")
    task = tasks.resolve(conn, user.id, args, day)
    tasks.set_done(conn, task.id, day, True)
    return Reply(f"✅ <b>{escape(task.name)}</b> is done.")


def cmd_remove(conn, user: users.User, args: str, day: date) -> Reply:
    if not args:
        raise tasks.TaskError("Which task? For example: /remove Gym")
    name = tasks.remove(conn, user.id, args, day)
    return Reply(f"Removed <b>{escape(name)}</b>.")


def cmd_stats(conn, user: users.User, args: str, day: date) -> Reply:
    return briefing.weekly_report(conn, user.id, day) or Reply("No stats yet. Add a task with /add Gym daily")


def cmd_join(conn, user: users.User, args: str, day: date) -> Reply:
    return Reply("You're already in. Send /help to see what I can do.")


def cmd_users(conn, user: users.User, args: str, day: date) -> Reply:
    members = users.all_active(conn)
    lines = [f"• {escape(member.name) or '(no name)'} – <code>{member.id}</code>" for member in members]
    return Reply(f"<b>Users ({len(members)})</b>\n" + "\n".join(lines))


def cmd_kick(conn, user: users.User, args: str, day: date) -> Reply:
    if not args.isdigit():
        raise tasks.TaskError("Whose ID? Send /users to see them, then: /kick 123456789")
    if int(args) == config.OWNER_ID:
        raise tasks.TaskError("You can't remove yourself.")
    member = users.get(conn, int(args))
    if member is None or not users.deactivate(conn, member.id):
        raise tasks.TaskError("No active user with that ID.")
    return Reply(
        f"Removed {escape(member.name) or 'them'}. I told them. Their tasks are kept, in case they join again.",
        notify=[(member.chat_id, KICKED)],
    )


COMMANDS = {
    "/start": cmd_help,
    "/help": cmd_help,
    "/tasks": cmd_tasks,
    "/add": cmd_add,
    "/done": cmd_done,
    "done": cmd_done,  # "done gym" works without the slash too
    "/remove": cmd_remove,
    "/stats": cmd_stats,
    "/join": cmd_join,
}
OWNER_COMMANDS = {
    "/users": cmd_users,
    "/kick": cmd_kick,
}


_STARTED = time.monotonic()


def status_report() -> str:
    """Owner-only health check: uptime, version, a live database test and the next scheduled messages."""
    up = int(time.monotonic() - _STARTED)
    lines = [
        "🩺 <b>Bot status</b>",
        f"Running for {up // 3600}h {up % 3600 // 60}m · version <code>{config.VERSION or 'local'}</code>",
    ]
    started = time.perf_counter()
    try:
        with db.connect() as conn:
            conn.execute(text("SELECT 1"))
            members = len(users.all_active(conn))
        lines.append(f"Database: ✅ OK ({(time.perf_counter() - started) * 1000:.0f} ms) · {members} member(s)")
    except Exception as error:
        lines.append(f"Database: ❌ <code>{escape(type(error).__name__)}</code>\n{escape(alerts.clean(str(error)))}")
    runs = scheduler.next_runs()
    if not runs:
        lines.append("Scheduler: ❌ not running")
    for job in ("morning", "evening", "weekly"):
        if job in runs:
            lines.append(f"Next {job} message: {runs[job]:%a %H:%M}")
    return "\n".join(lines)


def _join(conn, message: dict, code: str) -> Reply:
    """A stranger sent /join CODE."""
    if not code:
        # Tapping "/join" sends it right away, without the code.
        return Reply("Send the code in the same message, like this: /join yourcode")
    if not users.invite_code_is_valid(code):
        # Only lengths, never the codes themselves: enough to spot a missing setting or a typo.
        logger.info("Wrong invite code from %s (got %d characters, expected %d)",
                    message["from"]["id"], len(code), len(config.INVITE_CODE))
        return Reply("That invite code isn't right. Ask the person who invited you.")
    sender = message["from"]
    member = users.join(conn, sender["id"], message["chat"]["id"], _full_name(sender))
    logger.info("User %s joined", sender["id"])
    welcome = f"Welcome, {escape(member.name) or 'friend'}! 👋\n\n"
    return Reply(
        welcome + cmd_help(conn, member, "", tasks.today()).text,
        notify=[(config.OWNER_ID, f"✅ {_describe(sender)} joined with the invite code.")],
    )


def _start_from_stranger(conn, message: dict) -> Reply:
    """A non-member pressed Start: show the /join hint, and tell the owner (only the first time)."""
    sender = message["from"]
    seen_key = f"start_seen:{sender['id']}"
    if db.get_state(conn, seen_key):
        return Reply(NOT_A_MEMBER)
    db.set_state(conn, seen_key, tasks.today().isoformat())
    note = f"👀 {_describe(sender)} started your bot. They're not a member yet."
    return Reply(NOT_A_MEMBER, notify=[(config.OWNER_ID, note)])


def _full_name(sender: dict) -> str:
    return " ".join(filter(None, [sender.get("first_name"), sender.get("last_name")]))


def _describe(sender: dict) -> str:
    """'Sam (@sam_123, ID 123456789)' as HTML. Names are chosen by users, so they are escaped."""
    details = [f"@{escape(sender['username'])}"] if sender.get("username") else []
    details.append(f"ID <code>{sender['id']}</code>")
    return f"<b>{escape(_full_name(sender)) or 'Someone'}</b> ({', '.join(details)})"


async def _send(telegram: Telegram, chat_id: int, reply: Reply) -> None:
    """Send the reply, then any notes for other people. A failed note never breaks the reply."""
    await telegram.send_message(chat_id, reply.text, reply.keyboard)
    for other_chat_id, text in reply.notify:
        try:
            await telegram.send_message(other_chat_id, text)
        except TelegramError:
            # For example, they had already blocked the bot. The main action still happened.
            logger.info("Could not notify chat %s", other_chat_id)


async def handle_update(update: dict, telegram: Telegram) -> None:
    if "callback_query" in update:
        await handle_button(update["callback_query"], telegram)
        return

    message = update.get("message")
    if not message or "text" not in message:
        return
    if message["chat"].get("type", "private") != "private":
        return  # only private chats, never groups
    user_id = message["from"]["id"]
    command, _, args = message["text"].strip().partition(" ")
    command = command.lower().split("@")[0]  # "/tasks@MyBot" -> "/tasks"
    args = args.strip()

    if user_id == config.OWNER_ID and command == "/status":
        # Before any database use, so it still answers when the database is the problem.
        await telegram.send_message(message["chat"]["id"], status_report())
        return

    with db.connect() as conn:
        user = users.get(conn, user_id)
        if user is None and user_id == config.OWNER_ID:
            # The owner can always use the bot, even if their row was missing or switched off.
            user = users.join(conn, user_id, message["chat"]["id"], message["from"].get("first_name", "owner"))
        if user is None:
            # Not a member yet: only /join works. /start gets a hint; anything else is ignored.
            if command == "/join":
                reply = _join(conn, message, args)
            elif command == "/start":
                reply = _start_from_stranger(conn, message)
            else:
                logger.info("Ignored a message from non-member %s", user_id)
                return
    if user is None:
        await _send(telegram, message["chat"]["id"], reply)
        return

    if await _handle_ai(telegram, user, message):
        return
    if command == "/briefing":
        # Sends two messages, so it doesn't fit the one-reply pattern below.
        await briefing.send_morning(telegram, only=user)
        return
    handler = COMMANDS.get(command)
    if handler is None and user.id == config.OWNER_ID:
        handler = OWNER_COMMANDS.get(command)
    if handler is None:
        reply = Reply("I don't know that one. Send /help to see what I can do.")
    else:
        try:
            with db.connect() as conn:
                reply = handler(conn, user, args, tasks.today())
        except tasks.TaskError as error:
            reply = Reply(escape(str(error)))
    await _send(telegram, message["chat"]["id"], reply)


# ---------- AI chat (owner only) ----------

AI_BUTTON = "🤖 AI chat"
EXIT_AI_BUTTON = "⬅️ Exit AI"
# A "reply keyboard": buttons that stay at the bottom of the chat instead of the normal keyboard.
MAIN_KEYBOARD = {"keyboard": [[{"text": AI_BUTTON}]], "resize_keyboard": True, "is_persistent": True}
AI_KEYBOARD = {"keyboard": [[{"text": EXIT_AI_BUTTON}]], "resize_keyboard": True, "is_persistent": True}

_background: set = set()  # running AI answers; kept here so Python doesn't garbage-collect them midway


async def _handle_ai(telegram: Telegram, user: users.User, message: dict) -> bool:
    """Handle the AI buttons, and questions while AI chat is on. Returns True if the message was handled."""
    if user.id != config.OWNER_ID or not ai.enabled():
        return False
    text, chat_id = message["text"].strip(), message["chat"]["id"]
    if text in (AI_BUTTON, "/ai"):
        with db.connect() as conn:
            ai.turn_on(conn, user.id)
        await telegram.send_message(
            chat_id,
            "🤖 <b>AI chat is on.</b> Ask me anything, in any language.\n"
            "Your commands like /tasks still work. Tap <b>⬅️ Exit AI</b> to stop.",
            AI_KEYBOARD,
        )
        return True
    if text in (EXIT_AI_BUTTON, "/exit"):
        with db.connect() as conn:
            ai.turn_off(conn, user.id)
        await telegram.send_message(chat_id, "AI chat is off. Tap 🤖 AI chat any time.", MAIN_KEYBOARD)
        return True
    if text.startswith("/"):  # commands always work, even in AI chat
        return False
    with db.connect() as conn:
        if not ai.is_on(conn, user.id):
            return False
    # Answer in the background: Telegram expects the webhook to reply fast, and an AI answer takes seconds.
    task = asyncio.create_task(_answer_with_ai(telegram, user, chat_id, text))
    _background.add(task)
    task.add_done_callback(_background.discard)
    return True


async def _answer_with_ai(telegram: Telegram, user: users.User, chat_id: int, question: str) -> None:
    try:
        await telegram.send_typing(chat_id)
        with db.connect() as conn:
            messages = [*ai.history(conn, user.id), {"role": "user", "content": question}]
        try:
            answer = await ai.ask(messages)
        except ai.AIUnavailable as error:
            await telegram.send_message(chat_id, "Sorry, the AI isn't available right now. Try again in a minute.")
            await alerts.alert(telegram, "asking the AI", error)
            return
        with db.connect() as conn:
            ai.remember(conn, user.id, question, answer)
        for chunk in ai.split_long(answer):
            try:
                await telegram.send_message(chat_id, ai.to_telegram_html(chunk))
            except TelegramError:
                # If the formatting confused Telegram, send the same text plainly.
                await telegram.send_message(chat_id, escape(chunk))
    except Exception as error:
        logger.exception("AI answer failed")
        await alerts.alert(telegram, "answering with the AI", error)


async def finish_background() -> None:
    """Wait for AI answers still being prepared (used by the polling script and tests)."""
    while _background:
        await asyncio.gather(*list(_background), return_exceptions=True)


def _parse_button(data: str) -> tuple[str, int | None, date, bool]:
    """'toggle:3:2026-12-16:e' or 'skip:2026-12-16' -> (action, task_id, day, evening)."""
    parts = data.split(":")
    if parts[0] == "toggle" and len(parts) in (3, 4):  # 3 parts: buttons sent before Step 5
        return "toggle", int(parts[1]), date.fromisoformat(parts[2]), parts[3:] == ["e"]
    if parts[0] == "skip" and len(parts) == 2:
        return "skip", None, date.fromisoformat(parts[1]), True
    raise ValueError(data)


async def handle_button(query: dict, telegram: Telegram) -> None:
    with db.connect() as conn:
        user = users.get(conn, query["from"]["id"])
    if user is None:
        logger.info("Ignored a button tap from non-member %s", query["from"]["id"])
        return

    data = query.get("data", "")
    if data.startswith("snooze:"):
        minutes = data.removeprefix("snooze:")
        if not minutes.isdigit():
            await telegram.answer_callback(query["id"], "Unknown button.")
            return
        run_at = scheduler.snooze_evening(telegram, user, int(minutes))
        await telegram.answer_callback(query["id"], f"⏰ OK, I'll remind you at {run_at:%H:%M}")
        return

    try:
        action, task_id, day, evening = _parse_button(data)
        with db.connect() as conn:
            if action == "toggle":
                popup = "Done ✅" if tasks.toggle(conn, user.id, task_id, day) else "Marked as not done"
            else:
                popup = f"Skipped {tasks.skip_open(conn, user.id, day)} task(s)"
            reply = task_list(conn, user.id, day, evening)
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
