import sys
import logging
import unittest
from unittest.mock import MagicMock

logging.basicConfig(level=logging.WARNING, format="%(levelname)s [%(name)s]: %(message)s")

for mod_name in ("micropython", "adafruit_24lc32", "adafruit_logging"):
    if mod_name not in sys.modules:
        sys.modules[mod_name] = MagicMock()

sys.modules["micropython"].const = lambda x: x

from air_quality_eeprom_logger import AirQualityEEPROMLogger, AirQuality

class FakeEEPROM(bytearray):
    def __init__(self):
        super().__init__(4096)
        self._i2c = MagicMock()

class TestAirQualityEEPROMLogger(unittest.TestCase):
    def setUp(self):
        self.eeprom = FakeEEPROM()
        self.log = logging.getLogger("test_eeprom")
        self.logger = AirQualityEEPROMLogger(self.eeprom, self.log)

    def test_log_and_read_single_entry(self):
        sample = AirQuality(1735750000, CO2=612, temperature=21.5, relative_humidity=48.25, pm2p5=4.0, voc_index=115.0)
        self.logger.log_air_quality(sample)
        logs = self.logger.read_ordered_logs()

        self.assertEqual(len(logs), 1)
        self.assertEqual(logs[0].CO2, 612)
        self.assertAlmostEqual(logs[0].temperature, 21.5, places=3)
        self.assertAlmostEqual(logs[0].relative_humidity, 48.25, places=3)

    def test_circular_buffer_wraps_at_107_records(self):
        for i in range(110):
            self.logger.log_air_quality(AirQuality(1000 + i, CO2=400 + i))

        logs = self.logger.read_ordered_logs()
        self.assertEqual(len(logs), 107)
        self.assertEqual(logs[0].CO2, 509)
        self.assertEqual(logs[-1].CO2, 403)

if __name__ == "__main__":
    unittest.main()