import logging

import httpx

from app import config

API = f"https://api.telegram.org/bot{config.BOT_TOKEN}"

# httpx logs every request URL at INFO level, and our URLs contain the token.
logging.getLogger("httpx").setLevel(logging.WARNING)


class TelegramError(Exception):
    def __init__(self, method: str, code: int | None, description: str):
        super().__init__(f"{method} failed ({code}): {description}")
        self.code = code


class Telegram:
    """A small client for the Telegram Bot API."""

    def __init__(self):
        # trust_env=False: ignore the Windows system proxy setting and use only PROXY_URL.
        self._client = httpx.AsyncClient(timeout=40, proxy=config.PROXY_URL, trust_env=False)

    async def call(self, method: str, **params):
        response = await self._client.post(f"{API}/{method}", json=params)
        data = response.json()
        if not data.get("ok"):
            raise TelegramError(method, data.get("error_code"), data.get("description", "unknown error"))
        return data["result"]

    # Messages use HTML formatting, so any user text inside them must be escaped first.
    async def send_message(self, chat_id: int, text: str, keyboard: dict | None = None):
        return await self.call(
            "sendMessage", chat_id=chat_id, text=text, parse_mode="HTML", **_markup(keyboard)
        )

    async def edit_message(self, chat_id: int, message_id: int, text: str, keyboard: dict | None = None):
        return await self.call(
            "editMessageText",
            chat_id=chat_id,
            message_id=message_id,
            text=text,
            parse_mode="HTML",
            **_markup(keyboard),
        )

    async def send_typing(self, chat_id: int):
        """Show "typing..." in the chat for a few seconds, while a slow answer is being prepared."""
        return await self.call("sendChatAction", chat_id=chat_id, action="typing")

    async def answer_callback(self, callback_query_id: str, text: str | None = None):
        """Stop the loading spinner on a tapped button, optionally with a short popup text."""
        extra = {"text": text} if text else {}
        return await self.call("answerCallbackQuery", callback_query_id=callback_query_id, **extra)

    async def set_webhook(self, base_url: str) -> str:
        """Tell Telegram to send updates to <base_url>/webhook, with our secret. Returns the full URL."""
        url = base_url.rstrip("/") + "/webhook"
        await self.call(
            "setWebhook",
            url=url,
            secret_token=config.WEBHOOK_SECRET,
            allowed_updates=["message", "callback_query"],
        )
        return url

    async def close(self):
        await self._client.aclose()


def _markup(keyboard: dict | None) -> dict:
    return {"reply_markup": keyboard} if keyboard else {}
