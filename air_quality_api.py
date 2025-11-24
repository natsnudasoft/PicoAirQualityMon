# air_quality_api.py
import time
from adafruit_httpserver import (
    REQUEST_HANDLED_RESPONSE_SENT,
    MIMETypes,
    Headers,
    FileResponse,
    Response,
    JSONResponse,
    Request,
    Server,
    GET,
    POST
)

global_co2_ppm = 425

class AirQualityAPI:
    def __init__(self, server, display, sht4x, scd4x, sen5x, log):
        self._server = server
        self._display = display
        self._sht4x = sht4x
        self._scd4x = scd4x
        self._sen5x = sen5x
        self.__log = log
        
    def setup_routes(self):
        #display_sleep
        @self._server.route("/api/v1/display/sleep")
        def display_sleep(request: Request):
            self._display.sleep()
            return JSONResponse(request, {"status" : "success"})
            
        #display_wake
        @self._server.route("/api/v1/display/wake")
        def display_wake(request: Request):
            self._display.wake()
            return JSONResponse(request, {"status" : "success"})
            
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
            return JSONResponse(request, {"status" : status, "global_co2_ppm" : global_co2_ppm, "correction" : correction})
        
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
            return JSONResponse(request, {"status" : status})
        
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
                "altitude" : altitude})
        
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
                "self_calibration_enabled" : self_calibration_enabled})
        
        #sen5x_read_device_status
        @self._server.route("/api/v1/sen5x/read_device_status", [GET])
        def sen5x_read_device_status(request: Request):
            device_status_dict = self._sen5x.read_device_status().__dict__
            return JSONResponse(request, device_status_dict)