from datetime import date, timedelta

import pytest

from app import db, tasks

WED = date(2026, 12, 16)


def ago(n: int) -> date:
    return tasks.today() - timedelta(days=n)


def make_task(conn, name, schedule, created_days_ago, done=(), skipped=()) -> tasks.Task:
    """Insert a task 'created N days ago' with chosen done/skipped days, to test history."""
    task_id = conn.execute(
        db.tasks.insert()
        .values(name=name, schedule=schedule, created_at=f"{ago(created_days_ago)}T09:00:00+03:30")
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
        assert tasks.add(conn, "Gym daily", WED).schedule == "daily"
        assert tasks.add(conn, "French mon,wed,fri", WED).schedule == "mon,wed,fri"
        call = tasks.add(conn, "Call bank", WED)
    assert (call.name, call.schedule) == ("Call bank", "once:2026-12-16")


def test_add_refuses_duplicates_and_long_names():
    with db.connect() as conn:
        tasks.add(conn, "Gym daily", WED)
        with pytest.raises(tasks.TaskError, match="already have"):
            tasks.add(conn, "gym daily", WED)
        with pytest.raises(tasks.TaskError, match="too long"):
            tasks.add(conn, "x" * 61, WED)
        with pytest.raises(tasks.TaskError):
            tasks.add(conn, "   ", WED)


def test_for_day_only_shows_due_tasks():
    with db.connect() as conn:
        tasks.add(conn, "Gym daily", WED)
        tasks.add(conn, "Swim tue", WED)
        tasks.add(conn, "Read wed", WED)
        assert [t.name for t in tasks.for_day(conn, WED)] == ["Gym", "Read"]


def test_toggle_skip_and_resolve():
    with db.connect() as conn:
        gym = tasks.add(conn, "Gym daily", WED)
        tasks.add(conn, "Read daily", WED)
        assert tasks.toggle(conn, gym.id, WED) is True
        assert tasks.toggle(conn, gym.id, WED) is False
        assert tasks.resolve(conn, "2", WED).name == "Read"
        assert tasks.resolve(conn, "gym", WED).name == "Gym"
        assert tasks.skip_open(conn, WED) == 2
        assert {t.status for t in tasks.for_day(conn, WED)} == {"skipped"}
        assert tasks.skip_open(conn, WED) == 0
        with pytest.raises(tasks.TaskError, match="no task number 9"):
            tasks.resolve(conn, "9", WED)


def test_remove_hides_task_but_keeps_history():
    with db.connect() as conn:
        gym = tasks.add(conn, "Gym daily", WED)
        tasks.set_done(conn, gym.id, WED, True)
        assert tasks.remove(conn, "GYM") == "Gym"
        assert tasks.for_day(conn, WED) == []
        assert conn.execute(db.completions.select()).first() is not None
        with pytest.raises(tasks.TaskError, match="removed"):
            tasks.toggle(conn, gym.id, WED)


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
        rows = {row.name: row for row in tasks.stats(conn, tasks.today())}
    assert (rows["Gym"].done, rows["Gym"].due, rows["Gym"].percent, rows["Gym"].streak) == (5, 7, 71, 5)
    assert (rows["New"].done, rows["New"].due) == (1, 2)   # only days since it was created
