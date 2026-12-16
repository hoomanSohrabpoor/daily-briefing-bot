import pytest
from fastapi.testclient import TestClient

from app.main import app
from tests.conftest import OWNER

SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
HELP = {"update_id": 1, "message": {"from": {"id": OWNER}, "chat": {"id": OWNER}, "text": "/help"}}


@pytest.fixture
def client(telegram):
    # Not used as a context manager, so the lifespan (scheduler, real Telegram) does not start.
    app.state.telegram = telegram
    return TestClient(app)


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("headers", [{}, {SECRET_HEADER: "wrong"}])
def test_webhook_refuses_a_missing_or_wrong_secret(client, telegram, headers):
    assert client.post("/webhook", json=HELP, headers=headers).status_code == 403
    assert telegram.sent == []


def test_webhook_handles_a_real_update(client, telegram):
    response = client.post("/webhook", json=HELP, headers={SECRET_HEADER: "test-secret"})
    assert response.status_code == 200
    assert "What I can do" in telegram.last["text"]


def test_webhook_answers_200_even_if_handling_fails(client, telegram, monkeypatch):
    async def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(telegram, "send_message", broken)
    response = client.post("/webhook", json=HELP, headers={SECRET_HEADER: "test-secret"})
    assert response.status_code == 200
