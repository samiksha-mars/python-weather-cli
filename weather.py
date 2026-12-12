#!/usr/bin/env python3
"""Show the current weather for a city using the free Open-Meteo API (no API key)."""

import argparse
import http.client
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
TIMEOUT = 15  # seconds

WEATHER_CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Fog", 48: "Depositing rime fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    56: "Light freezing drizzle", 57: "Dense freezing drizzle",
    61: "Slight rain", 63: "Moderate rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Heavy freezing rain",
    71: "Slight snow", 73: "Moderate snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Slight rain showers", 81: "Moderate rain showers", 82: "Violent rain showers",
    85: "Slight snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Thunderstorm with heavy hail",
}

# Values shown below the condition: (label, Open-Meteo "current" variable, unit if the API omits one).
REPORT_FIELDS = [
    ("Temperature", "temperature_2m", "°C"),
    ("Feels like", "apparent_temperature", "°C"),
    ("Humidity", "relative_humidity_2m", "%"),
    ("Wind speed", "wind_speed_10m", "km/h"),
]
LABEL_WIDTH = len("Temperature: ")


class WeatherError(Exception):
    """A problem fetching or understanding weather data, with a user-facing message."""


def api_error_reason(error: urllib.error.HTTPError) -> str:
    """Return the "reason" from an Open-Meteo JSON error body, or "" if there isn't one."""
    try:
        body = json.loads(error.read().decode("utf-8"))
    except Exception:  # the body is optional extra detail; never let it mask the HTTP error
        return ""
    reason = body.get("reason") if isinstance(body, dict) else None
    return reason.strip() if isinstance(reason, str) else ""


def fetch_json(url: str) -> dict:
    """GET ``url`` and decode its JSON body, raising WeatherError on any failure."""
    request = urllib.request.Request(url, headers={"User-Agent": "weather-cli/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            body = response.read()
    except urllib.error.HTTPError as exc:
        message = f"Open-Meteo returned HTTP {exc.code} {exc.reason}"
        reason = api_error_reason(exc)
        raise WeatherError(f"{message}: {reason}" if reason else message) from exc
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, TimeoutError):
            raise WeatherError(f"Open-Meteo did not respond within {TIMEOUT} seconds") from exc
        raise WeatherError(f"could not reach Open-Meteo: {exc.reason}") from exc
    except TimeoutError as exc:
        raise WeatherError(f"Open-Meteo did not respond within {TIMEOUT} seconds") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise WeatherError(f"network error while contacting Open-Meteo: {exc}") from exc
    try:
        data = json.loads(body.decode("utf-8"))
    except ValueError as exc:
        raise WeatherError("Open-Meteo sent a response that is not valid JSON") from exc
    if not isinstance(data, dict):
        raise WeatherError("Open-Meteo sent a response that is not a JSON object")
    return data


def geocode(name: str) -> dict:
    """Return the best Open-Meteo geocoding match for ``name``; it has latitude and longitude."""
    params = urllib.parse.urlencode({"name": name, "count": 1, "language": "en", "format": "json"})
    data = fetch_json(f"{GEOCODING_URL}?{params}")
    results = data.get("results")
    if not results:
        raise WeatherError(f"Location not found: {name}")
    if not isinstance(results, list) or not isinstance(results[0], dict):
        raise WeatherError("Open-Meteo response has malformed geocoding results")
    place = results[0]
    for field in ("latitude", "longitude"):
        if field not in place:
            raise WeatherError(f"Open-Meteo response is missing '{field}'")
    return place


def get_current_weather(latitude: float, longitude: float) -> dict:
    params = urllib.parse.urlencode({
        "latitude": latitude,
        "longitude": longitude,
        "current": ",".join(["weather_code"] + [field for _, field, _ in REPORT_FIELDS]),
    })
    return fetch_json(f"{FORECAST_URL}?{params}")


def format_report(place: dict, forecast: dict) -> str:
    """Render the geocoded ``place`` and its Open-Meteo ``forecast`` as the text report."""
    current = forecast.get("current")
    if not isinstance(current, dict):
        raise WeatherError("Open-Meteo response did not include current weather")
    units = forecast.get("current_units")
    if not isinstance(units, dict):
        units = {}

    location = ", ".join(str(part) for part in (place.get("name"), place.get("country")) if part)
    condition = WEATHER_CODES.get(current.get("weather_code"), "Unknown")
    lines = [f"Weather in {location}:", f"  {'Condition:':<{LABEL_WIDTH}}{condition}"]
    for label, field, default_unit in REPORT_FIELDS:
        if field not in current:
            raise WeatherError(f"Open-Meteo response is missing '{field}'")
        value = current[field]
        shown = "n/a" if value is None else f"{value}{units.get(field, default_unit)}"
        lines.append(f"  {label + ':':<{LABEL_WIDTH}}{shown}")
    return "\n".join(lines)


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(
        description="Show current weather for a city (Open-Meteo, no API key required).")
    parser.add_argument("city", help="City name")
    args = parser.parse_args(argv)

    try:
        place = geocode(args.city)
        forecast = get_current_weather(place["latitude"], place["longitude"])
        report = format_report(place, forecast)
    except WeatherError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)
    except KeyboardInterrupt:
        # Ctrl-C while waiting on the network: stop quietly with the conventional status.
        print(file=sys.stderr)
        sys.exit(130)
    print(report)


if __name__ == "__main__":
    main()
