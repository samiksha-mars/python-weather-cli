import io
import json
import unittest
import urllib.error
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import weather

LONDON = {"name": "London", "country": "United Kingdom", "latitude": 51.5, "longitude": -0.12}
FORECAST = {
    "current_units": {
        "temperature_2m": "°C",
        "apparent_temperature": "°C",
        "relative_humidity_2m": "%",
        "wind_speed_10m": "km/h",
    },
    "current": {
        "temperature_2m": 12.4,
        "apparent_temperature": 11.8,
        "relative_humidity_2m": 76,
        "weather_code": 2,
        "wind_speed_10m": 14.3,
    },
}


def fake_response(payload):
    """A stand-in for the object returned by urllib.request.urlopen."""
    response = mock.MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(payload).encode("utf-8")
    return response


def fake_api(url):
    """Route fetch_json calls to canned geocoding / forecast responses."""
    if url.startswith(weather.GEOCODING_URL):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
        return {"results": [LONDON]} if query["name"] == ["London"] else {}
    if url.startswith(weather.FORECAST_URL):
        return FORECAST
    raise AssertionError(f"unexpected URL {url}")


class FetchJsonTest(unittest.TestCase):

    def test_decodes_json_and_sets_timeout(self):
        with mock.patch("urllib.request.urlopen", return_value=fake_response({"ok": True})) as urlopen:
            self.assertEqual(weather.fetch_json("https://example.invalid/"), {"ok": True})
        self.assertEqual(urlopen.call_args.kwargs["timeout"], 15)

    def test_network_failures_become_weather_errors(self):
        failures = [
            urllib.error.URLError("Name or service not known"),
            urllib.error.URLError(TimeoutError("timed out")),
            urllib.error.HTTPError("https://example.invalid/", 503, "Service Unavailable", {}, None),
            TimeoutError("The read operation timed out"),
            ConnectionResetError(104, "Connection reset by peer"),
        ]
        for failure in failures:
            with self.subTest(failure=failure):
                with mock.patch("urllib.request.urlopen", side_effect=failure):
                    with self.assertRaises(weather.WeatherError):
                        weather.fetch_json("https://example.invalid/")

    def test_timeout_message(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            with self.assertRaisesRegex(weather.WeatherError, "did not respond within 15 seconds"):
                weather.fetch_json("https://example.invalid/")

    def test_http_error_includes_open_meteo_reason(self):
        body = io.BytesIO(b'{"error": true, "reason": "Latitude must be in range of -90 to 90."}')
        error = urllib.error.HTTPError("https://example.invalid/", 400, "Bad Request", {}, body)
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(weather.WeatherError) as caught:
                weather.fetch_json("https://example.invalid/")
        self.assertEqual(str(caught.exception),
                         "Open-Meteo returned HTTP 400 Bad Request: Latitude must be in range of -90 to 90.")

    def test_http_error_without_json_body(self):
        for body in (None, io.BytesIO(b"<html>Bad Gateway</html>"), io.BytesIO(b'["oops"]')):
            with self.subTest(body=body):
                error = urllib.error.HTTPError("https://example.invalid/", 502, "Bad Gateway", {}, body)
                with mock.patch("urllib.request.urlopen", side_effect=error):
                    with self.assertRaises(weather.WeatherError) as caught:
                        weather.fetch_json("https://example.invalid/")
                self.assertEqual(str(caught.exception), "Open-Meteo returned HTTP 502 Bad Gateway")

    def test_invalid_json(self):
        response = mock.MagicMock()
        response.__enter__.return_value.read.return_value = b"<html>oops</html>"
        with mock.patch("urllib.request.urlopen", return_value=response):
            with self.assertRaisesRegex(weather.WeatherError, "not valid JSON"):
                weather.fetch_json("https://example.invalid/")

    def test_json_that_is_not_an_object(self):
        for payload in ([], None, "London", 42):
            with self.subTest(payload=payload):
                with mock.patch("urllib.request.urlopen", return_value=fake_response(payload)):
                    with self.assertRaisesRegex(weather.WeatherError, "not a JSON object"):
                        weather.fetch_json("https://example.invalid/")


class WeatherCodesTest(unittest.TestCase):

    def test_all_open_meteo_codes_have_descriptions(self):
        # WMO weather interpretation codes documented by Open-Meteo.
        documented = {0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67,
                      71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99}
        self.assertEqual(set(weather.WEATHER_CODES), documented)


class GeocodeTest(unittest.TestCase):

    def test_returns_first_result(self):
        with mock.patch.object(weather, "fetch_json", side_effect=fake_api):
            self.assertEqual(weather.geocode("London"), LONDON)

    def test_unknown_location(self):
        with mock.patch.object(weather, "fetch_json", side_effect=fake_api):
            with self.assertRaises(weather.WeatherError):
                weather.geocode("Nowhereville")

    def test_city_name_is_url_encoded(self):
        with mock.patch.object(weather, "fetch_json", return_value={"results": [LONDON]}) as fetch:
            weather.geocode("São Paulo & Co")
        query = urllib.parse.parse_qs(urllib.parse.urlparse(fetch.call_args.args[0]).query)
        self.assertEqual(query["name"], ["São Paulo & Co"])

    def test_malformed_results(self):
        responses = {
            "results not a list": {"results": {"name": "London"}},
            "result not an object": {"results": ["London"]},
            "missing latitude": {"results": [{"name": "London", "longitude": -0.12}]},
            "missing longitude": {"results": [{"name": "London", "latitude": 51.5}]},
        }
        for name, response in responses.items():
            with self.subTest(name):
                with mock.patch.object(weather, "fetch_json", return_value=response):
                    with self.assertRaisesRegex(weather.WeatherError, "^Open-Meteo response"):
                        weather.geocode("London")


class GetCurrentWeatherTest(unittest.TestCase):

    def test_requests_every_reported_variable(self):
        with mock.patch.object(weather, "fetch_json", return_value=FORECAST) as fetch:
            weather.get_current_weather(51.5, -0.12)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(fetch.call_args.args[0]).query)
        self.assertEqual(query["latitude"], ["51.5"])
        self.assertEqual(query["longitude"], ["-0.12"])
        self.assertEqual(set(query["current"][0].split(",")), set(FORECAST["current"]))


