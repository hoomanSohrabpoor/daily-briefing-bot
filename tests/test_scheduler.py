import asyncio

from app import config, db, scheduler, tasks


def test_jobs_run_on_tehran_time(telegram):
    async def run():
        sched = scheduler.create_scheduler(telegram)
        sched.start()
        try:
            return {job.id: job.next_run_time for job in sched.get_jobs()}
        finally:
            sched.shutdown(wait=False)

    jobs = asyncio.run(run())
    assert jobs["morning"].strftime("%H:%M %z") == "08:00 +0330"
    assert jobs["evening"].strftime("%H:%M %z") == "21:00 +0330"
    assert jobs["weekly"].strftime("%a %H:%M") == "Sun 20:00"


def test_run_once_sends_only_once_per_day(telegram):
    asyncio.run(scheduler.run_once("morning", telegram))
    asyncio.run(scheduler.run_once("morning", telegram))
    assert len(telegram.sent) == 2      # one briefing = header + task list, sent a single time
    with db.connect() as conn:
        assert db.get_state(conn, "morning_sent") == tasks.today().isoformat()


def test_catch_up_sends_a_missed_morning_briefing(telegram, monkeypatch):
    monkeypatch.setattr(config, "MORNING_TIME", "00:00")
    monkeypatch.setattr(config, "EVENING_TIME", "23:59")
    monkeypatch.setattr(config, "WEEKLY_REPORT_DAY", "none")
    asyncio.run(scheduler.catch_up(telegram))
    assert "Good morning" in telegram.sent[0]["text"]
    count = len(telegram.sent)
    asyncio.run(scheduler.catch_up(telegram))      # a second restart the same day sends nothing new
    assert len(telegram.sent) == count


def test_catch_up_does_nothing_before_the_morning_time(telegram, monkeypatch):
    monkeypatch.setattr(config, "MORNING_TIME", "23:59")
    monkeypatch.setattr(config, "EVENING_TIME", "23:59")
    monkeypatch.setattr(config, "WEEKLY_REPORT_DAY", "none")
    asyncio.run(scheduler.catch_up(telegram))
    assert telegram.sent == []
