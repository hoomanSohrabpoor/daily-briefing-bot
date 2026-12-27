"""Shared test setup: fake settings, a fresh database per test, a fake Telegram, no network."""
import os

# Set before the app is imported. load_dotenv() never overrides these, so tests never use the real .env values.
os.environ.update({
    "BOT_TOKEN": "123:test-token",
    "OWNER_ID": "1000",
    "WEBHOOK_SECRET": "test-secret",
    "INVITE_CODE": "open-sesame",
    "GEMINI_API_KEY": "",
    "GROQ_API_KEY": "",
    "PROXY_URL": "",
    "PUBLIC_URL": "",
    "RENDER_EXTERNAL_URL": "",
    "DATABASE_URL": "sqlite://",
})

import pytest  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import alerts, db, weather  # noqa: E402
from app.telegram import TelegramError  # noqa: E402

OWNER = 1000
FRIEND = 7297812912   # bigger than a 32-bit INTEGER, like real Telegram IDs: checks the BIGINT columns
STRANGER = 2000
INVITE_CODE = "open-sesame"


class FakeTelegram:
    """Records what the bot would send instead of calling Telegram."""

    def __init__(self):
        self.sent = []
        self.blocked_by = set()   # chat IDs of users who blocked the bot

    async def send_message(self, chat_id, text, keyboard=None):
        if chat_id in self.blocked_by:
            raise TelegramError("sendMessage", 403, "Forbidden: bot was blocked by the user")
        self.sent.append({"kind": "send", "chat_id": chat_id, "text": text, "keyboard": keyboard})

    async def edit_message(self, chat_id, message_id, text, keyboard=None):
        self.sent.append({"kind": "edit", "chat_id": chat_id, "text": text, "keyboard": keyboard})

    async def answer_callback(self, callback_query_id, text=None):
        self.sent.append({"kind": "answer", "text": text})

    async def send_typing(self, chat_id):
        self.sent.append({"kind": "typing", "chat_id": chat_id, "text": "", "keyboard": None})

    @property
    def last(self):
        return self.sent[-1] if self.sent else None


def buttons(keyboard: dict) -> list[str]:
    return [button["text"] for row in keyboard["inline_keyboard"] for button in row]


@pytest.fixture(autouse=True)
def database(tmp_path):
    """A new, empty database for every test, built with the real migrations.

    SQLite by default. Set TEST_DATABASE_URL to run the same tests on Postgres (the CI does this).
    """
    postgres_url = os.environ.get("TEST_DATABASE_URL")
    engine = db.configure(postgres_url or f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    db.migrate()
    yield
    if postgres_url:
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public"))
    engine.dispose()
    db.engine().dispose()


@pytest.fixture(autouse=True)
def fresh_alerts():
    """Alerts remember what they sent (to avoid repeats); every test starts with a clean memory."""
    alerts._last_sent.clear()


@pytest.fixture(autouse=True)
def no_weather_network(monkeypatch):
    async def no_weather():
        return None

    monkeypatch.setattr(weather, "fetch_today", no_weather)


@pytest.fixture
def telegram():
    return FakeTelegram()
