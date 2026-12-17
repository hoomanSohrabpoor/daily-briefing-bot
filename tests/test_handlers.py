import asyncio

from app import config, db, handlers, scheduler, tasks, users
from tests.conftest import FRIEND, INVITE_CODE, OWNER, STRANGER, buttons


def say(telegram, text, user=OWNER, chat_type="private", first_name="Sam", username=None):
    """Send a message as `user`; returns the bot's last reply to them, or None if it didn't answer them."""
    telegram.sent.clear()
    sender = {"id": user, "first_name": first_name, **({"username": username} if username else {})}
    update = {"update_id": 1, "message": {
        "from": sender, "chat": {"id": user, "type": chat_type}, "text": text,
    }}
    asyncio.run(handlers.handle_update(update, telegram))
    replies = [s for s in telegram.sent if s["chat_id"] == user]
    return replies[-1] if replies else None


def notes_to_owner(telegram):
    return [s["text"] for s in telegram.sent if s["chat_id"] == OWNER]


def tap(telegram, data, user=OWNER):
    telegram.sent.clear()
    update = {"update_id": 2, "callback_query": {
        "id": "q", "from": {"id": user}, "data": data, "message": {"chat": {"id": user}, "message_id": 5},
    }}
    asyncio.run(handlers.handle_update(update, telegram))
    return telegram.sent


def test_strangers_are_ignored_except_for_start_and_join(telegram):
    assert say(telegram, "/tasks", user=STRANGER) is None
    assert tap(telegram, f"toggle:1:{tasks.today()}:m", user=STRANGER) == []
    assert "/join CODE" in say(telegram, "/start", user=STRANGER)["text"]


def test_owner_hears_when_a_stranger_starts_the_bot_once(telegram):
    say(telegram, "/start", user=STRANGER, first_name="<b>Eve</b>", username="eve_99")
    [note] = notes_to_owner(telegram)
    assert "started your bot" in note and "@eve_99" in note and str(STRANGER) in note
    assert "&lt;b&gt;Eve&lt;/b&gt;" in note                     # their name can't break the HTML
    say(telegram, "/start", user=STRANGER)
    assert notes_to_owner(telegram) == []                        # pressing Start again: no new note


def test_owner_hears_when_someone_joins(telegram):
    say(telegram, f"/join {INVITE_CODE}", user=FRIEND)
    [note] = notes_to_owner(telegram)
    assert "joined with the invite code" in note and str(FRIEND) in note
    say(telegram, "/join wrong", user=STRANGER)
    assert notes_to_owner(telegram) == []                        # a wrong code doesn't bother the owner


def test_join_with_the_invite_code(telegram):
    assert "isn't right" in say(telegram, "/join wrong", user=FRIEND)["text"]
    assert say(telegram, "/tasks", user=FRIEND) is None                # still not a member
    assert "Welcome, Sam" in say(telegram, f"/join {INVITE_CODE}", user=FRIEND)["text"]
    assert "Nothing to do" in say(telegram, "/tasks", user=FRIEND)["text"]
    assert "already in" in say(telegram, f"/join {INVITE_CODE}", user=FRIEND)["text"]


def test_join_without_a_code_explains_how(telegram):
    assert "same message" in say(telegram, "/join", user=FRIEND)["text"]


def test_join_ignores_upper_and_lower_case(telegram):
    assert "Welcome" in say(telegram, f"/join  {INVITE_CODE.upper()} ", user=FRIEND)["text"]


def test_join_accepts_codes_typed_on_a_persian_keyboard(telegram, monkeypatch):
    monkeypatch.setattr(config, "INVITE_CODE", "rasht-sunny-4821")
    typed = "‏rasht—sunny–۴۸۲۱‌"     # direction mark, long dashes, Persian digits, half-space
    assert "Welcome" in say(telegram, f"/join {typed}", user=FRIEND)["text"]


def test_joining_is_closed_without_an_invite_code(telegram, monkeypatch):
    monkeypatch.setattr(config, "INVITE_CODE", "")
    assert "isn't right" in say(telegram, "/join anything", user=FRIEND)["text"]


def test_groups_are_ignored(telegram):
    assert say(telegram, "/tasks", chat_type="group") is None


