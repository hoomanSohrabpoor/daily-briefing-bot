import asyncio

from app import config, handlers, scheduler, tasks
from tests.conftest import OWNER, STRANGER, buttons


def say(telegram, text, user=OWNER):
    update = {"update_id": 1, "message": {"from": {"id": user}, "chat": {"id": user}, "text": text}}
    asyncio.run(handlers.handle_update(update, telegram))
    return telegram.last


def tap(telegram, data, user=OWNER):
    telegram.sent.clear()
    update = {"update_id": 2, "callback_query": {
        "id": "q", "from": {"id": user}, "data": data, "message": {"chat": {"id": user}, "message_id": 5},
    }}
    asyncio.run(handlers.handle_update(update, telegram))
    return telegram.sent


def test_owner_lock(telegram):
    assert say(telegram, "/tasks", user=STRANGER) is None
    assert tap(telegram, f"toggle:1:{tasks.today()}:m", user=STRANGER) == []


def test_add_and_list(telegram):
    assert "Added <b>Gym</b> (every day)" in say(telegram, "/add Gym daily")["text"]
    say(telegram, "/add Read daily")
    reply = say(telegram, "/tasks")
    assert "0 of 2 done" in reply["text"]
    assert buttons(reply["keyboard"]) == ["⬜ Gym", "⬜ Read"]


def test_task_names_are_escaped(telegram):
    reply = say(telegram, "/add <b>Bold</b> daily")
    assert "&lt;b&gt;Bold&lt;/b&gt;" in reply["text"]


def test_errors_are_shown_to_the_user(telegram):
    say(telegram, "/add Gym daily")
    assert "already have" in say(telegram, "/add gym daily")["text"]
    assert "no task number 9" in say(telegram, "/done 9")["text"]
    assert "/help" in say(telegram, "hello")["text"]


def test_done_by_number_and_without_slash(telegram):
    say(telegram, "/add Gym daily")
    say(telegram, "/add Read daily")
    assert "Read</b> is done" in say(telegram, "/done 2")["text"]
    assert "Gym</b> is done" in say(telegram, "done gym")["text"]


def test_button_toggles_and_edits(telegram):
    say(telegram, "/add Gym daily")
    day = tasks.today()
    sent = tap(telegram, f"toggle:1:{day}:m")
    assert [s["kind"] for s in sent] == ["answer", "edit"]
    assert sent[0]["text"] == "Done ✅"
    assert buttons(sent[1]["keyboard"]) == ["✅ Gym"]


def test_old_button_format_still_works(telegram):
    say(telegram, "/add Gym daily")
    assert tap(telegram, f"toggle:1:{tasks.today()}")[0]["text"] == "Done ✅"


def test_evening_skip_button(telegram):
    say(telegram, "/add Gym daily")
    say(telegram, "/add Read daily")
    sent = tap(telegram, f"skip:{tasks.today()}")
    assert sent[0]["text"] == "Skipped 2 task(s)"
    assert buttons(sent[1]["keyboard"]) == ["⏭ Gym", "⏭ Read"]


def test_unknown_button(telegram):
    assert tap(telegram, "bogus:1")[0]["text"] == "Unknown button."
    assert tap(telegram, "snooze:abc")[0]["text"] == "Unknown button."


def test_snooze_schedules_one_job(telegram):
    async def run():
        sched = scheduler.create_scheduler(telegram)
        sched.start()
        try:
            for minutes in ("60", "30"):
                await handlers.handle_update({"update_id": 3, "callback_query": {
                    "id": "q", "from": {"id": OWNER}, "data": f"snooze:{minutes}",
                    "message": {"chat": {"id": OWNER}, "message_id": 5}}}, telegram)
            return [job.id for job in sched.get_jobs()]
        finally:
            sched.shutdown(wait=False)

    job_ids = asyncio.run(run())
    assert job_ids.count("snooze") == 1     # the second snooze replaced the first
    assert telegram.last["text"].startswith("⏰ OK, I'll remind you at")


def test_briefing_command_sends_two_messages(telegram):
    say(telegram, "/add Gym daily")
    telegram.sent.clear()
    say(telegram, "/briefing")
    assert len(telegram.sent) == 2
    assert "Good morning" in telegram.sent[0]["text"]
    assert all(s["chat_id"] == config.OWNER_ID for s in telegram.sent)


def test_stats_command(telegram):
    assert "No stats yet" in say(telegram, "/stats")["text"]
    say(telegram, "/add Gym daily")
    say(telegram, "/done gym")
    assert "██████████ 100% (1/1)" in say(telegram, "/stats")["text"]
