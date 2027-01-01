# PicoAirQualityMon

CircuitPython air quality monitor running on a **Raspberry Pi Pico 2 W** (RP2350) with an OLED display, EEPROM logging, a Prometheus `/metrics` endpoint, a live web dashboard, and Wi-Fi Over-The-Air (OTA) project deployment.

## Hardware & I2C Devices

All sensors and peripherals share `busio.I2C(scl=board.GP17, sda=board.GP16, frequency=100000)`:

| Device | I2C Address | Purpose |
| :--- | :--- | :--- |
| **SSD1306 (128x32 OLED)** | `0x3C` | Local live display (`CO2`, `VOC`, `Temp`, `RH`, `PM1/2.5/4/10`) |
| **SHT45 (SHT4x)** | `0x44` | Primary high-precision temperature & relative humidity |
| **24LC32 / CAT24C32 EEPROM** | `0x50` | Circular non-volatile log storage (up to 107 records, 38 bytes each) |
| **SCD40 (SCD4x)** | `0x62` | CO₂ concentration (ppm), altitude compensation & ASC |
| **SEN54 (SEN5x)** | `0x69` | Particulate matter (`PM1.0`, `PM2.5`, `PM4.0`, `PM10.0`) & VOC index |
| **SPDT Mode Switch** | `GP15` -> `GND` | Selects **Wi-Fi OTA Mode** (`GP15` open/HIGH) vs. **USB Drive Mode** (`GP15` to GND/LOW) |

---

## Configuration (`settings.toml`)

Create a `settings.toml` file in the project root (and copy it to the root of `CIRCUITPY`).

```toml
WIFI_SSID = "your-wifi-ssid"
WIFI_PASSWORD = "your-wifi-password"
API_UPDATE_PASSWORD = "choose-a-strong-ota-token"
PICO_IP = "your-pico-ip-address"
CIRCUITPYTHON_VERSION = "11.0.1"
```

---

## Initial Setup (Fresh Pico via USB)

