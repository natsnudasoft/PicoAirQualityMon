import io
import os
import sys
import json
import logging
import unittest
from unittest.mock import MagicMock, patch

logging.basicConfig(level=logging.DEBUG, format="%(levelname)s [%(name)s]: %(message)s")

for mod_name in ("supervisor", "storage", "wifi", "microcontroller", "adafruit_httpserver"):
    if mod_name not in sys.modules:
        sys.modules[mod_name] = MagicMock()

http_mod = sys.modules["adafruit_httpserver"]
http_mod.GET = "GET"
http_mod.POST = "POST"
http_mod.Headers = dict
http_mod.JSONResponse = lambda req, payload, status=200, headers=None: {
    "status_code": status,
    "body": payload,
    "headers": headers,
}
http_mod.ChunkedResponse = lambda req, body_gen, content_type="application/json", status=200, headers=None: {
    "status_code": status,
    "body": json.loads("".join(body_gen())),
    "headers": headers,
}

from air_quality_api import AirQualityAPI

class FakeServer:
    def __init__(self):
        self.routes = {}

    def route(self, path, methods=None):
        def decorator(fn):
            self.routes[path] = fn
            return fn
        return decorator

class FakeRequest:
    def __init__(self, method="GET", headers=None, body=b"", json_data=None, query_params=None):
        self.method = method
        self.headers = headers or {}
        self.body = body
        self._json = json_data
        self.query_params = query_params or {}

    def json(self):
        return self._json

class TestAirQualityAPI(unittest.TestCase):
    def setUp(self):
        self.server = FakeServer()
        self.display = MagicMock()
        self.sht4x = MagicMock()
        self.scd4x = MagicMock()
        self.sen5x = MagicMock()
        self.log = logging.getLogger("test_api")
        self.eeprom_logger = MagicMock()
        self.api = AirQualityAPI(self.server, self.display, self.sht4x, self.scd4x, self.sen5x, self.eeprom_logger, self.log)
        self.api.setup_routes()

    def test_update_rejects_bad_token(self):
        os.environ["API_UPDATE_PASSWORD"] = "secret"
        req = FakeRequest(method="POST", headers={"X-Update-Token": "wrong", "X-Filename": "code.py"}, body=b"print(1)")
        resp = self.server.routes["/api/v1/system/update"](req)
        self.assertEqual(resp["status_code"], 401)
        self.assertEqual(len(self.api.pending_writes), 0)

    def test_update_rejects_path_traversal(self):
        os.environ["API_UPDATE_PASSWORD"] = "secret"
        req = FakeRequest(method="POST", headers={"X-Update-Token": "secret", "X-Filename": "../boot.py"}, body=b"x")
        resp = self.server.routes["/api/v1/system/update"](req)
        self.assertEqual(resp["status_code"], 400)
        self.assertEqual(len(self.api.pending_writes), 0)

    def test_update_queues_valid_file(self):
        os.environ["API_UPDATE_PASSWORD"] = "secret"
        req = FakeRequest(method="POST", headers={"X-Update-Token": "secret", "X-Filename": "code.py"}, body=b"print(1)")
        resp = self.server.routes["/api/v1/system/update"](req)
        self.assertEqual(resp["status_code"], 200)
        self.assertEqual(resp["body"]["status"], "queued")
        self.assertEqual(len(self.api.pending_writes), 1)

    def test_update_status_reports_queue(self):
        self.api.pending_writes.append(("code.py", b"print(1)"))
        resp = self.server.routes["/api/v1/system/update_status"](FakeRequest())
        self.assertEqual(resp["body"]["pending_writes"], 1)
        self.assertIsNone(resp["body"]["last_write_error"])

    def test_flush_writes_saves_file(self):
        written = {}

        def fake_open(path, mode="r"):
            buf = io.BytesIO()
            orig_close = buf.close
            def close_and_save():
                written[path] = buf.getvalue()
                orig_close()
            buf.close = close_and_save
            return buf

        self.api.pending_writes.append(("static/index.htm", b"<html>OK</html>"))
        with patch("os.mkdir"), patch("os.remove"), patch("builtins.open", side_effect=fake_open):
            self.api.flush_writes()

        self.assertEqual(len(self.api.pending_writes), 0)
        self.assertIsNone(self.api.last_write_error)
        self.assertEqual(written["/static/index.htm"], b"<html>OK</html>")
        
    def test_logs_route_returns_entries(self):
        entry = MagicMock(
            timestamp=1735750000, CO2=520, temperature=21.456,
            relative_humidity=45.123, pm1p0=1.2, pm2p5=2.3,
            pm4p0=3.4, pm10p0=4.5, voc_index=102.4
        )
        self.eeprom_logger._current_log_count = 1
        self.eeprom_logger._log_start_index = 0
        self.eeprom_logger.read_air_quality_log.return_value = entry

        resp = self.server.routes["/api/v1/logs"](FakeRequest())

        self.assertEqual(resp["status_code"], 200)
        self.assertEqual(resp["body"]["count"], 1)
        self.assertEqual(resp["body"]["log_start_index"], 0)
        self.assertEqual(resp["body"]["current_log_count"], 1)
        self.assertEqual(resp["body"]["logs"][0]["co2"], 520)
        self.assertEqual(resp["body"]["logs"][0]["temp"], 21.46)
        self.eeprom_logger.read_air_quality_log.assert_called_once_with(0)

    def test_logs_route_honors_limit(self):
        entries = [
            MagicMock(
                timestamp=1735750000 + i, CO2=500 + i, temperature=21.0,
                relative_humidity=45.0, pm1p0=1.0, pm2p5=2.0,
                pm4p0=3.0, pm10p0=4.0, voc_index=100.0
            )
            for i in range(5)
        ]
        self.eeprom_logger._current_log_count = 5
        self.eeprom_logger._log_start_index = 2
        self.eeprom_logger.read_air_quality_log.side_effect = lambda idx: entries[idx]

        resp = self.server.routes["/api/v1/logs"](FakeRequest(query_params={"limit": "2"}))

        self.assertEqual(resp["status_code"], 200)
        self.assertEqual(resp["body"]["count"], 2)
        self.assertEqual(resp["body"]["current_log_count"], 5)
        self.assertEqual(len(resp["body"]["logs"]), 2)
        # Should read newest first (indices 4, then 3)
        self.assertEqual(resp["body"]["logs"][0]["co2"], 504)
        self.assertEqual(resp["body"]["logs"][1]["co2"], 503)

    def test_logs_reset_requires_valid_token(self):
        os.environ["API_UPDATE_PASSWORD"] = "secret"
        req = FakeRequest(method="POST", headers={"X-Update-Token": "wrong"})
        resp = self.server.routes["/api/v1/logs/reset"](req)
        self.assertEqual(resp["status_code"], 401)
        self.eeprom_logger.reset_logs.assert_not_called()

    def test_logs_reset_clears_logs_with_valid_token(self):
        os.environ["API_UPDATE_PASSWORD"] = "secret"
        req = FakeRequest(method="POST", headers={"X-Update-Token": "secret"})
        resp = self.server.routes["/api/v1/logs/reset"](req)
        self.assertEqual(resp["status_code"], 200)
        self.assertEqual(resp["body"]["status"], "success")
        self.eeprom_logger.reset_logs.assert_called_once()

if __name__ == "__main__":
    unittest.main()