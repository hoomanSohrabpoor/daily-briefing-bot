"""AI chat: ask a free AI service (Gemini or Groq), remember the conversation, format answers for Telegram."""
import logging
import re
from datetime import datetime
from html import escape

import httpx
from sqlalchemy import Connection, delete, insert, select

from app import config, db

logger = logging.getLogger(__name__)

SYSTEM_PROMPT = """You are a knowledgeable, friendly assistant inside a personal Telegram bot. Today is {today}.

- Reply in the language the user writes in. When you write Persian, write natural, fluent Persian.
- Start with the direct answer, then explain. Match the length to the question: short for simple questions,
  thorough and well structured for complex ones (short paragraphs, bullet lists, examples, code blocks).
- For recent events, prices, versions or anything that may have changed, search the web if you can; otherwise
  say that your information may be out of date.
- If you are not sure, say so. Never invent facts, numbers, quotes or links.
- Formatting: Telegram shows **bold**, `inline code` and ``` code blocks. Don't use tables."""


def system_prompt() -> str:
    today = datetime.now(config.TIMEZONE)
    return SYSTEM_PROMPT.format(today=f"{today:%A, %B} {today.day}, {today.year} (Asia/Tehran time)")
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
MAX_CHUNK = 3000  # Telegram allows 4096 characters; HTML escaping can make text a little longer

m = db.ai_messages


class AIUnavailable(Exception):
    """No AI service could answer (no key, limit reached, service down...)."""


def enabled() -> bool:
    return bool(config.GEMINI_API_KEY or config.GROQ_API_KEY)


# ---------- chat mode and memory (stored in the database, so a restart doesn't forget them) ----------

def is_on(conn: Connection, user_id: int) -> bool:
    return db.get_state(conn, f"ai_mode:{user_id}") == "on"


def turn_on(conn: Connection, user_id: int) -> None:
    """Start a fresh conversation: the AI doesn't see older chats."""
    db.set_state(conn, f"ai_mode:{user_id}", "on")
    conn.execute(delete(m).where(m.c.user_id == user_id))


def turn_off(conn: Connection, user_id: int) -> None:
    db.set_state(conn, f"ai_mode:{user_id}", "off")


def history(conn: Connection, user_id: int) -> list[dict]:
    """The last few messages, oldest first, as [{'role': 'user' | 'assistant', 'content': ...}]."""
    rows = conn.execute(
        select(m.c.role, m.c.content).where(m.c.user_id == user_id).order_by(m.c.id.desc()).limit(config.AI_MEMORY)
    ).all()
    return [{"role": row.role, "content": row.content} for row in reversed(rows)]


def remember(conn: Connection, user_id: int, question: str, answer: str) -> None:
    now = datetime.now(config.TIMEZONE).isoformat(timespec="seconds")
    conn.execute(insert(m), [
        {"user_id": user_id, "role": "user", "content": question, "created_at": now},
        {"user_id": user_id, "role": "assistant", "content": answer, "created_at": now},
    ])


# ---------- the AI services ----------

async def _gemini(client: httpx.AsyncClient, messages: list[dict]) -> str:
    response = await client.post(
        GEMINI_URL.format(model=config.GEMINI_MODEL),
        headers={"x-goog-api-key": config.GEMINI_API_KEY},  # in a header, never in the URL (URLs end up in logs)
        json={
            "systemInstruction": {"parts": [{"text": system_prompt()}]},
            # Gemini calls the AI's side "model" instead of "assistant".
            "contents": [
                {"role": "model" if msg["role"] == "assistant" else "user", "parts": [{"text": msg["content"]}]}
                for msg in messages
            ],
        },
    )
    response.raise_for_status()
    parts = response.json()["candidates"][0]["content"]["parts"]
    return "".join(part.get("text", "") for part in parts if not part.get("thought"))


async def _groq(client: httpx.AsyncClient, messages: list[dict]) -> str:
    body = {"model": config.GROQ_MODEL, "messages": [{"role": "system", "content": system_prompt()}, *messages]}
    extras = {}
    if "gpt-oss" in config.GROQ_MODEL:  # only these models support thinking effort and built-in web search
        if config.AI_REASONING:
            extras["reasoning_effort"] = config.AI_REASONING
        if config.AI_WEB_SEARCH:
            extras["tools"] = [{"type": "browser_search"}]  # the model decides by itself when to search
    if extras:
        try:
            return await _groq_call(client, {**body, **extras})
        except (httpx.HTTPStatusError, ValueError) as error:
            # Web search or reasoning may not be available on every plan: ask again without them.
            logger.warning("Groq extras failed (%r); asking again without them", error)
    return await _groq_call(client, body)


async def _groq_call(client: httpx.AsyncClient, body: dict) -> str:
    response = await client.post(GROQ_URL, headers={"Authorization": f"Bearer {config.GROQ_API_KEY}"}, json=body)
    response.raise_for_status()
    answer = response.json()["choices"][0]["message"].get("content") or ""
    if not answer.strip():
        raise ValueError("empty answer")  # happens sometimes after a web search
    return answer


async def ask(messages: list[dict]) -> str:
    """Ask each configured service in turn (Gemini first) and return the first real answer."""
    providers = [(name, call) for name, call, key in (
        ("Gemini", _gemini, config.GEMINI_API_KEY),
        ("Groq", _groq, config.GROQ_API_KEY),
    ) if key]
    if not providers:
        raise AIUnavailable("no AI key is set")
    problems = []
    async with httpx.AsyncClient(timeout=60, proxy=config.PROXY_URL, trust_env=False) as client:
        for name, call in providers:
            try:
                answer = (await call(client, messages)).strip()
                if answer:
                    return answer
                problems.append(f"{name}: empty answer")
            except httpx.HTTPStatusError as error:  # 429 = daily limit reached, 401 = wrong key, 5xx = service down
                problems.append(f"{name}: HTTP {error.response.status_code}")
            except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as error:
                problems.append(f"{name}: {type(error).__name__}")
            logger.warning("AI service failed: %s", problems[-1])
    raise AIUnavailable("; ".join(problems))


# ---------- making answers safe for Telegram ----------

def to_telegram_html(text: str) -> str:
    """AI answers use Markdown. Escape everything, then turn the common Markdown into Telegram HTML."""
    pieces = re.split(r"```(?:[\w+-]*\n)?(.*?)```", text, flags=re.S)
    out = []
    for index, piece in enumerate(pieces):
        if index % 2:  # inside ``` ... ```
            out.append(f"<pre>{escape(piece.strip())}</pre>")
            continue
        piece = escape(piece)
        piece = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", piece)
        piece = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", piece)
        piece = re.sub(r"^#{1,6}\s*(.+)$", r"<b>\1</b>", piece, flags=re.M)
        out.append(piece)
    return "".join(out)


def split_long(text: str, limit: int = MAX_CHUNK) -> list[str]:
    """Split a long answer into Telegram-sized pieces, at line breaks where possible."""
    chunks, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:  # one very long line
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if current and len(current) + 1 + len(line) > limit:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    return chunks
