import os
import gc
import time
import asyncio
import wifi
import socketpool
import board
import displayio
import busio
import adafruit_logging as logging
from adafruit_httpserver import (
    REQUEST_HANDLED_RESPONSE_SENT,
    MIMETypes,
    Headers,
    FileResponse,
    Response,
    Request,
    Server,
)
from adafruit_bitmap_font import bitmap_font
from adafruit_display_text import bitmap_label, label
from air_quality_eeprom_logger import AirQualityEEPROMLogger, AirQuality
from air_quality_api import AirQualityAPI

class TaskStatus:
    def __init__(self):
        self.cancelled = False
        # bit 0 = SHT4x ready
        # bit 1 = SCD4x ready
        # bit 2 = SEN5x ready
        self.measurement_started_flags = 0

#Globals
WIFI_SSID = os.getenv("WIFI_SSID")
WIFI_PASSWORD = os.getenv("WIFI_PASSWORD")
air_quality_data = AirQuality(time.time())
log = logging.getLogger('logger')
log.setLevel(logging.INFO)
MIMETypes.configure(
    default_to="text/plain",
    keep_for=[".htm", ".ico"]
)
pool = socketpool.SocketPool(wifi.radio)
server = Server(pool, "/static", debug=False)

def scan_i2c(i2c):
    while not i2c.try_lock():  pass
    values = [hex(device_address) for device_address in i2c.scan()]
    i2c.unlock()
    return values

#OLED = 0x3c
def create_display_device(i2c):
    log.info("SD1306: Creating 128x32 display device")
    from i2cdisplaybus import I2CDisplayBus
    import adafruit_displayio_ssd1306
    display_bus = I2CDisplayBus(i2c, device_address=0x3c)
    display = adafruit_displayio_ssd1306.SSD1306(display_bus, width=128, height=32, auto_refresh=False)
    log.info("SD1306: Display device created")
    return display

#SEN54 = 0x69
def create_sen5x_device(i2c):
    log.info("SEN5x: Creating device")
    from circuitpython_sensirion_i2c_sen5x import Sen5xI2cDevice
    from circuitpython_sensirion_i2c_driver import I2cTransceiver,I2cConnection
    transceiver = I2cTransceiver(i2c, 0x69)
    sen5x = Sen5xI2cDevice(I2cConnection(transceiver))
    log.info("SEN5x: Device created")
    log.debug("SEN5x: Version: %s", sen5x.get_version())
    log.debug("SEN5x: Product Name: %s", sen5x.get_product_name())
    log.debug("SEN5x: Serial Number: %s", sen5x.get_serial_number())
    log.debug("SEN5x: Fan cleaning interval: %s", sen5x.get_fan_auto_cleaning_interval())
    return sen5x

#SHT45 = 0x44
def create_sht4x_device(i2c):
    log.info("SHT4x: Creating device")
    import adafruit_sht4x
    sht4x = adafruit_sht4x.SHT4x(i2c)
    log.info("SHT4x: Device created")
    sht4x.mode = adafruit_sht4x.Mode.NOHEAT_HIGHPRECISION
    log.debug("SHT4x: Serial number: %s", hex(sht4x.serial_number))
    log.debug("SHT4x: Current mode is: %s", adafruit_sht4x.Mode.string[sht4x.mode])
    return sht4x
    
#SCD40 = 0x62 (0x61 on pihut tutorial?)
def create_scd4x_device(i2c):
    log.info("SCD4x: Creating device")
    import adafruit_scd4x
    scd4x = adafruit_scd4x.SCD4X(i2c)
    log.info("SCD4x: Device created")
    log.debug("SCD4x: Serial number: %s", [hex(i) for i in scd4x.serial_number])
    return scd4x
    
#24LC32 (CAT24C32 internal) EEPROM = 0x50
def create_eeprom_device(i2c):
    log.info("24LC32 (CAT24C32): Creating device")
    import adafruit_24lc32
    eeprom = adafruit_24lc32.EEPROM_I2C(i2c)
    log.info("24LC32 (CAT24C32): Device created")
    return eeprom

