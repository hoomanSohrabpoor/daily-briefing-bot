"""Today's weather from Open-Meteo (free, no API key)."""
import logging
from dataclasses import dataclass
from html import escape

import httpx

from app import config

logger = logging.getLogger(__name__)

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

# WMO weather codes -> (emoji, short text). https://open-meteo.com/en/docs
_CODES = [
    ({0}, "☀️", "clear"),
    ({1, 2}, "🌤", "partly cloudy"),
    ({3}, "☁️", "cloudy"),
    ({45, 48}, "🌫", "fog"),
    (set(range(51, 58)), "🌦", "drizzle"),
    (set(range(61, 68)), "🌧", "rain"),
    (set(range(71, 78)), "❄️", "snow"),
    ({80, 81, 82}, "🌧", "showers"),
    ({85, 86}, "🌨", "snow showers"),
    ({95, 96, 99}, "⛈", "thunderstorm"),
]


@dataclass
class Weather:
    temperature: float
    code: int
    high: float
    low: float
    rain_chance: int | None  # percent; Open-Meteo can return no value


def describe(code: int) -> tuple[str, str]:
    for codes, emoji, text in _CODES:
        if code in codes:
            return emoji, text
    return "🌡", "unknown"


async def fetch_today() -> Weather | None:
    """Return today's weather, or None if the service can't be reached.

    The briefing must still go out when the weather is missing, so this never raises.
    """
    params = {
        "latitude": config.CITY_LATITUDE,
        "longitude": config.CITY_LONGITUDE,
        "current": "temperature_2m,weather_code",
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        "timezone": config.TIMEZONE.key,
        "forecast_days": 1,
    }
    try:
        async with httpx.AsyncClient(timeout=15, proxy=config.PROXY_URL, trust_env=False) as client:
            response = await client.get(FORECAST_URL, params=params)
            response.raise_for_status()
            data = response.json()
        return Weather(
            temperature=data["current"]["temperature_2m"],
            code=data["current"]["weather_code"],
            high=data["daily"]["temperature_2m_max"][0],
            low=data["daily"]["temperature_2m_min"][0],
            rain_chance=data["daily"]["precipitation_probability_max"][0],
        )
    except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as error:
        logger.warning("Weather not available: %r", error)
        return None


def render(weather: Weather | None) -> str:
    """Weather lines for an HTML message."""
    city = escape(config.CITY_NAME)
    if weather is None:
        return f"🌡 {city}: weather not available right now"
    emoji, text = describe(weather.code)
    lines = [
        f"{emoji} {city}: {weather.temperature:.0f}°C, {text}",
        f"High {weather.high:.0f}° · Low {weather.low:.0f}°",
    ]
    if weather.rain_chance is not None:
        lines.append(f"☔ Rain chance: {weather.rain_chance}%")
    return "\n".join(lines)
