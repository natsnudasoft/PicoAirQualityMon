# air_quality_api.py
import os
import supervisor
import time
import storage
import gc
import wifi
import microcontroller
import json
from adafruit_httpserver import (
    REQUEST_HANDLED_RESPONSE_SENT,
    MIMETypes,
    Headers,
    FileResponse,
    Response,
    JSONResponse,
    ChunkedResponse,
    Request,
    Server,
    GET,
    POST
)

global_co2_ppm = 425

class AirQualityAPI:
    def __init__(self, server, display, sht4x, scd4x, sen5x, eeprom_logger, log):
        self._server = server
        self._display = display
        self._sht4x = sht4x
        self._scd4x = scd4x
        self._sen5x = sen5x
        self._eeprom_logger = eeprom_logger
        self.__log = log
        self.pending_writes = []
        self.last_write_error = None

    def flush_writes(self):
        while self.pending_writes:
            filepath, data = self.pending_writes.pop(0)
            try:
                parts = filepath.split("/")
                if len(parts) > 1:
                    current_dir = ""
                    for folder in parts[:-1]:
                        current_dir += f"/{folder}"
                        try:
                            os.mkdir(current_dir)
                        except OSError:
                            pass
                try:
                    os.remove(f"/{filepath}")
                except OSError:
                    pass
                with open(f"/{filepath}", "wb") as f:
                    f.write(data)
                self.__log.info("Updated file: %s", filepath)
            except Exception as e:
                self.last_write_error = f"{filepath}: {e}"
                self.__log.error("Write failed for %s: %s", filepath, e)
            finally:
                gc.collect()
                
    def setup_routes(self):
        # system_update
        @self._server.route("/api/v1/system/update", [POST])
        def system_update(request: Request):
            expected_token = os.getenv("API_UPDATE_PASSWORD")
            auth_token = request.headers.get("X-Update-Token")
            if not expected_token or auth_token != expected_token:
                return JSONResponse(request, {"status": "error", "message": "Unauthorized"}, status=401, headers=Headers({"Connection": "close"}))

            filepath = request.headers.get("X-Filename")
            if not filepath or ".." in filepath or filepath.startswith("/"):
                return JSONResponse(request, {"status": "error", "message": "Invalid filename"}, status=400, headers=Headers({"Connection": "close"}))

            self.last_write_error = None
            self.pending_writes.append((filepath, bytes(request.body)))
            return JSONResponse(request, {"status": "queued", "file": filepath}, headers=Headers({"Connection": "close"}))

        # system_update_status
        @self._server.route("/api/v1/system/update_status", [GET])
        def system_update_status(request: Request):
            return JSONResponse(
                request,
                {
                    "status": "success",
                    "pending_writes": len(self.pending_writes),
                    "last_write_error": self.last_write_error,
                },
                headers=Headers({"Connection": "close"}),
            )

        # system_reboot
        @self._server.route("/api/v1/system/reboot", [POST])
        def system_reboot(request: Request):
            expected_token = os.getenv("API_UPDATE_PASSWORD")
            auth_token = request.headers.get("X-Update-Token")
            if not expected_token or auth_token != expected_token:
                return JSONResponse(request, {"status": "error", "message": "Unauthorized"}, status=401, headers=Headers({"Connection": "close"}))

            self.__log.info("Rebooting device via API...")
            supervisor.reload()
            return JSONResponse(request, {"status": "reloading"}, headers=Headers({"Connection": "close"}))
        
        # system_status
        @self._server.route("/api/v1/system/status", [GET])
        def system_status(request: Request):
            ota_writable = not storage.getmount("/").readonly

            scd4x_altitude = None
            scd4x_asc = None
            try:
                self._scd4x.stop_periodic_measurement()
                time.sleep(0.5)
                scd4x_altitude = self._scd4x.altitude
                scd4x_asc = self._scd4x.self_calibration_enabled
            except Exception as e:
                self.__log.error("Status SCD4x read failed: %s", e)
            finally:
                self._scd4x.start_low_periodic_measurement()

            sen5x_status = None
            sen5x_cleaning_interval = None
            try:
                sen5x_status = self._sen5x.read_device_status().__dict__
                sen5x_cleaning_interval = self._sen5x.get_fan_auto_cleaning_interval()
            except Exception as e:
                self.__log.error("Status SEN5x read failed: %s", e)

            display_awake = getattr(self._display, "is_awake", None)

            rssi = None
            try:
                if wifi.radio.ap_info:
                    rssi = wifi.radio.ap_info.rssi
            except Exception:
                pass

            gc.collect()
            free_ram = gc.mem_free()
            used_ram = gc.mem_alloc()
            payload = {
                "status": "success",
                "ota_writable": ota_writable,
                "mode": "wifi_ota" if ota_writable else "usb_drive",
                "autoreload": supervisor.runtime.autoreload,
                "system": {
                    "circuitpython_version": os.uname().release,
                    "uptime_seconds": int(time.monotonic()),
                    "used_ram_bytes": used_ram,
                    "free_ram_bytes": free_ram,
                    "used_ram_kib": round(used_ram / 1024, 1),
                    "free_ram_kib": round(free_ram / 1024, 1),
                    "cpu_temp_celsius": round(microcontroller.cpu.temperature, 1),
                },
                "network": {
                    "wifi_connected": wifi.radio.connected,
                    "ip_address": str(wifi.radio.ipv4_address) if wifi.radio.ipv4_address else None,
                    "rssi_dbm": rssi,
                },
                "display": {
                    "is_awake": display_awake,
                },
                "scd4x": {
                    "altitude": scd4x_altitude,
                    "self_calibration_enabled": scd4x_asc,
                    "calibration_target_co2_ppm": global_co2_ppm,
                },
                "sen5x": {
                    "device_status": sen5x_status,
                    "fan_auto_cleaning_interval_seconds": sen5x_cleaning_interval,
                },
            }
            return JSONResponse(request, payload, headers=Headers({"Connection": "close"}))
        
        # eeprom_logs
        @self._server.route("/api/v1/logs", [GET])
        def eeprom_logs(request: Request):
            try:
                gc.collect()
                total_count = self._eeprom_logger._current_log_count
                start_index = self._eeprom_logger._log_start_index
                limit_param = request.query_params.get("limit") if hasattr(request, "query_params") and request.query_params else None
                count = min(total_count, max(0, int(limit_param))) if limit_param is not None else total_count

                def body():
                    yield f'{{"status":"success","count":{count},"log_start_index":{start_index},"current_log_count":{total_count},"logs":['
                    for i in range(count):
                        log_idx = total_count - 1 - i
                        entry = self._eeprom_logger.read_air_quality_log(log_idx)
                        prefix = "," if i > 0 else ""
                        yield (
                            f'{prefix}{{"ts":{entry.timestamp},"co2":{entry.CO2},'
                            f'"temp":{round(entry.temperature, 2)},"rh":{round(entry.relative_humidity, 2)},'
                            f'"pm1":{round(entry.pm1p0, 2)},"pm2_5":{round(entry.pm2p5, 2)},'
                            f'"pm4":{round(entry.pm4p0, 2)},"pm10":{round(entry.pm10p0, 2)},'
                            f'"voc":{round(entry.voc_index, 1)}}}'
                        )
                        if i % 15 == 14:
                            gc.collect()
                    yield "]}"
                    gc.collect()

                return ChunkedResponse(
                    request,
                    body,
                    content_type="application/json",
                    headers=Headers({"Connection": "close"}),
                )
            except Exception as e:
                gc.collect()
                self.__log.error("/api/v1/logs failed: %s", e)
                return JSONResponse(request, {"status": "error", "message": str(e)}, status=500, headers=Headers({"Connection": "close"}))
            
        # eeprom_logs_reset
        @self._server.route("/api/v1/logs/reset", [POST])
        def eeprom_logs_reset(request: Request):
            expected_token = os.getenv("API_UPDATE_PASSWORD")
            auth_token = request.headers.get("X-Update-Token")
            if not expected_token or auth_token != expected_token:
                return JSONResponse(request, {"status": "error", "message": "Unauthorized"}, status=401, headers=Headers({"Connection": "close"}))

            try:
                self._eeprom_logger.reset_logs()
                self.__log.info("EEPROM logs cleared via API.")
                return JSONResponse(request, {"status": "success"}, headers=Headers({"Connection": "close"}))
            except Exception as e:
                self.__log.error("/api/v1/logs/reset failed: %s", e)
                return JSONResponse(request, {"status": "error", "message": str(e)}, status=500, headers=Headers({"Connection": "close"}))

        #display_sleep
        @self._server.route("/api/v1/display/sleep")
        def display_sleep(request: Request):
            self._display.sleep()
            return JSONResponse(request, {"status" : "success"}, headers=Headers({"Connection": "close"}))
            
        #display_wake
        @self._server.route("/api/v1/display/wake")
        def display_wake(request: Request):
            self._display.wake()
            return JSONResponse(request, {"status" : "success"}, headers=Headers({"Connection": "close"}))
            
        #scd4x_force_calibration
        @self._server.route("/api/v1/scd4x/force_calibration")
        def scd4x_force_calibration(request: Request):
            status = "success"
            correction = 0
            try:
                self._scd4x.stop_periodic_measurement()
                time.sleep(0.5)
                correction = self._scd4x.force_calibration(global_co2_ppm)
            except:
                self.__log.error("/api/v1/scd4x/force_calibration")
                status = "error"
            finally:
                self._scd4x.start_low_periodic_measurement()
            return JSONResponse(request, {"status" : status, "global_co2_ppm" : global_co2_ppm, "correction" : correction}, headers=Headers({"Connection": "close"}))
        
        #scd4x_ambient_pressure
        @self._server.route("/api/v1/scd4x/ambient_pressure", [POST])
        def scd4x_ambient_pressure(request: Request):
            status = "success"
            try:
                if (request.method == POST):
                    new_value = request.json()["ambient_pressure"]
                    self._scd4x.set_ambient_pressure(int(new_value))
            except:
                self.__log.error("/api/v1/scd4x/ambient_pressure")
                status = "error"
            return JSONResponse(request, {"status" : status}, headers=Headers({"Connection": "close"}))
        
        #scd4x_altitude
        @self._server.route("/api/v1/scd4x/altitude", [GET, POST])
        def scd4x_altitude(request: Request):
            status = "success"
            altitude = None
            try:
                self._scd4x.stop_periodic_measurement()
                time.sleep(0.5)
                if (request.method == POST):
                    new_value = request.json()["altitude"]
                    self._scd4x.altitude = int(new_value)
                    self._scd4x.persist_settings()
                altitude = self._scd4x.altitude
            except:
                self.__log.error("/api/v1/scd4x/altitude")
                status = "error"
            finally:
                self._scd4x.start_low_periodic_measurement()
            return JSONResponse(request, {
                "status" : status,
                "altitude" : altitude}, headers=Headers({"Connection": "close"}))
        
        #scd4x_self_calibration_enabled
        @self._server.route("/api/v1/scd4x/self_calibration_enabled", [GET, POST])
        def scd4x_self_calibration_enabled(request: Request):
            status = "success"
            self_calibration_enabled = None
            try:
                self._scd4x.stop_periodic_measurement()
                if (request.method == POST):
                    new_value = request.json()["self_calibration_enabled"]
                    self._scd4x.self_calibration_enabled = True if new_value == "True" or new_value == "true" else False
                    self._scd4x.persist_settings()
                self_calibration_enabled = self._scd4x.self_calibration_enabled
            except:
                self.__log.error("/api/v1/scd4x/self_calibration_enabled")
                status = "error"
            finally:
                self._scd4x.start_low_periodic_measurement()
            return JSONResponse(request, {
                "status" : status,
                "self_calibration_enabled" : self_calibration_enabled}, headers=Headers({"Connection": "close"}))
        
        #sen5x_read_device_status
        @self._server.route("/api/v1/sen5x/read_device_status", [GET])
        def sen5x_read_device_status(request: Request):
            device_status_dict = self._sen5x.read_device_status().__dict__
            return JSONResponse(request, device_status_dict, headers=Headers({"Connection": "close"}))