1. **Install CircuitPython 11.x** onto your Raspberry Pi Pico 2 W (or compatible CircuitPython Wi-Fi board) so it mounts as `CIRCUITPY`.
2. **Switch Thonny to Local Python 3** (click the interpreter selector in the bottom-right corner of Thonny and choose **Local Python 3**—do *not* run `pip` or `deploy.py` on the CircuitPython interpreter).
3. **Install `circup`** in your local Python environment (via Thonny's system shell or terminal):
   ```bash
   pip install circup
   ```
4. **Build the local `./lib` folder** (while still in **Local Python 3**, run `deploy.py` or press **F5** on `deploy.py` in Thonny):
   ```bash
   python deploy.py --lib-only
   ```
5. **Set the SPDT switch to USB Drive Mode** (`GP15` connected to `GND`) and power-cycle/reset the Pico so `CIRCUITPY` is writable from your PC.
6. **Copy the project files onto `CIRCUITPY`** (via your file manager, or in Thonny by switching the bottom-right interpreter to **CircuitPython (generic)** and uploading from **View -> Files**):
   * `lib/`
   * `boot.py`
   * `code.py`
   * `air_quality_api.py`
   * `air_quality_eeprom_logger.py`
   * `static/`
   * `fonts/`
   * `settings.toml`
7. **Switch to Wi-Fi OTA Mode** (set the SPDT switch so `GP15` is floating/HIGH) and power-cycle the Pico.

---

## Deploying Updates & Running Tests (`deploy.py`)

> **Thonny Interpreter Note:** Always make sure Thonny's bottom-right interpreter is set to **Local Python 3** before running `deploy.py` or local unit tests. Only switch to **CircuitPython (generic)** when viewing the Pico's live serial console or copying `./lib` over USB.

`deploy.py` runs the local unit test suite (`tests/`), validates Python syntax, updates `./lib` if `requirements.txt`, `vendor_lib/`, or `CIRCUITPYTHON_VERSION` changed, and uploads only modified project files over Wi-Fi using SHA-256 hash tracking (`.deploy_state.json`).

* **Standard Wi-Fi OTA deploy (runs tests, then uploads modified project files):**
  ```bash
  python deploy.py
  ```
* **Force re-build `./lib` and re-upload all project files:**
  ```bash
  python deploy.py --force
  ```
* **Build `./lib` locally without connecting to the Pico:**
  ```bash
  python deploy.py --lib-only
  ```
* **Run local unit tests standalone (in Local Python 3):**
  ```bash
  python -m unittest discover -s tests -v
  ```

> **Note on Library Updates:** If `requirements.txt`, `vendor_lib/`, or `CIRCUITPYTHON_VERSION` changes, `deploy.py` updates your local `./lib` folder automatically. Copy `./lib` to `CIRCUITPY/lib` in **USB Drive Mode** (`GP15` -> `GND`), then switch back to Wi-Fi OTA mode. If the Pico is offline or in USB Drive Mode when running `python deploy.py`, it automatically falls back to `--lib-only` mode and saves local state.

---

## Web Dashboard (`static/index.htm`)

Opening `http://<PICO_IP>/` in a browser serves a self-contained dashboard with zero external dependencies:

* **Live Telemetry Cards (polled every 10s from `/metrics`):** Displays real-time **CO₂**, **VOC Index** (with a `100` baseline reference line and qualitative air-quality status), **Temperature**, **Humidity**, and **PM2.5**.
* **System Health Bar (polled every 5s from `/api/v1/system/status`):** Displays free/used heap (`KiB` and bytes), RP2350 CPU temperature, Wi-Fi RSSI, and uptime.
* **EEPROM History & Sparklines (polled every 60s from `/api/v1/logs`):** Plots historical trend sparklines, lists all stored records in reverse-chronological order with local date/time/timezone formatting, and includes a token-protected **Reset Logs** button.

---

## HTTP & API Endpoints

| Method | Path | Auth | Description |
| :--- | :--- | :--- | :--- |
| `GET` | `/` | None | Serves `static/index.htm` |
| `GET` | `/metrics` | None | Prometheus text-format metrics (`CO2`, `VOC`, `Temp`, `RH`, `PM`) |
| `GET` | `/api/v1/logs` | None | Streams ordered EEPROM log entries via chunked JSON (supports `?limit=N`) |
| `POST` | `/api/v1/logs/reset` | `X-Update-Token` | Clears all stored EEPROM logs |
| `GET` | `/api/v1/system/status` | None | Filesystem mode, uptime, free/used RAM (`KiB`/bytes), CPU temp, Wi-Fi RSSI, sensor config |
| `POST` | `/api/v1/system/update` | `X-Update-Token` | Queues a file (`X-Filename`) for deferred flash write |
| `GET` | `/api/v1/system/update_status` | None | Reports `pending_writes` queue depth and `last_write_error` |
| `POST` | `/api/v1/system/reboot` | `X-Update-Token` | Triggers `supervisor.reload()` |
| `GET` | `/api/v1/display/sleep` | None | Puts the OLED display to sleep |
| `GET` | `/api/v1/display/wake` | None | Wakes the OLED display |
| `GET` | `/api/v1/scd4x/force_calibration` | None | Runs forced CO₂ recalibration (`425 ppm`) |
| `POST` | `/api/v1/scd4x/ambient_pressure` | None | Sets ambient pressure (`{"ambient_pressure": hPa}`) |
| `GET`/`POST` | `/api/v1/scd4x/altitude` | None | Gets or persists sensor altitude (`{"altitude": meters}`) |
| `GET`/`POST` | `/api/v1/scd4x/self_calibration_enabled` | None | Gets or persists SCD4x automatic self-calibration |
| `GET` | `/api/v1/sen5x/read_device_status` | None | Returns SEN5x device status flags |

---

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file for details.