async def update_poll_sen5x(sen5x, task_status):
    sen5x.start_measurement()
    log.info("SEN5x: Measurement started.")
    await asyncio.sleep(5)
    task_status.measurement_started_flags |= 0b100
    while not task_status.cancelled:
        log.debug("SEN5x: Waiting for new data...")
        while sen5x.read_data_ready() is False:
            await asyncio.sleep(0.1)
        values = sen5x.read_measured_values()
        air_quality_data.pm1p0 = values.mass_concentration_1p0.physical
        air_quality_data.pm2p5 = values.mass_concentration_2p5.physical
        air_quality_data.pm4p0 = values.mass_concentration_4p0.physical
        air_quality_data.pm10p0 = values.mass_concentration_10p0.physical
        air_quality_data.voc_index = values.voc_index.scaled
        #Optional secondary (less accurate) values
        air_quality_data.sen5x_temperature = values.ambient_temperature.degrees_celsius
        air_quality_data.sen5x_relative_humidity = values.ambient_humidity.percent_rh
        log.debug("SEN5x: air_quality_data updated")
        log.debug("SEN5x: Device Status: %s", sen5x.read_device_status())
        await asyncio.sleep(10)
    sen5x.stop_measurement()
    log.info("SEN5x: Measurement stopped.")

async def update_poll_scd4x(scd4x, task_status):
    scd4x.start_low_periodic_measurement()
    log.info("SCD4x: Measurement started.")
    await asyncio.sleep(5)
    task_status.measurement_started_flags |= 0b010
    while not task_status.cancelled:
        log.debug("SCD4x: Waiting for new data...")
        while scd4x.data_ready is False:
            await asyncio.sleep(0.1)
        air_quality_data.CO2 = scd4x.CO2
        #Optional secondary (less accurate) values
        air_quality_data.scd4x_temperature = scd4x.temperature
        air_quality_data.scd4x_relative_humidity = scd4x.relative_humidity
        log.debug("SCD4x: air_quality_data updated")
        await asyncio.sleep(30)
    scd4x.stop_periodic_measurement()
    log.info("SCD4x: Measurement stopped.")

async def update_poll_sht4x(sht4x, task_status):
    log.info("SHT4x: Measurement started.")
    await asyncio.sleep(5)
    task_status.measurement_started_flags |= 0b001
    while not task_status.cancelled:
        log.debug("SHT4x: Waiting for new data...")
        air_quality_data.temperature, air_quality_data.relative_humidity = sht4x.measurements
        log.debug("SHT4x: air_quality_data updated")
        await asyncio.sleep(10)
    log.info("SHT4x: Measurement stopped.")
    
async def update_air_quality_log(air_quality_logger, log_period_ns, task_status):
    while not task_status.measurement_started_flags & 0b111:
        await asyncio.sleep(0.1)
    print("Log starting")
    previous_log_time = current_log_time = time.monotonic_ns()
    while not task_status.cancelled:
        current_log_time = time.monotonic_ns()
        log_time_difference = current_log_time - previous_log_time
        if log_time_difference >= log_period_ns:
            previous_log_time = current_log_time
            air_quality_data.timestamp = time.time()
            air_quality_logger.log_air_quality(air_quality_data)
            gc.collect()
        await asyncio.sleep(2.5)
    
async def udpate_display(display, air_quality_label, task_status):
    format_string = " CO2:%4dppm   VOC:%5.1f%%\nTEMP:%5.1f*C    RH:%5.1f%%\n PM1:%5.1f   PM2.5:%5.1f\n PM4:%5.1f  PM10.0:%5.1f"
    while not task_status.cancelled:
        air_quality_label.text = format_string % (
            air_quality_data.CO2,
            air_quality_data.voc_index,
            air_quality_data.temperature,
            air_quality_data.relative_humidity,
            air_quality_data.pm1p0,
            air_quality_data.pm2p5,
            air_quality_data.pm4p0,
            air_quality_data.pm10p0)
        display.refresh()
        log.debug("Display: Refreshed")
        gc.collect()
        await asyncio.sleep(5)

