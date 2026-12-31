# air_quality_eeprom_logger.py
import time
from micropython import const
from adafruit_24lc32 import EEPROM_I2C
from adafruit_logging import Logger
from collections import namedtuple
import struct

_MAX_LOG_COUNT = 107 #(int)((4096 - 4) / 38)
_PAGE_WRITE_CACHE_SIZE = const(32)
_PAGE_COUNT = const(128)

class AirQuality:
    def __init__(self, timestamp, *, CO2 = 0, temperature = 0.0, relative_humidity = 0.0, pm1p0 = 0.0, pm2p5 = 0.0, pm4p0 = 0.0, pm10p0 = 0.0, voc_index = 0):
        self.timestamp = timestamp
        self.CO2 = CO2
        self.temperature = temperature
        self.relative_humidity = relative_humidity
        self.pm1p0 = pm1p0
        self.pm2p5 = pm2p5
        self.pm4p0 = pm4p0
        self.pm10p0 = pm10p0
        self.voc_index = voc_index
        #Optional secondary (less accurate) values
        self.scd4x_temperature = 0
        self.scd4x_relative_humidity = 0
        self.sen5x_temperature = 0
        self.sen5x_relative_humidity = 0
        
    def __repr__(self):
     return f"AirQuality({self.timestamp}, {self.CO2}, {self.temperature}, {self.relative_humidity}, {self.pm1p0}, {self.pm2p5}, {self.pm4p0}, {self.pm10p0}, {self.voc_index})"

# Handles logging of Air Quality sensor data to a CAT24C32 (why is it called 24LC32?) EEPROM
#==============EEPROM Data Layout==============
#[0-*]:air_quality_values, [4092,4093]:log_start_index, [4094,4095]:log_count
#air_quality_value      = timestamp,  CO2,     Temp,      RH,      pm1p0,    pm2p5,    pm4p0,   pm10p0,     voc
#air_quality_value_size =   int(8)   int(2),  float(4), float(4), float(4), float(4), float(4), float(4), float(4) = 38 bytes
#log_start_index        = int (2)
#log_count              = int (2)
class AirQualityEEPROMLogger:
    def __init__(self, eeprom: EEPROM_I2C, log: Logger):
        self._eeprom = eeprom
        self.__log = log
        self._log_start_index = int.from_bytes(eeprom[4092:4094], "big")
        self._current_log_count = int.from_bytes(eeprom[4094:4096], "big")
        self.__log.debug("AirQualityEEPROMLogger: Log Start: %s, Log Count: %s", self._log_start_index, self._current_log_count)
        
    def read_ordered_logs(self):
        air_quality_logs = []
        for i in reversed(range(self._current_log_count)):
            air_quality_logs.append(self.read_air_quality_log(i))
        return air_quality_logs
        
    def read_air_quality_log(self, log_index) -> AirQuality:
        index = ((log_index + self._log_start_index) % _MAX_LOG_COUNT) * 38
        self.__log.debug("AirQualityEEPROMLogger: Reading Air Quality Log at index: %i", index)
        air_quality_array = []
        index = self.__read_long(index, air_quality_array)  #timestamp
        index = self.__read_short(index, air_quality_array) #CO2
        index = self.__read_float(index, air_quality_array) #Temp
        index = self.__read_float(index, air_quality_array) #RH
        index = self.__read_float(index, air_quality_array) #pm1.0
        index = self.__read_float(index, air_quality_array) #pm2.5
        index = self.__read_float(index, air_quality_array) #pm4.0
        index = self.__read_float(index, air_quality_array) #pm10.0
        index = self.__read_float(index, air_quality_array) #voc
        return AirQuality(
            air_quality_array[0],
            CO2 = air_quality_array[1],
            temperature = air_quality_array[2],
            relative_humidity = air_quality_array[3],
            pm1p0 = air_quality_array[4],
            pm2p5 = air_quality_array[5],
            pm4p0 = air_quality_array[6],
            pm10p0 = air_quality_array[7],
            voc_index = air_quality_array[8])
    
    def log_air_quality(self, air_quality: AirQuality):
        index = ((self._current_log_count + self._log_start_index) % _MAX_LOG_COUNT) * 38
        self.__log.debug("AirQualityEEPROMLogger: Logging Air Quality at index: %i", index)
        index = self.__write_long(index, air_quality.timestamp)
        index = self.__write_short(index, air_quality.CO2)
        index = self.__write_float(index, air_quality.temperature)
        index = self.__write_float(index, air_quality.relative_humidity)
        index = self.__write_float(index, air_quality.pm1p0)
        index = self.__write_float(index, air_quality.pm2p5)
        index = self.__write_float(index, air_quality.pm4p0)
        index = self.__write_float(index, air_quality.pm10p0)
        index = self.__write_float(index, air_quality.voc_index)
        if self._current_log_count < _MAX_LOG_COUNT:
            self._current_log_count += 1
            self._eeprom[4094:4096] = self._current_log_count.to_bytes(2, "big")
        else:
            # Start overwriting existing logs if full.
            self._log_start_index = (self._log_start_index + 1) % _MAX_LOG_COUNT
            self._eeprom[4092:4094] = self._log_start_index.to_bytes(2, "big")
            
    def reset_logs(self):
        self.__log.debug("CAT24C32: Clearing EEPROM...")
        buffer = bytearray(_PAGE_WRITE_CACHE_SIZE + 2)
        with self._eeprom._i2c as i2c:
            for i in range(_PAGE_COUNT):
                word_address = i * _PAGE_WRITE_CACHE_SIZE
                self.__log.debug("Clearing page starting at 0x%04x", word_address)
                buffer[0] = word_address >> 8
                buffer[1] = word_address & 0xFF
                i2c.write(buffer)
                time.sleep(0.005)
        self._log_start_index = 0
        self._current_log_count = 0
        self.__log.debug("CAT24C32: EEPROM cleared.")
        self.__log.debug("AirQualityEEPROMLogger: Log Start: %s, Log Count: %s", self._log_start_index, self._current_log_count)
        
    def __write_short(self, index, value):
        return self.__write_value(index, value, 2)
        
    def __write_int(self, index, value):
        return self.__write_value(index, value, 4)
    
    def __write_long(self, index, value):
        return self.__write_value(index, value, 8)
        
    def __write_value(self, index, value, size_bytes):
        self._eeprom[index:index + size_bytes] = value.to_bytes(size_bytes, "big")
        return index + size_bytes
        
    def __write_float(self, index, value):
        self._eeprom[index:index + 4] = struct.pack(">f", value)
        return index + 4
        
    def __read_short(self, index, air_quality_array: []):
        return self.__read_value(index, 2, air_quality_array)
        
    def __read_int(self, index, air_quality_array: []):
        return self.__read_value(index, 4, air_quality_array)
        
    def __read_long(self, index, air_quality_array: []):
        return self.__read_value(index, 8, air_quality_array)
    
    def __read_value(self, index, size_bytes, air_quality_array: []):
        air_quality_array.append(int.from_bytes(self._eeprom[index:index + size_bytes], "big"))
        return index + size_bytes
        
    def __read_float(self, index, air_quality_array: []):
        air_quality_array.append(struct.unpack(">f", self._eeprom[index:index + 4])[0])
        return index + 4