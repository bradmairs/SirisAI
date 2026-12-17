"""Weather tool via Open-Meteo (app/weather/client.py) -- free, no API key
needed. Registered only when SIRISAI_WEATHER_LATITUDE and
SIRISAI_WEATHER_LONGITUDE are both set.
"""

from typing import Any

from app.plugins.base import Tool, ToolPermission
from app.weather.client import WeatherClient


class WeatherForecastTool(Tool):
    name = "weather_forecast"
    description = (
        "Get the weather forecast for the next few days at the home location: conditions, high/low, and "
        "chance of rain per day (today first). Use for 'will it rain tomorrow', 'do I need an umbrella', "
        "'what's the weekend like'. For one day, pass day ('tomorrow', 'saturday'): just that day comes back."
    )
    permission = ToolPermission.READ
    parameters = {
        "type": "object",
        "properties": {
            "days": {"type": "integer", "description": "How many days to include, 1-7. Defaults to 3."},
            "day": {"type": "string", "description": "Just one day: today, tomorrow, or a weekday like saturday"},
        },
        "required": [],
    }

    def __init__(self, client: WeatherClient, timezone: str = "auto") -> None:
        self._client = client
        self._timezone = timezone

    def run(self, days: int = 3, day: str | None = None, **kwargs: Any) -> Any:
        if not day:
            return self._client.forecast(days=days, timezone=self._timezone)
        # 4.48: asked about tomorrow, llama3.1 read today's entry from the list (a high of 31.6, not 18.6).
        wanted = str(day).strip().lower()
        out = self._client.forecast(days=7, timezone=self._timezone)
        for d in out:
            if wanted in (d.get("day"), str(d.get("date")), str(d.get("weekday", "")).lower(), str(d.get("weekday", "")).lower()[:3]):
                return d
        return out[: max(1, min(int(days or 3), 7))]


class WeatherCurrentTool(Tool):
    name = "weather_current"
    description = (
        "The weather outside at home right now: temperature, humidity, wind, rain and conditions. Use this for "
        "'what's the temperature outside', 'how cold is it out', 'is it raining' -- not Home Assistant."
    )
    permission = ToolPermission.READ
    parameters = {"type": "object", "properties": {}, "required": []}

    def __init__(self, client: WeatherClient) -> None:
        self._client = client

    def run(self, **kwargs: Any) -> Any:
        return self._client.current()