async def handle_http_requests(task_status, air_quality_api):
    while not task_status.cancelled:
        try:
            pool_result = server.poll()
            if pool_result == REQUEST_HANDLED_RESPONSE_SENT:
                log.debug("HTTP: Request handled")
                gc.collect()
            if air_quality_api.pending_writes:
                air_quality_api.flush_writes()
            await asyncio.sleep(0.02)
        except MemoryError as error:
            gc.collect()
            log.error("HTTP MemoryError (recovered via gc.collect): %s", error)
            await asyncio.sleep(0.1)
        except OSError as error:
            log.error(error)
            await asyncio.sleep(0.1)
    server.stop()

async def monitor_wifi_connection(task_status):
    disconnected_checks = 0
    while not task_status.cancelled:
        if not wifi.radio.connected or wifi.radio.ipv4_address is None:
            disconnected_checks += 1
            if disconnected_checks >= 2:
                log.warning("WiFi still down after 30s. Reconnecting...")
                try:
                    if disconnected_checks >= 5:
                        log.warning("Resetting WiFi radio...")
                        wifi.radio.enabled = False
                        await asyncio.sleep(1)
                        wifi.radio.enabled = True
                        await asyncio.sleep(1)
                    wifi.radio.connect(WIFI_SSID, WIFI_PASSWORD)
                    disconnected_checks = 0
                    log.info("WiFi reconnected: %s", wifi.radio.ipv4_address)
                except Exception as e:
                    log.error("WiFi reconnect failed: %s", e)
        else:
            disconnected_checks = 0
        await asyncio.sleep(15)
        
@server.route("/")
def base(request: Request):
    return FileResponse(request, "index.htm")

@server.route("/metrics")
def metrics_route(request: Request):
    gc.collect()
    metrics = f"""
# HELP air_quality_co2_ppm Concentration of CO2 (ppm)
# TYPE air_quality_co2_ppm gauge
air_quality_co2_ppm {air_quality_data.CO2}
# HELP air_quality_voc_index The current VOC index
# TYPE air_quality_voc_index gauge
air_quality_voc_index {air_quality_data.voc_index}
# HELP air_quality_temperature_celsius Temperature (degrees celsius)
# TYPE air_quality_temperature_celsius gauge
air_quality_temperature_celsius{{sensor_id="sht4x"}} {air_quality_data.temperature}
air_quality_temperature_celsius{{sensor_id="scd4x"}} {air_quality_data.scd4x_temperature}
air_quality_temperature_celsius{{sensor_id="sen5x"}} {air_quality_data.sen5x_temperature}
# HELP air_quality_relative_humidity_percentage The relative humidity (percent)
# TYPE air_quality_relative_humidity_percentage gauge
air_quality_relative_humidity_percentage{{sensor_id="sht4x"}} {air_quality_data.relative_humidity}
air_quality_relative_humidity_percentage{{sensor_id="scd4x"}} {air_quality_data.scd4x_relative_humidity}
air_quality_relative_humidity_percentage{{sensor_id="sen5x"}} {air_quality_data.sen5x_relative_humidity}
# HELP air_quality_pm1p0_microgram_per_cubic_meter The concentration of PM1.0 (µg/m³)
# TYPE air_quality_pm1p0_microgram_per_cubic_meter gauge
air_quality_pm1p0_microgram_per_cubic_meter {air_quality_data.pm1p0}
# HELP air_quality_pm2p5_microgram_per_cubic_meter The concentration of PM2.5 (µg/m³)
# TYPE air_quality_pm2p5_microgram_per_cubic_meter gauge
air_quality_pm2p5_microgram_per_cubic_meter {air_quality_data.pm2p5}
# HELP air_quality_pm4p0_microgram_per_cubic_meter The concentration of PM4.0 (µg/m³)
# TYPE air_quality_pm4p0_microgram_per_cubic_meter gauge
air_quality_pm4p0_microgram_per_cubic_meter {air_quality_data.pm4p0}
# HELP air_quality_pm10p0_microgram_per_cubic_meter The concentration of PM10.0 (µg/m³)
# TYPE air_quality_pm10p0_microgram_per_cubic_meter gauge
air_quality_pm10p0_microgram_per_cubic_meter {air_quality_data.pm10p0}
"""
    return Response(
        request,
        metrics,
        headers=Headers({
            "Content-Type": "text/plain; version=0.0.4; charset=utf-8",
            "Connection": "close"
        }))

