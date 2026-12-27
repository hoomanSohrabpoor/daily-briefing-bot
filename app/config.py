import hashlib
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

def telegram_safe_secret(raw: str) -> str:
    """Telegram allows only letters, digits, _ and - in a webhook secret.

    Hosts like Render generate base64 secrets (with + / =), so we use a SHA-256 hash
    of the configured value instead: 64 hex characters, always accepted.
    """
    return hashlib.sha256(raw.encode()).hexdigest() if raw else ""


BOT_TOKEN = os.environ["BOT_TOKEN"]
OWNER_ID = int(os.environ["OWNER_ID"])
# Friends join with "/join CODE". Empty = nobody else can join; only the owner uses the bot.
INVITE_CODE = os.environ.get("INVITE_CODE", "").strip()
# Telegram sends this back in a header on every webhook call, so we know the call is real.
WEBHOOK_SECRET = telegram_safe_secret(os.environ.get("WEBHOOK_SECRET", ""))
# Telegram is blocked in Iran, so locally we go through the VPN's proxy.
# Leave PROXY_URL empty to connect directly (for example on a server).
PROXY_URL = os.environ.get("PROXY_URL") or None
# The server's public address. When set, the webhook is registered on startup.
# Render sets RENDER_EXTERNAL_URL by itself.
PUBLIC_URL = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "").rstrip("/")

# "Today" and all schedules use this time zone, not the computer's.
TIMEZONE = ZoneInfo(os.environ.get("TIMEZONE", "Asia/Tehran"))
CITY_NAME = os.environ.get("CITY_NAME", "Rasht")
CITY_LATITUDE = float(os.environ.get("CITY_LATITUDE", "37.28"))
CITY_LONGITUDE = float(os.environ.get("CITY_LONGITUDE", "49.58"))
MORNING_TIME = os.environ.get("MORNING_TIME", "08:00")
EVENING_TIME = os.environ.get("EVENING_TIME", "21:00")
WEEKLY_REPORT_DAY = os.environ.get("WEEKLY_REPORT_DAY", "sun")  # mon, tue, ... sun
WEEKLY_REPORT_TIME = os.environ.get("WEEKLY_REPORT_TIME", "20:00")
# AI chat (owner only). Set at least one key; Gemini is tried first when both are set.
# Model names change often, so they are settings too: no code change when a provider renames a model.
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
GROQ_API_KEY = os.environ.get("GROQ_API_KEY", "").strip()
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-flash-latest")
GROQ_MODEL = os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b")
AI_MEMORY = int(os.environ.get("AI_MEMORY", "20"))  # how many earlier messages the AI sees
AI_REASONING = os.environ.get("AI_REASONING", "medium")  # low / medium / high (gpt-oss models on Groq)
AI_WEB_SEARCH = os.environ.get("AI_WEB_SEARCH", "on").lower() in ("on", "1", "true", "yes")
# The deployed git commit (Render sets RENDER_GIT_COMMIT). Shown in the start-up note and /status.
VERSION = os.environ.get("RENDER_GIT_COMMIT", "")[:7]


def _database_url() -> str:
    """A local SQLite file by default; Postgres (for example Neon) when DATABASE_URL is set."""
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        path = Path(__file__).resolve().parent.parent / "data" / "bot.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{path.as_posix()}"
    # Hosts give "postgres://" or "postgresql://"; SQLAlchemy needs to know the driver (psycopg 3).
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url.removeprefix(prefix)
    return url


DATABASE_URL = _database_url()
