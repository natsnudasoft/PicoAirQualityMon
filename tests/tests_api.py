import io
import os
import sys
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
    def __init__(self, method="GET", headers=None, body=b"", json_data=None):
        self.method = method
        self.headers = headers or {}
        self.body = body
        self._json = json_data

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
        self.api = AirQualityAPI(self.server, self.display, self.sht4x, self.scd4x, self.sen5x, self.log)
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

if __name__ == "__main__":
    unittest.main()