import asyncio
import json

import httpx
import pytest

from app import ai, config, db, handlers
from tests.conftest import INVITE_CODE, OWNER, FRIEND
from tests.test_handlers import say


class FakeAI:
    """A pretend Gemini and Groq. Records every request; answers can be set per service."""

    def __init__(self):
        self.requests = []
        self.gemini = {"status": 200, "text": "Hello from Gemini"}
        self.groq = {"status": 200, "text": "Hello from Groq"}

    def handler(self, request):
        body = json.loads(request.content)
        self.requests.append((request.url.host, body, request.headers))
        if "googleapis" in request.url.host:
            if self.gemini["status"] != 200:
                return httpx.Response(self.gemini["status"])
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": self.gemini["text"]}]}}]})
        if self.groq.get("reject_extras") and ("tools" in body or "reasoning_effort" in body):
            return httpx.Response(400, json={"error": {"message": "tools not available"}})
        if self.groq["status"] != 200:
            return httpx.Response(self.groq["status"])
        return httpx.Response(200, json={"choices": [{"message": {"content": self.groq["text"]}}]})


@pytest.fixture
def fake_ai(monkeypatch):
    fake = FakeAI()
    real_client = httpx.AsyncClient

    def client(**kwargs):
        kwargs.pop("proxy", None)
        return real_client(transport=httpx.MockTransport(fake.handler), **kwargs)

    monkeypatch.setattr(ai.httpx, "AsyncClient", client)
    monkeypatch.setattr(config, "GROQ_API_KEY", "gsk_test")
    return fake


def chat(telegram, text, user=OWNER):
    """Send a message and wait for any AI answer being prepared in the background."""
    telegram.sent.clear()
    update = {"update_id": 1, "message": {
        "from": {"id": user, "first_name": "Sam"}, "chat": {"id": user, "type": "private"}, "text": text,
    }}

    async def run():
        await handlers.handle_update(update, telegram)
        await handlers.finish_background()

    asyncio.run(run())
    return [s for s in telegram.sent if s["kind"] == "send" and s["chat_id"] == user]


# ---------- the AI client ----------

def test_groq_answers_with_the_system_prompt_and_history(fake_ai):
    answer = asyncio.run(ai.ask([{"role": "user", "content": "hi"}]))
    assert answer == "Hello from Groq"
    host, body, headers = fake_ai.requests[0]
    assert host == "api.groq.com" and headers["authorization"] == "Bearer gsk_test"
    assert body["messages"][0]["role"] == "system" and body["messages"][-1] == {"role": "user", "content": "hi"}


def test_groq_thinks_more_and_can_search_the_web(fake_ai):
    asyncio.run(ai.ask([{"role": "user", "content": "latest Python version?"}]))
    body = fake_ai.requests[0][1]
    assert body["reasoning_effort"] == "medium"
    assert body["tools"] == [{"type": "browser_search"}]
    assert "Today is" in body["messages"][0]["content"]                 # the AI knows today's date


def test_without_web_search_on_the_plan_it_asks_again_plainly(fake_ai):
    fake_ai.groq["reject_extras"] = True
    assert asyncio.run(ai.ask([{"role": "user", "content": "hi"}])) == "Hello from Groq"
    first, second = (request[1] for request in fake_ai.requests)
    assert "tools" in first and "tools" not in second and "reasoning_effort" not in second


def test_other_models_get_no_extras(fake_ai, monkeypatch):
    monkeypatch.setattr(config, "GROQ_MODEL", "llama-3.3-70b-versatile")
    asyncio.run(ai.ask([{"role": "user", "content": "hi"}]))
    body = fake_ai.requests[0][1]
    assert "tools" not in body and "reasoning_effort" not in body


def test_gemini_first_then_groq_when_gemini_fails(fake_ai, monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "AIza_test")
    assert asyncio.run(ai.ask([{"role": "user", "content": "hi"}])) == "Hello from Gemini"
    fake_ai.gemini["status"] = 429                                     # daily limit reached
    assert asyncio.run(ai.ask([{"role": "user", "content": "hi"}])) == "Hello from Groq"
    gemini_request = next(r for r in fake_ai.requests if "googleapis" in r[0])
    assert gemini_request[2]["x-goog-api-key"] == "AIza_test"          # key in a header, not the URL


