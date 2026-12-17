"""Task logic: schedules, marking done, streaks, stats. No Telegram code here."""
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from sqlalchemy import Connection, Row, and_, delete, func, insert, not_, or_, select, update

from app import config, db

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]  # index matches date.weekday()
MAX_NAME_LENGTH = 60

t = db.tasks
c = db.completions


class TaskError(ValueError):
    """A problem caused by the user's input. The message is shown to the user."""


@dataclass
class Task:
    id: int
    name: str
    schedule: str
    status: str | None = None  # None (open), 'done' or 'skipped'
    created: date | None = None

    @property
    def done(self) -> bool:
        return self.status == "done"

    @property
    def open(self) -> bool:
        return self.status is None


def today() -> date:
    return datetime.now(config.TIMEZONE).date()


def _now() -> str:
    return datetime.now(config.TIMEZONE).isoformat(timespec="seconds")


def parse_schedule(word: str) -> str | None:
    """Return the schedule if `word` is one ('daily' or 'mon,wed,fri'), else None."""
    word = word.lower()
    if word == "daily":
        return "daily"
    days = word.split(",")
    if all(d in WEEKDAYS for d in days):
        return ",".join(sorted(set(days), key=WEEKDAYS.index))
    return None


def is_due(schedule: str, day: date) -> bool:
    if schedule == "daily":
        return True
    if schedule.startswith("once:"):
        return schedule == f"once:{day.isoformat()}"
    return WEEKDAYS[day.weekday()] in schedule.split(",")


def describe_schedule(schedule: str) -> str:
    if schedule == "daily":
        return "every day"
    if schedule.startswith("once:"):
        return f"once, on {schedule.removeprefix('once:')}"
    return "every " + ", ".join(d.capitalize() for d in schedule.split(","))


def _created(row: Row) -> date:
    return date.fromisoformat(row.created_at[:10])


def _find_active(conn: Connection, user_id: int, name: str, day: date) -> Row | None:
    """The user's current task with this name. A one-time task from a past day doesn't count anymore."""
    still_current = or_(not_(t.c.schedule.like("once:%")), t.c.schedule >= f"once:{day.isoformat()}")
    query = (
        select(t)
        .where(t.c.user_id == user_id, t.c.active == 1, func.lower(t.c.name) == name.lower(), still_current)
        .order_by(t.c.id.desc())
    )
    return conn.execute(query).first()


def _short(text: str, limit: int = 60) -> str:
    """User text inside an error message, cut so the reply can never pass Telegram's 4096-character limit."""
    return text if len(text) <= limit else text[:limit] + "…"


# Every function below takes the user's ID and only ever reads or changes that user's tasks.

def add(conn: Connection, user_id: int, text: str, day: date) -> Task:
    """'Gym daily' -> daily, 'Gym mon,wed,fri' -> weekdays, 'Call bank' -> once, today."""
    words = text.split()
    if not words:
        raise TaskError("What task? For example: /add Gym daily")
    schedule = parse_schedule(words[-1]) if len(words) > 1 else None
    if schedule:
        words = words[:-1]
    else:
        schedule = f"once:{day.isoformat()}"
    name = " ".join(words)
    if len(name) > MAX_NAME_LENGTH:
        raise TaskError(f"That name is too long (max {MAX_NAME_LENGTH} characters).")
    if _find_active(conn, user_id, name, day):
        raise TaskError(f"You already have a task called {name}.")
    task_id = conn.execute(
        insert(t).values(user_id=user_id, name=name, schedule=schedule, created_at=_now()).returning(t.c.id)
    ).scalar_one()
    return Task(task_id, name, schedule)


def for_day(conn: Connection, user_id: int, day: date) -> list[Task]:
    """The user's active tasks that are due on `day`, with their status for that day."""
    query = (
        select(t.c.id, t.c.name, t.c.schedule, t.c.created_at, c.c.status)
        .select_from(t.outerjoin(c, and_(c.c.task_id == t.c.id, c.c.day == day.isoformat())))
        .where(t.c.user_id == user_id, t.c.active == 1)
        .order_by(t.c.id)
    )
    return [
        Task(row.id, row.name, row.schedule, row.status, _created(row))
        for row in conn.execute(query)
        if is_due(row.schedule, day)
    ]


