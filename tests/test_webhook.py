import re

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app
from tests.conftest import OWNER

SECRET_HEADER = "X-Telegram-Bot-Api-Secret-Token"
SECRET = config.telegram_safe_secret("test-secret")   # what Telegram sends back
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


def test_secret_is_always_accepted_by_telegram():
    """Render generates base64 secrets with + / =, which Telegram refuses."""
    safe = config.telegram_safe_secret("ab+c/d==")
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,256}", safe)
    assert safe == config.telegram_safe_secret("ab+c/d==")     # same input, same secret
    assert config.telegram_safe_secret("") == ""               # no secret stays "no secret"


def test_webhook_refuses_the_raw_secret(client, telegram):
    assert client.post("/webhook", json=HELP, headers={SECRET_HEADER: "test-secret"}).status_code == 403


def test_webhook_handles_a_real_update(client, telegram):
    response = client.post("/webhook", json=HELP, headers={SECRET_HEADER: SECRET})
    assert response.status_code == 200
    assert "What I can do" in telegram.last["text"]


def test_webhook_answers_200_even_if_handling_fails(client, telegram, monkeypatch):
    async def broken(*args):
        raise RuntimeError("boom")

    monkeypatch.setattr(telegram, "send_message", broken)
    response = client.post("/webhook", json=HELP, headers={SECRET_HEADER: SECRET})
    assert response.status_code == 200
