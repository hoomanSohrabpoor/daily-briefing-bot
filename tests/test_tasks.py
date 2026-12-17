from datetime import date, timedelta

import pytest

from app import db, tasks, users
from tests.conftest import FRIEND, OWNER

WED = date(2026, 12, 16)


def ago(n: int) -> date:
    return tasks.today() - timedelta(days=n)


def make_task(conn, name, schedule, created_days_ago, done=(), skipped=(), user_id=OWNER) -> tasks.Task:
    """Insert a task 'created N days ago' with chosen done/skipped days, to test history."""
    task_id = conn.execute(
        db.tasks.insert()
        .values(user_id=user_id, name=name, schedule=schedule,
                created_at=f"{ago(created_days_ago)}T09:00:00+03:30")
        .returning(db.tasks.c.id)
    ).scalar_one()
    for n in done:
        conn.execute(db.completions.insert().values(task_id=task_id, day=ago(n).isoformat(), status="done", at="x"))
    for n in skipped:
        conn.execute(db.completions.insert().values(task_id=task_id, day=ago(n).isoformat(), status="skipped", at="x"))
    return tasks.Task(task_id, name, schedule, created=ago(created_days_ago))


@pytest.mark.parametrize("word, expected", [
    ("daily", "daily"),
    ("DAILY", "daily"),
    ("fri,mon", "mon,fri"),
    ("mon,mon", "mon"),
    ("bank", None),
    ("mon,funday", None),
])
def test_parse_schedule(word, expected):
    assert tasks.parse_schedule(word) == expected


def test_is_due():
    assert tasks.is_due("daily", WED)
    assert tasks.is_due("mon,wed", WED)
    assert not tasks.is_due("mon,fri", WED)
    assert tasks.is_due("once:2026-12-16", WED)
    assert not tasks.is_due("once:2026-12-17", WED)


def test_add_reads_the_schedule_word():
    with db.connect() as conn:
        assert tasks.add(conn, OWNER, "Gym daily", WED).schedule == "daily"
        assert tasks.add(conn, OWNER, "French mon,wed,fri", WED).schedule == "mon,wed,fri"
        call = tasks.add(conn, OWNER, "Call bank", WED)
    assert (call.name, call.schedule) == ("Call bank", "once:2026-12-16")


def test_add_refuses_duplicates_and_long_names():
    with db.connect() as conn:
        tasks.add(conn, OWNER, "Gym daily", WED)
        with pytest.raises(tasks.TaskError, match="already have"):
            tasks.add(conn, OWNER, "gym daily", WED)
        with pytest.raises(tasks.TaskError, match="too long"):
            tasks.add(conn, OWNER, "x" * 61, WED)
        with pytest.raises(tasks.TaskError):
            tasks.add(conn, OWNER, "   ", WED)


def test_for_day_only_shows_due_tasks():
    with db.connect() as conn:
        tasks.add(conn, OWNER, "Gym daily", WED)
        tasks.add(conn, OWNER, "Swim tue", WED)
        tasks.add(conn, OWNER, "Read wed", WED)
        assert [t.name for t in tasks.for_day(conn, OWNER, WED)] == ["Gym", "Read"]


def test_toggle_skip_and_resolve():
    with db.connect() as conn:
        gym = tasks.add(conn, OWNER, "Gym daily", WED)
        tasks.add(conn, OWNER, "Read daily", WED)
        assert tasks.toggle(conn, OWNER, gym.id, WED) is True
        assert tasks.toggle(conn, OWNER, gym.id, WED) is False
        assert tasks.resolve(conn, OWNER, "2", WED).name == "Read"
        assert tasks.resolve(conn, OWNER, "gym", WED).name == "Gym"
        assert tasks.skip_open(conn, OWNER, WED) == 2
        assert {t.status for t in tasks.for_day(conn, OWNER, WED)} == {"skipped"}
        assert tasks.skip_open(conn, OWNER, WED) == 0
        with pytest.raises(tasks.TaskError, match="no task number 9"):
            tasks.resolve(conn, OWNER, "9", WED)