def test_friends_have_separate_lists(telegram):
    say(telegram, f"/join {INVITE_CODE}", user=FRIEND)
    say(telegram, "/add Gym daily")
    say(telegram, "/add Piano daily", user=FRIEND)
    assert buttons(say(telegram, "/tasks")["keyboard"]) == ["⬜ Gym"]
    assert buttons(say(telegram, "/tasks", user=FRIEND)["keyboard"]) == ["⬜ Piano"]
    gym_button = f"toggle:1:{tasks.today()}:m"
    assert tap(telegram, gym_button, user=FRIEND)[0]["text"] == "This task was removed."   # not theirs


def test_owner_commands(telegram):
    say(telegram, f"/join {INVITE_CODE}", user=FRIEND)
    assert str(FRIEND) in say(telegram, "/users")["text"]
    assert "don't know" in say(telegram, "/users", user=FRIEND)["text"]        # owner only
    assert "remove yourself" in say(telegram, f"/kick {OWNER}")["text"]
    say(telegram, f"/kick {FRIEND}")
    reply_to_owner, note_to_friend = telegram.sent
    assert reply_to_owner["chat_id"] == OWNER and "Removed Sam" in reply_to_owner["text"]
    assert note_to_friend["chat_id"] == FRIEND and "removed you" in note_to_friend["text"]
    assert "No active user" in say(telegram, f"/kick {FRIEND}")["text"]        # already removed
    assert say(telegram, "/tasks", user=FRIEND) is None                        # kicked
    assert "Only for you" in say(telegram, "/help")["text"]
    say(telegram, f"/join {INVITE_CODE}", user=FRIEND)
    assert "Only for you" not in say(telegram, "/help", user=FRIEND)["text"]


def test_the_owner_gets_back_in_even_if_switched_off(telegram):
    with db.connect() as conn:
        conn.execute(db.users.update().where(db.users.c.id == OWNER).values(active=0))
    assert "What I can do" in say(telegram, "/help")["text"]


def test_kick_still_works_if_they_blocked_the_bot(telegram):
    say(telegram, f"/join {INVITE_CODE}", user=FRIEND)
    telegram.blocked_by.add(FRIEND)
    assert "Removed" in say(telegram, f"/kick {FRIEND}")["text"]
    with db.connect() as conn:
        assert users.get(conn, FRIEND) is None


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
    sent = tap(telegram, f"toggle:1:{tasks.today()}:m")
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


def test_snooze_is_per_user(telegram):
    say(telegram, f"/join {INVITE_CODE}", user=FRIEND)

    async def run():
        sched = scheduler.create_scheduler(telegram)
        sched.start()
        try:
            for user, minutes in ((OWNER, "60"), (OWNER, "30"), (FRIEND, "60")):
                await handlers.handle_update({"update_id": 3, "callback_query": {
                    "id": "q", "from": {"id": user}, "data": f"snooze:{minutes}",
                    "message": {"chat": {"id": user}, "message_id": 5}}}, telegram)
            return sorted(job.id for job in sched.get_jobs() if job.id.startswith("snooze"))
        finally:
            sched.shutdown(wait=False)

    # My second snooze replaced my first; my friend's snooze is separate.
    assert asyncio.run(run()) == [f"snooze:{OWNER}", f"snooze:{FRIEND}"]
    assert telegram.last["text"].startswith("⏰ OK, I'll remind you at")


def test_briefing_command_goes_only_to_the_sender(telegram):
    say(telegram, f"/join {INVITE_CODE}", user=FRIEND)
    say(telegram, "/add Gym daily")
    say(telegram, "/briefing")
    assert len(telegram.sent) == 2
    assert "Good morning" in telegram.sent[0]["text"]
    assert all(s["chat_id"] == OWNER for s in telegram.sent)


def test_stats_command(telegram):
    assert "No stats yet" in say(telegram, "/stats")["text"]
    say(telegram, "/add Gym daily")
    say(telegram, "/done gym")
    assert "██████████ 100% (1/1)" in say(telegram, "/stats")["text"]


def test_big_telegram_ids_are_stored(telegram):
    """Real IDs like 7297812912 don't fit a 32-bit INTEGER; on Postgres this needs BIGINT."""
    say(telegram, f"/join {INVITE_CODE}", user=FRIEND)
    say(telegram, "/add Gym daily", user=FRIEND)
    with db.connect() as conn:
        assert users.get(conn, FRIEND).chat_id == FRIEND
        assert tasks.for_day(conn, FRIEND, tasks.today())[0].name == "Gym"