def resolve(conn: Connection, user_id: int, text: str, day: date) -> Task:
    """Find one of the day's tasks by its number in the list (1, 2, ...) or by name."""
    todays = for_day(conn, user_id, day)
    text = text.strip()
    if text.isdigit():
        number = int(text)
        if 1 <= number <= len(todays):
            return todays[number - 1]
        raise TaskError(f"There is no task number {number} today. Send /tasks to see the list.")
    for task in todays:
        if task.name.lower() == text.lower():
            return task
    raise TaskError(f"No task called {_short(text)} today. Send /tasks to see the list.")


def set_done(conn: Connection, task_id: int, day: date, done: bool) -> None:
    if done:
        # "Insert, or update if this task already has a row for this day" (an upsert).
        statement = db.insert_for(conn, c).values(task_id=task_id, day=day.isoformat(), status="done", at=_now())
        conn.execute(statement.on_conflict_do_update(
            index_elements=[c.c.task_id, c.c.day],
            set_={"status": "done", "at": statement.excluded.at},
        ))
    else:
        conn.execute(delete(c).where(c.c.task_id == task_id, c.c.day == day.isoformat()))


def toggle(conn: Connection, user_id: int, task_id: int, day: date) -> bool:
    """Flip a task between done and not done for `day`. Returns the new state."""
    # The task ID comes from a button, so check it really is this user's task.
    owned = select(t.c.id).where(t.c.id == task_id, t.c.user_id == user_id, t.c.active == 1)
    if not conn.execute(owned).first():
        raise TaskError("This task was removed.")
    status = conn.execute(
        select(c.c.status).where(c.c.task_id == task_id, c.c.day == day.isoformat())
    ).scalar_one_or_none()
    done = status != "done"
    set_done(conn, task_id, day, done)
    return done


def skip_open(conn: Connection, user_id: int, day: date) -> int:
    """Mark every task still open on `day` as skipped. Returns how many."""
    open_tasks = [task for task in for_day(conn, user_id, day) if task.open]
    if open_tasks:
        rows = [{"task_id": task.id, "day": day.isoformat(), "status": "skipped", "at": _now()} for task in open_tasks]
        conn.execute(db.insert_for(conn, c).values(rows).on_conflict_do_nothing())
    return len(open_tasks)


def remove(conn: Connection, user_id: int, name: str, day: date) -> str:
    """Hide a task. Its history stays in the database."""
    row = _find_active(conn, user_id, name.strip(), day)
    if not row:
        raise TaskError(f"No task called {_short(name.strip())}. Send /tasks to see the list.")
    conn.execute(update(t).where(t.c.id == row.id).values(active=0))
    return row.name


def streak(conn: Connection, task: Task, day: date) -> int:
    """How many due days in a row the task was done, counting back from `day`.

    Days the task isn't due (like Tuesday for a mon,wed,fri task) don't break the streak.
    Today doesn't break it either while it's still open: there's time left.
    """
    done_days = {
        date.fromisoformat(value)
        for value in conn.execute(
            select(c.c.day).where(c.c.task_id == task.id, c.c.status == "done", c.c.day <= day.isoformat())
        ).scalars()
    }
    count = 0
    current = day
    while current >= task.created:
        if is_due(task.schedule, current):
            if current in done_days:
                count += 1
            elif current != day:
                break
        current -= timedelta(days=1)
    return count


@dataclass
class TaskStats:
    name: str
    done: int
    due: int
    streak: int

    @property
    def percent(self) -> int:
        return round(100 * self.done / self.due)


def stats(conn: Connection, user_id: int, day: date, days: int = 7) -> list[TaskStats]:
    """For each active task: times done and times due over the last `days` days, plus its streak."""
    first_day = day - timedelta(days=days - 1)
    result = []
    for row in conn.execute(select(t).where(t.c.user_id == user_id, t.c.active == 1).order_by(t.c.id)):
        task = Task(row.id, row.name, row.schedule, created=_created(row))
        due_days = [
            d for d in (first_day + timedelta(n) for n in range(days))
            if d >= task.created and is_due(task.schedule, d)
        ]
        if not due_days:
            continue
        done = conn.execute(
            select(func.count()).select_from(c).where(
                c.c.task_id == task.id,
                c.c.status == "done",
                c.c.day.between(first_day.isoformat(), day.isoformat()),
            )
        ).scalar_one()
        result.append(TaskStats(task.name, done, len(due_days), streak(conn, task, day)))
    return result
