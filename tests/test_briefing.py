import asyncio
from datetime import date, timedelta

import httpx

from app import briefing, db, tasks, users, weather
from app.weather import fetch_today as real_fetch_today  # the conftest replaces weather.fetch_today
from tests.conftest import FRIEND, OWNER, buttons


def test_persian_date():
    assert briefing.persian_date(date(2026, 12, 16)) == "چهارشنبه ۲۵ آذر ۱۴۰۵"
    assert briefing.persian_date(date(2026, 3, 21)) == "شنبه ۱ فروردین ۱۴۰۵"   # Nowruz
    assert "‌" in briefing.persian_date(date(2026, 12, 15))            # half-space in "Tuesday"


def test_weather_codes():
    assert weather.describe(0) == ("☀️", "clear")
    assert weather.describe(63) == ("🌧", "rain")
    assert weather.describe(12)[1] == "unknown"


def test_weather_render():
    text = weather.render(weather.Weather(temperature=9.4, code=61, high=12.2, low=5.8, rain_chance=None))
    assert "9°C, rain" in text and "High 12° · Low 6°" in text and "☔" not in text
    assert "not available" in weather.render(None)


def _fake_http(monkeypatch, handler):
    """Make weather.py use a fake server instead of the internet."""
    real_client = httpx.AsyncClient

    def client(**kwargs):
        kwargs.pop("proxy", None)
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(weather.httpx, "AsyncClient", client)


def test_weather_fetch_parses_open_meteo(monkeypatch):
    _fake_http(monkeypatch, lambda request: httpx.Response(200, json={
        "current": {"temperature_2m": 11.2, "weather_code": 3},
        "daily": {"temperature_2m_max": [13.0], "temperature_2m_min": [8.0], "precipitation_probability_max": [3]},
    }))
    result = asyncio.run(real_fetch_today())
    assert result == weather.Weather(temperature=11.2, code=3, high=13.0, low=8.0, rain_chance=3)


def test_weather_fetch_never_raises(monkeypatch):
    def down(request):
        raise httpx.ConnectError("down")

    _fake_http(monkeypatch, down)
    assert asyncio.run(real_fetch_today()) is None
    _fake_http(monkeypatch, lambda request: httpx.Response(200, json={"something": "else"}))
    assert asyncio.run(real_fetch_today()) is None


def test_morning_header():
    text = briefing.morning_header(date(2026, 12, 16), None)
    assert "Good morning" in text and "Wednesday, December 16, 2026" in text and "not available" in text


def test_evening_check(telegram):
    asyncio.run(briefing.send_evening(telegram))
    assert telegram.sent == []                       # quiet on days with no tasks

    with db.connect() as conn:
        tasks.add(conn, OWNER, "Gym daily", tasks.today())
    asyncio.run(briefing.send_evening(telegram))
    assert "⏭ Skip the rest today" in buttons(telegram.last["keyboard"])
    assert "⏰ Remind me in 1 hour" in buttons(telegram.last["keyboard"])

    with db.connect() as conn:
        tasks.skip_open(conn, OWNER, tasks.today())
    asyncio.run(briefing.send_evening(telegram))
    assert "Everything is done or skipped" in telegram.last["text"]


def test_morning_briefing_goes_to_every_user_with_their_own_tasks(telegram):
    with db.connect() as conn:
        users.join(conn, FRIEND, FRIEND, "Friend")
        tasks.add(conn, OWNER, "Gym daily", tasks.today())
        tasks.add(conn, FRIEND, "Piano daily", tasks.today())
    asyncio.run(briefing.send_morning(telegram))
    lists = {s["chat_id"]: buttons(s["keyboard"]) for s in telegram.sent if s["keyboard"]}
    assert lists == {OWNER: ["⬜ Gym"], FRIEND: ["⬜ Piano"]}


def test_the_owner_is_never_deactivated(telegram):
    telegram.blocked_by.add(OWNER)
    asyncio.run(briefing.send_morning(telegram))
    with db.connect() as conn:
        assert users.get(conn, OWNER) is not None


def test_a_snooze_after_midnight_shows_the_evening_it_came_from(telegram):
    yesterday = tasks.today() - timedelta(days=1)
    with db.connect() as conn:
        owner = users.get(conn, OWNER)
        tasks.add(conn, OWNER, "Gym daily", yesterday)
    asyncio.run(briefing.send_evening(telegram, only=owner, day=yesterday))
    skip_button = telegram.last["keyboard"]["inline_keyboard"][-1][1]["callback_data"]
    assert skip_button == f"skip:{yesterday}"


def test_a_removed_user_gets_no_pending_snooze(telegram):
    with db.connect() as conn:
        friend = users.join(conn, FRIEND, FRIEND, "Friend")
        tasks.add(conn, FRIEND, "Piano daily", tasks.today())
        users.deactivate(conn, FRIEND)
    asyncio.run(briefing.send_evening(telegram, only=friend))
    assert telegram.sent == []


def test_a_user_who_blocked_the_bot_is_deactivated(telegram):
    with db.connect() as conn:
        users.join(conn, FRIEND, FRIEND, "Friend")
    telegram.blocked_by.add(FRIEND)
    asyncio.run(briefing.send_morning(telegram))
    assert {s["chat_id"] for s in telegram.sent} == {OWNER}     # the owner still got theirs
    with db.connect() as conn:
        assert users.get(conn, FRIEND) is None
