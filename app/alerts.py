"""Tell the owner when something goes wrong, without leaking secrets or flooding them."""
import logging
import re
import time
from html import escape

from app import config
from app.telegram import Telegram

logger = logging.getLogger(__name__)

QUIET_SECONDS = 600  # the same problem is reported at most once every 10 minutes
_last_sent: dict[str, float] = {}


def clean(text: str, limit: int = 300) -> str:
    """Error text without secrets: the bot token and passwords inside URLs are hidden."""
    text = text.replace(config.BOT_TOKEN, "***")
    text = re.sub(r"://[^/\s@]+@", "://***@", text)  # postgresql://user:password@host -> ://***@host
    return text if len(text) <= limit else text[:limit] + "…"


async def alert(telegram: Telegram, where: str, error: BaseException) -> None:
    """Send the owner a short note about an error. Never raises."""
    key = f"{where}:{type(error).__name__}"
    now = time.monotonic()
    if key in _last_sent and now - _last_sent[key] < QUIET_SECONDS:
        return
    _last_sent[key] = now
    text = (
        "⚠️ <b>Problem in the bot</b>\n"
        f"While: {escape(where)}\n"
        f"Error: <code>{escape(type(error).__name__)}</code>\n"
        f"{escape(clean(str(error)))}\n\n"
        "Send /status to check the bot and the database."
    )
    try:
        await telegram.send_message(config.OWNER_ID, text)
    except Exception:
        logger.exception("Could not send an alert to the owner")