# TODO: Task to periodically check for WiFi connection
# TODO: Task to update time from NTP server
async def main():
    if not wifi.radio.connected:
        log.info("Connecting to: %s", WIFI_SSID)
        wifi.radio.connect(WIFI_SSID, WIFI_PASSWORD)
    log.info("WiFi connected: %s (%s)", wifi.radio.connected, wifi.radio.ipv4_address)
    server.start(str(wifi.radio.ipv4_address), 80)
    
    displayio.release_displays()
    i2c = busio.I2C(scl=board.GP17, sda=board.GP16, frequency=100000)
    log.debug("I2C addresses found: %s", scan_i2c(i2c))

    display = create_display_device(i2c)
    display.rotation=180
    splash = displayio.Group()
    display.root_group = splash
    text = "\nInitializing..."
    SMALL_FONT = bitmap_font.load_font("fonts/spleen-5x8.bdf")
    air_quality_label = bitmap_label.Label(
        SMALL_FONT,
        text=text,
        anchor_point=(0.0,0.0),
        anchored_position=(0,0),
        line_spacing=1,
        scale=1)
    splash.append(air_quality_label)
    display.refresh()
    
    air_quality_logger = AirQualityEEPROMLogger(create_eeprom_device(i2c), log)
    sht4x = create_sht4x_device(i2c)
    scd4x = create_scd4x_device(i2c)
    sen5x = create_sen5x_device(i2c)
    
    air_quality_api = AirQualityAPI(server, display, sht4x, scd4x, sen5x, air_quality_logger, log)
    air_quality_api.setup_routes()
    
    sen5x.device_reset()
    # TODO: Check time difference between most recent log (or compare last boot time to NTP time) to decide to clean or not?
    if False:
        air_quality_label.text = "\nCleaning fan..."
        display.refresh()
        sen5x.start_fan_cleaning()
        time.sleep(6)
    
    log_period_ns = 5 * 60 * 1000000000 #5 minute to nano seconds
    task_status = TaskStatus()
    sen5x_update_task = asyncio.create_task(
        update_poll_sen5x(sen5x, task_status))
    scd4x_update_task = asyncio.create_task(
        update_poll_scd4x(scd4x, task_status))
    sht4x_update_task = asyncio.create_task(
        update_poll_sht4x(sht4x, task_status))
    update_air_quality_log_task = asyncio.create_task(
        update_air_quality_log(air_quality_logger, log_period_ns, task_status))
    update_display_task = asyncio.create_task(
        udpate_display(display, air_quality_label, task_status))
    handle_http_requests_task = asyncio.create_task(handle_http_requests(task_status, air_quality_api))
    wifi_monitor_task = asyncio.create_task(monitor_wifi_connection(task_status))
    
    # Task will run forever
    await asyncio.gather(
        sen5x_update_task,
        scd4x_update_task,
        sht4x_update_task,
        update_air_quality_log_task,
        update_display_task,
        handle_http_requests_task,
        wifi_monitor_task)
    
    air_quality_logs = air_quality_logger.read_ordered_logs()
    for air_quality_log in air_quality_logs:
        log.info(air_quality_log)

if __name__ == "__main__":
    asyncio.run(main())