class FormatReportTest(unittest.TestCase):

    def test_report_layout(self):
        self.assertEqual(weather.format_report(LONDON, FORECAST), "\n".join([
            "Weather in London, United Kingdom:",
            "  Condition:   Partly cloudy",
            "  Temperature: 12.4°C",
            "  Feels like:  11.8°C",
            "  Humidity:    76%",
            "  Wind speed:  14.3km/h",
        ]))

    def test_uses_units_reported_by_open_meteo(self):
        forecast = {**FORECAST, "current_units": {**FORECAST["current_units"], "temperature_2m": "°F"}}
        self.assertIn("  Temperature: 12.4°F\n", weather.format_report(LONDON, forecast))

    def test_default_units_when_open_meteo_sends_none(self):
        for units in ({}, None, "metric"):
            with self.subTest(current_units=units):
                report = weather.format_report(LONDON, {**FORECAST, "current_units": units})
                self.assertIn("12.4°C", report)
                self.assertIn("14.3km/h", report)

    def test_unknown_weather_code(self):
        forecast = {**FORECAST, "current": {**FORECAST["current"], "weather_code": 42}}
        self.assertIn("  Condition:   Unknown\n", weather.format_report(LONDON, forecast))

    def test_null_value_is_shown_as_not_available(self):
        forecast = {**FORECAST, "current": {**FORECAST["current"], "apparent_temperature": None}}
        report = weather.format_report(LONDON, forecast)
        self.assertIn("  Feels like:  n/a\n", report)
        self.assertNotIn("None", report)

    def test_missing_field(self):
        current = dict(FORECAST["current"])
        del current["wind_speed_10m"]
        with self.assertRaisesRegex(weather.WeatherError, "missing 'wind_speed_10m'"):
            weather.format_report(LONDON, {**FORECAST, "current": current})


class MainTest(unittest.TestCase):

    def run_main(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        code = 0
        with redirect_stdout(out), redirect_stderr(err):
            try:
                weather.main(list(argv))
            except SystemExit as exc:
                code = exc.code
        return code, out.getvalue(), err.getvalue()

    def test_prints_current_weather(self):
        with mock.patch.object(weather, "fetch_json", side_effect=fake_api):
            code, out, _ = self.run_main("London")
        self.assertEqual(code, 0)
        self.assertIn("Weather in London, United Kingdom:", out)
        self.assertIn("Partly cloudy", out)
        self.assertIn("12.4°C", out)
        self.assertIn("76%", out)
        self.assertIn("14.3km/h", out)

    def test_place_without_country(self):
        # Open-Meteo omits "country" for some places, e.g. McMurdo Station in Antarctica.
        mcmurdo = {"name": "McMurdo Station", "country_code": "AQ", "latitude": -77.8, "longitude": 166.8}
        with mock.patch.object(weather, "fetch_json", side_effect=[{"results": [mcmurdo]}, FORECAST]):
            code, out, _ = self.run_main("McMurdo Station")
        self.assertEqual(code, 0)
        self.assertIn("Weather in McMurdo Station:\n", out)

    def test_unknown_location_exits_with_error(self):
        with mock.patch.object(weather, "fetch_json", side_effect=fake_api):
            code, out, err = self.run_main("Nowhereville")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("Location not found: Nowhereville", err)

    def test_network_error_exits_with_error(self):
        error = urllib.error.URLError("Name or service not known")
        with mock.patch("urllib.request.urlopen", side_effect=error):
            code, _, err = self.run_main("London")
        self.assertEqual(code, 1)
        self.assertIn("Error: could not reach Open-Meteo: Name or service not known", err)

    def test_timeout_exits_with_error(self):
        with mock.patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            code, out, err = self.run_main("London")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("did not respond", err)

    def test_ctrl_c_exits_without_traceback(self):
        with mock.patch.object(weather, "fetch_json", side_effect=KeyboardInterrupt):
            code, out, err = self.run_main("London")
        self.assertEqual(code, 130)
        self.assertEqual(out, "")
        self.assertNotIn("Traceback", err)

    def test_malformed_forecast_exits_with_error(self):
        responses = {"missing current": {}, "missing field": {"current": {"weather_code": 2}}}
        for name, forecast in responses.items():
            with self.subTest(name):
                api = [{"results": [LONDON]}, forecast]
                with mock.patch.object(weather, "fetch_json", side_effect=api):
                    code, out, err = self.run_main("London")
                self.assertEqual(code, 1)
                self.assertEqual(out, "")
                self.assertIn("Error: Open-Meteo response", err)


if __name__ == "__main__":
    unittest.main()
