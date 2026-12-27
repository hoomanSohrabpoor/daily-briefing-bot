import asyncio

from fastapi.testclient import TestClient

from app import alerts, config, db, main, scheduler
from tests.conftest import OWNER, STRANGER
from tests.test_handlers import say
from tests.test_webhook import HELP, SECRET, SECRET_HEADER


def test_clean_hides_secrets():
    text = alerts.clean(f"bad url https://api.telegram.org/bot{config.BOT_TOKEN}/x and postgresql://u:pa55@host/db")
    assert config.BOT_TOKEN not in text and "pa55" not in text
    assert "postgresql://***@host/db" in text


def test_a_failed_message_alerts_the_owner_without_secrets(telegram, monkeypatch):
    async def broken(update, telegram):
        raise RuntimeError("could not connect to postgresql://user:hunter2@ep-db.neon.tech/neondb")

    monkeypatch.setattr(main, "handle_update", broken)
    main.app.state.telegram = telegram
    response = TestClient(main.app).post("/webhook", json=HELP, headers={SECRET_HEADER: SECRET})
    assert response.status_code == 200                                    # Telegram still gets OK
    [note] = [s["text"] for s in telegram.sent if s["chat_id"] == OWNER]
    assert "Problem in the bot" in note and "RuntimeError" in note and "handling a message" in note
    assert "hunter2" not in note


def test_the_same_problem_is_reported_only_once_per_10_minutes(telegram):
    for _ in range(3):
        asyncio.run(alerts.alert(telegram, "handling a message", RuntimeError("boom")))
    assert len(telegram.sent) == 1
    asyncio.run(alerts.alert(telegram, "sending the morning message", RuntimeError("boom")))
    assert len(telegram.sent) == 2                                        # a different problem is reported


def test_a_failed_scheduled_job_alerts_the_owner(telegram, monkeypatch):
    async def broken(telegram):
        raise ConnectionError("database is asleep")

    monkeypatch.setitem(scheduler.JOBS, "morning", broken)
    asyncio.run(scheduler.run_once("morning", telegram))                 # must not raise
    assert "sending the morning message" in telegram.last["text"]
    with db.connect() as conn:
        assert db.get_state(conn, "morning_sent") is None                # so a retry can still send it


def test_status_reports_a_healthy_database(telegram):
    reply = say(telegram, "/status")["text"]
    assert "Bot status" in reply and "Database: ✅ OK" in reply


def test_status_still_answers_when_the_database_is_down(telegram, monkeypatch):
    def broken():
        raise ConnectionError("could not reach postgresql://u:secret@host")

    monkeypatch.setattr(db, "connect", broken)
    reply = say(telegram, "/status")["text"]
    assert "Database: ❌" in reply and "ConnectionError" in reply and "secret" not in reply


def test_status_is_owner_only(telegram):
    assert say(telegram, "/status", user=STRANGER) is None
