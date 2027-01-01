import os
import tempfile
import unittest
from unittest.mock import patch, MagicMock

import deploy

class TestDeploy(unittest.TestCase):
    def test_gather_files_includes_core_scripts(self):
        files = deploy.gather_files()
        self.assertIn("code.py", files)
        self.assertIn("air_quality_api.py", files)
        self.assertIn("air_quality_eeprom_logger.py", files)

    def test_get_file_hash_changes_when_content_changes(self):
        with tempfile.NamedTemporaryFile(delete=False) as tmp:
            tmp.write(b"version 1")
            path = tmp.name
        try:
            hash1 = deploy.get_file_hash(path)
            with open(path, "wb") as f:
                f.write(b"version 2")
            hash2 = deploy.get_file_hash(path)
            self.assertNotEqual(hash1, hash2)
        finally:
            os.remove(path)

    def test_check_device_writable_falls_back_when_unreachable(self):
        with patch("urllib.request.urlopen", side_effect=OSError("Connection timed out")):
            self.assertFalse(deploy.check_device_writable("your-pico-ip-address"))

    def test_check_device_writable_returns_true_in_ota_mode(self):
        fake_resp = MagicMock()
        fake_resp.read.return_value = b'{"ota_writable": true}'
        fake_resp.__enter__.return_value = fake_resp
        with patch("urllib.request.urlopen", return_value=fake_resp):
            self.assertTrue(deploy.check_device_writable("your-pico-ip-address"))

if __name__ == "__main__":
    unittest.main()