def test_no_service_can_answer(fake_ai, monkeypatch):
    fake_ai.groq["status"] = 503
    with pytest.raises(ai.AIUnavailable, match="Groq: HTTP 503"):
        asyncio.run(ai.ask([{"role": "user", "content": "hi"}]))
    monkeypatch.setattr(config, "GROQ_API_KEY", "")
    with pytest.raises(ai.AIUnavailable, match="no AI key"):
        asyncio.run(ai.ask([{"role": "user", "content": "hi"}]))


def test_answers_are_made_safe_for_telegram():
    html = ai.to_telegram_html("**Docker** runs `apps` <in> containers\n```python\nprint('<hi>')\n```")
    assert "<b>Docker</b>" in html and "<code>apps</code>" in html and "&lt;in&gt;" in html
    assert "<pre>print(&#x27;&lt;hi&gt;&#x27;)</pre>" in html


def test_long_answers_are_split_for_telegram():
    chunks = ai.split_long("line\n" * 2000 + "x" * 7000)
    assert all(len(chunk) <= ai.MAX_CHUNK for chunk in chunks)
    assert "".join(chunks).replace("\n", "") == ("line" * 2000 + "x" * 7000)


# ---------- the AI chat in the bot ----------

def test_no_ai_button_without_a_key(telegram):
    assert say(telegram, "/help")["keyboard"] is None
    assert "know that one" in say(telegram, "🤖 AI chat")["text"]


def test_ai_chat_mode(telegram, fake_ai):
    assert say(telegram, "/help")["keyboard"] == handlers.MAIN_KEYBOARD     # the button appears
    [on] = chat(telegram, "🤖 AI chat")
    assert "AI chat is on" in on["text"] and on["keyboard"] == handlers.AI_KEYBOARD

    [answer] = chat(telegram, "What is Docker?")
    assert answer["text"] == "Hello from Groq"
    assert any(s["kind"] == "typing" for s in telegram.sent)              # shows "typing..." first

    fake_ai.groq["text"] = "It packages apps."
    chat(telegram, "Explain simpler")
    last_request = fake_ai.requests[-1][1]["messages"]
    assert [m["content"] for m in last_request[1:]] == [                   # it remembers the conversation
        "What is Docker?", "Hello from Groq", "Explain simpler"]

    assert "Nothing to do" in chat(telegram, "/tasks")[0]["text"]         # commands still work
    requests_before = len(fake_ai.requests)
    chat(telegram, "done with that, next question")                      # not the /done command in AI chat
    assert len(fake_ai.requests) == requests_before + 1

    [off] = chat(telegram, "⬅️ Exit AI")
    assert "AI chat is off" in off["text"] and off["keyboard"] == handlers.MAIN_KEYBOARD
    assert "know that one" in chat(telegram, "hello")[0]["text"]           # back to normal


def test_a_new_ai_chat_starts_fresh(telegram, fake_ai):
    chat(telegram, "/ai")
    chat(telegram, "first question")
    chat(telegram, "/exit")
    chat(telegram, "/ai")
    chat(telegram, "new topic")
    assert [m["content"] for m in fake_ai.requests[-1][1]["messages"][1:]] == ["new topic"]


def test_ai_failure_tells_the_user_and_alerts_the_owner(telegram, fake_ai):
    fake_ai.groq["status"] = 429
    chat(telegram, "/ai")
    replies = chat(telegram, "hi")
    texts = [r["text"] for r in replies]
    assert any("isn't available right now" in t for t in texts)
    assert any("Problem in the bot" in t and "asking the AI" in t for t in texts)
    with db.connect() as conn:
        assert ai.history(conn, OWNER) == []                              # a failed question isn't remembered


def test_ai_is_only_for_the_owner(telegram, fake_ai):
    say(telegram, f"/join {INVITE_CODE}", user=FRIEND)
    assert say(telegram, "/help", user=FRIEND)["keyboard"] is None
    assert "know that one" in chat(telegram, "/ai", user=FRIEND)[0]["text"]
    assert fake_ai.requests == []