def test_remove_hides_task_but_keeps_history():
    with db.connect() as conn:
        gym = tasks.add(conn, OWNER, "Gym daily", WED)
        tasks.set_done(conn, gym.id, WED, True)
        assert tasks.remove(conn, OWNER, "GYM", WED) == "Gym"
        assert tasks.for_day(conn, OWNER, WED) == []
        assert conn.execute(db.completions.select()).first() is not None
        with pytest.raises(tasks.TaskError, match="removed"):
            tasks.toggle(conn, OWNER, gym.id, WED)


def test_a_one_time_task_can_be_added_again_on_another_day():
    thu = WED + timedelta(days=1)
    with db.connect() as conn:
        tasks.add(conn, OWNER, "Call mom", WED)
        with pytest.raises(tasks.TaskError, match="already have"):
            tasks.add(conn, OWNER, "Call mom", WED)            # same day: still a duplicate
        again = tasks.add(conn, OWNER, "Call mom", thu)          # next day: fine
        assert tasks.remove(conn, OWNER, "call mom", thu) == "Call mom"
        assert tasks.for_day(conn, OWNER, thu) == []
        assert again.schedule == "once:2026-12-17"


def test_error_messages_never_repeat_very_long_text():
    with db.connect() as conn:
        with pytest.raises(tasks.TaskError) as error:
            tasks.remove(conn, OWNER, "x" * 5000, WED)
    assert len(str(error.value)) < 200


def test_users_only_see_and_change_their_own_tasks():
    with db.connect() as conn:
        users.join(conn, FRIEND, FRIEND, "Friend")
        mine = tasks.add(conn, OWNER, "Gym daily", WED)
        tasks.add(conn, FRIEND, "Gym daily", WED)                # same name is fine for another user
        tasks.add(conn, FRIEND, "Piano daily", WED)

        assert [t.name for t in tasks.for_day(conn, OWNER, WED)] == ["Gym"]
        assert [t.name for t in tasks.for_day(conn, FRIEND, WED)] == ["Gym", "Piano"]
        with pytest.raises(tasks.TaskError):
            tasks.toggle(conn, FRIEND, mine.id, WED)              # a friend can't tick my task by its ID
        with pytest.raises(tasks.TaskError):
            tasks.remove(conn, OWNER, "Piano", WED)               # or I theirs
        assert tasks.skip_open(conn, FRIEND, WED) == 2
        assert tasks.for_day(conn, OWNER, WED)[0].open           # skipping theirs didn't touch mine
        assert [s.name for s in tasks.stats(conn, OWNER, tasks.today())] == ["Gym"]


def test_streak_rules():
    today = tasks.today()
    with db.connect() as conn:
        five = make_task(conn, "A", "daily", 10, done=range(0, 5))
        open_today = make_task(conn, "B", "daily", 10, done=[1, 2])
        missed = make_task(conn, "C", "daily", 10, done=[0, 2, 3])
        skipped = make_task(conn, "D", "daily", 10, done=[0], skipped=[1])
        days = ",".join(tasks.WEEKDAYS[ago(n).weekday()] for n in (1, 3, 5))
        weekdays = make_task(conn, "E", days, 20, done=[1, 3, 5])
        new = make_task(conn, "F", "daily", 2, done=[0, 1, 2])

        assert tasks.streak(conn, five, today) == 5
        assert tasks.streak(conn, open_today, today) == 2      # today still open doesn't break it
        assert tasks.streak(conn, missed, today) == 1          # a missed day breaks it
        assert tasks.streak(conn, skipped, today) == 1         # a skipped day breaks it
        assert tasks.streak(conn, weekdays, today) == 3        # days it isn't due don't count
        assert tasks.streak(conn, new, today) == 3             # stops at the day it was created


def test_stats():
    with db.connect() as conn:
        make_task(conn, "Gym", "daily", 10, done=[0, 1, 2, 3, 4])
        make_task(conn, "New", "daily", 1, done=[0])
        rows = {row.name: row for row in tasks.stats(conn, OWNER, tasks.today())}
    assert (rows["Gym"].done, rows["Gym"].due, rows["Gym"].percent, rows["Gym"].streak) == (5, 7, 71, 5)
    assert (rows["New"].done, rows["New"].due) == (1, 2)   # only days since it was created
