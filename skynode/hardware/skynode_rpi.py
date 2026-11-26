#!/usr/bin/env python3
"""
SkyNode en Raspberry Pi 4
=========================
Lee los sensores de la estacion y publica la telemetria por MQTT con el contrato de
SkySense (docs/CONTRATOS_MQTT.md), para que la pagina web alojada en la misma Raspberry
la muestre.

Sensores:
  - DHT11  (temperatura y humedad)  -> GPIO4, leido con el driver del kernel (dtoverlay=dht11)
  - BMP280 (presion y temperatura)  -> I2C-1 (GPIO2 SDA / GPIO3 SCL), direccion 0x76 o 0x77
  - A7     (GPS, opcional, sin SIM) -> UART /dev/serial0 (GPIO14 TXD / GPIO15 RXD) a 19200

Topics publicados (QoS 1):
  {raiz}/{estacion}/telemetry  cada 10 s
  {raiz}/{estacion}/health     cada 60 s
  {raiz}/{estacion}/events     arranque, fallas de sensor, GPS con/sin fix

Configuracion por variables de entorno (o argumentos, ver --help):
  MQTT_HOST, MQTT_PORT, MQTT_USERNAME, MQTT_PASSWORD, MQTT_TOPIC_ROOT, STATION_ID,
  SKYNODE_SERIAL, SKYNODE_BAUDIOS, SKYNODE_INTERVALO, SKYNODE_INTERVALO_HEALTH

Prueba sin broker:  python3 skynode_rpi.py --sin-mqtt
"""
import argparse
import json
import logging
import os
import signal
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

try:
    from smbus2 import SMBus
except ImportError:
    SMBus = None
try:
    import serial
except ImportError:
    serial = None
try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None

VERSION = "skynode-rpi-1.0"
M_A_FT = 3.28084
log = logging.getLogger("skynode")


# ------------------------------------------------------------------ utilidades
def ahora_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def redondear(valor, decimales):
    return None if valor is None else round(valor, decimales)


def altitud_presion_m(p_hpa: float) -> float:
    """Altitud de presion (atmosfera estandar ISA)."""
    return 44307.69 * (1.0 - (p_hpa / 1013.25) ** 0.190284)


def altitud_densidad_m(t_c: float, p_hpa: float, hr: float) -> float:
    """Altitud de densidad considerando temperatura, presion y humedad."""
    es = 6.1078 * 10 ** (7.5 * t_c / (t_c + 237.3))       # presion de saturacion [hPa]
    e = (hr / 100.0) * es                                  # presion de vapor [hPa]
    T = t_c + 273.15
    rho = (p_hpa - e) * 100.0 / (287.058 * T) + e * 100.0 / (461.495 * T)
    return 44330.77 * (1.0 - (rho / 1.225) ** 0.234969)


def cargar_env(ruta: str) -> None:
    """Carga un archivo .env (CLAVE=valor) sin pisar variables ya definidas."""
    if not Path(ruta).is_file():
        print(f"AVISO: no existe el archivo de configuracion {ruta}; se usan valores por defecto")
        return
    for linea in Path(ruta).read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if linea and not linea.startswith("#") and "=" in linea:
            k, v = linea.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


# ------------------------------------------------------------------ DHT11
class DHT11:
    """Lee el DHT11 a traves del driver del kernel (dtoverlay=dht11,gpiopin=4)."""

    BASE = Path("/sys/bus/iio/devices")

    def __init__(self):
        self.dir = self._buscar()
        if self.dir is None:
            log.warning("DHT11 no encontrado. Revisa 'dtoverlay=dht11,gpiopin=4' en config.txt y reinicia.")

    def _buscar(self):
        if not self.BASE.exists():
            return None
        for d in sorted(self.BASE.glob("iio:device*")):
            try:
                if (d / "name").read_text().strip().startswith("dht11"):
                    return d
            except OSError:
                continue
        return None

    def leer(self, intentos: int = 3):
        """Devuelve (temperatura_c, humedad_pct) o (None, None)."""
        if self.dir is None:
            self.dir = self._buscar()
            if self.dir is None:
                return None, None
        for _ in range(intentos):
            try:
                t = int((self.dir / "in_temp_input").read_text()) / 1000.0
                h = int((self.dir / "in_humidityrelative_input").read_text()) / 1000.0
                return t, h
            except (OSError, ValueError):
                time.sleep(2.1)   # el DHT11 falla a veces; necesita ~2 s entre lecturas
        return None, None


# ------------------------------------------------------------------ BMP280
class BMP280:
    """BMP280 por I2C con la compensacion del datasheet de Bosch (tambien acepta BME280)."""

    def __init__(self, bus: int = 1, direcciones=(0x76, 0x77)):
        if SMBus is None:
            raise RuntimeError("Falta la libreria smbus2 (pip install smbus2)")
        self.bus = SMBus(bus)
        self.addr = None
        for a in direcciones:
            try:
                if self.bus.read_byte_data(a, 0xD0) in (0x58, 0x60):
                    self.addr = a
                    break
            except OSError:
                continue
        if self.addr is None:
            raise RuntimeError("BMP280 no encontrado en I2C 0x76/0x77 (revisa con: i2cdetect -y 1)")
        self.bus.write_byte_data(self.addr, 0xE0, 0xB6)       # reset
        time.sleep(0.05)
        self.cargar_calibracion(self.bus.read_i2c_block_data(self.addr, 0x88, 24))
        self.bus.write_byte_data(self.addr, 0xF5, (0b100 << 5) | (0b100 << 2))          # standby 500 ms, filtro x16
        self.bus.write_byte_data(self.addr, 0xF4, (0b010 << 5) | (0b101 << 2) | 0b11)   # T x2, P x16, modo normal
        time.sleep(0.1)
        log.info("BMP280 encontrado en 0x%02X", self.addr)

    def cargar_calibracion(self, cal):
        def u16(i):
            return cal[i] | (cal[i + 1] << 8)

        def s16(i):
            v = u16(i)
            return v - 65536 if v > 32767 else v

        self.T1, self.T2, self.T3 = u16(0), s16(2), s16(4)
        self.P1 = u16(6)
        self.P2, self.P3, self.P4, self.P5 = s16(8), s16(10), s16(12), s16(14)
        self.P6, self.P7, self.P8, self.P9 = s16(16), s16(18), s16(20), s16(22)

    def compensar(self, adc_t: int, adc_p: int):
        """Formulas en punto flotante del datasheet BMP280 (seccion 8.1)."""
        v1 = (adc_t / 16384.0 - self.T1 / 1024.0) * self.T2
        v2 = ((adc_t / 131072.0 - self.T1 / 8192.0) ** 2) * self.T3
        t_fine = v1 + v2
        temperatura = t_fine / 5120.0

        v1 = t_fine / 2.0 - 64000.0
        v2 = v1 * v1 * self.P6 / 32768.0
        v2 = v2 + v1 * self.P5 * 2.0
        v2 = v2 / 4.0 + self.P4 * 65536.0
        v1 = (self.P3 * v1 * v1 / 524288.0 + self.P2 * v1) / 524288.0
        v1 = (1.0 + v1 / 32768.0) * self.P1
        if v1 == 0:
            return temperatura, None
        p = 1048576.0 - adc_p
        p = (p - v2 / 4096.0) * 6250.0 / v1
        v1 = self.P9 * p * p / 2147483648.0
        v2 = p * self.P8 / 32768.0
        p = p + (v1 + v2 + self.P7) / 16.0
        return temperatura, p / 100.0           # C, hPa

    def leer(self):
        d = self.bus.read_i2c_block_data(self.addr, 0xF7, 6)
        adc_p = (d[0] << 12) | (d[1] << 4) | (d[2] >> 4)
        adc_t = (d[3] << 12) | (d[4] << 4) | (d[5] >> 4)
        return self.compensar(adc_t, adc_p)


# ------------------------------------------------------------------ GPS del A7
def nmea_a_grados(valor: str, hemisferio: str):
    if not valor or len(valor) < 4:
        return None
    crudo = float(valor)
    grados = int(crudo // 100)
    decimal = grados + (crudo - grados * 100) / 60.0
    return -decimal if hemisferio in ("S", "W") else decimal


def parsear_gga(nmea: str):
    """Devuelve dict con fix, lat, lon, alt, sats de una trama $GxGGA, o None."""
    if "*" in nmea:
        nmea = nmea.split("*", 1)[0]
    c = nmea.split(",")
    if len(c) < 10 or not c[0].endswith("GGA"):
        return None
    calidad = int(c[6]) if c[6].isdigit() else 0
    sats = int(c[7]) if c[7].isdigit() else 0
    datos = {"fix": calidad > 0, "sats": sats, "lat": None, "lon": None, "alt": None}
    if calidad > 0:
        datos["lat"] = nmea_a_grados(c[2], c[3])
        datos["lon"] = nmea_a_grados(c[4], c[5])
        datos["alt"] = float(c[9]) if c[9] else None
    return datos


class GPSA7(threading.Thread):
    """Habla con el A7 por UART: enciende el GPS y lee las tramas NMEA."""

    def __init__(self, puerto: str, baudios: int):
        super().__init__(daemon=True)
        if serial is None:
            raise RuntimeError("Falta la libreria pyserial (pip install pyserial)")
        self.ser = serial.Serial(puerto, baudios, timeout=1)
        self.lock = threading.Lock()
        self.estado = {"fix": False, "sats": 0, "lat": None, "lon": None, "alt": None}
        self.ultima_trama = 0.0
        self.activo = True

    def _enviar(self, comando: str, espera: float):
        self.ser.write((comando + "\r\n").encode("ascii"))
        fin = time.time() + espera
        while time.time() < fin:
            linea = self.ser.readline().decode("ascii", errors="ignore").strip()
            if linea and "$" not in linea:
                log.debug("A7 <- %s : %s", comando, linea)

    def iniciar_gps(self):
        log.info("Iniciando GPS del A7...")
        for _ in range(3):
            self._enviar("AT", 0.5)
        self._enviar("ATE0", 0.5)
        self._enviar("AT+GPS=1", 3.0)
        self._enviar("AT+GPSRD=5", 1.0)
        self.ultima_trama = time.time()

    def run(self):
        self.iniciar_gps()
        while self.activo:
            try:
                linea = self.ser.readline().decode("ascii", errors="ignore").strip()
            except Exception as exc:          # serial.SerialException u otros
                log.warning("Error leyendo el A7: %s", exc)
                time.sleep(2)
                continue
            if linea:
                i = linea.find("$")
                if i >= 0:
                    self.ultima_trama = time.time()
                    datos = parsear_gga(linea[i:])
                    if datos:
                        with self.lock:
                            self.estado = datos
                else:
                    log.debug("A7: %s", linea)
            # Si el A7 deja de mandar tramas 60 s, se reinicia el GPS
            if time.time() - self.ultima_trama > 60:
                log.warning("El A7 no envia tramas hace 60 s, reintentando encender el GPS")
                self.iniciar_gps()

    def leer(self):
        with self.lock:
            return dict(self.estado)


# ------------------------------------------------------------------ estado del sistema
def leer_archivo(ruta: str):
    try:
        return Path(ruta).read_text()
    except OSError:
        return None


def uptime_s():
    txt = leer_archivo("/proc/uptime")
    return int(float(txt.split()[0])) if txt else None


def memoria_pct():
    txt = leer_archivo("/proc/meminfo")
    if not txt:
        return None
    info = {l.split(":")[0]: int(l.split()[1]) for l in txt.splitlines() if len(l.split()) >= 2}
    total, libre = info.get("MemTotal"), info.get("MemAvailable")
    return round(100.0 * (total - libre) / total, 1) if total and libre is not None else None


def temperatura_cpu():
    txt = leer_archivo("/sys/class/thermal/thermal_zone0/temp")
    return round(int(txt) / 1000.0, 1) if txt else None


def rssi_wifi():
    txt = leer_archivo("/proc/net/wireless")
    if not txt:
        return None
    for linea in txt.splitlines()[2:]:
        partes = linea.split()
        if len(partes) >= 4:
            try:
                return float(partes[3].rstrip("."))
            except ValueError:
                return None
    return None


# ------------------------------------------------------------------ MQTT
class Publicador:
    def __init__(self, args):
        self.args = args
        self.cliente = None
        self.api = os.getenv("SKYNODE_API_BASE", "").rstrip("/")
        if self.api and not args.sin_mqtt:
            if not self.api.startswith("https://") or not os.getenv("INGEST_API_KEY"):
                raise RuntimeError("HTTPS e INGEST_API_KEY requeridos")
            return
        if args.sin_mqtt:
            log.info("Modo --sin-mqtt: solo se imprime el JSON")
            return
        if mqtt is None:
            raise RuntimeError("Falta la libreria paho-mqtt (pip install paho-mqtt)")
        id_cliente = f"skynode-rpi-{args.estacion}"
        try:
            c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=id_cliente)
        except AttributeError:                 # paho-mqtt 1.x
            c = mqtt.Client(client_id=id_cliente)
        if args.mqtt_usuario:
            c.username_pw_set(args.mqtt_usuario, args.mqtt_clave)
        c.reconnect_delay_set(min_delay=1, max_delay=30)
        c.on_connect = lambda cl, ud, flags, rc, props=None: log.info("MQTT conectado a %s:%s (%s)",
                                                                       args.mqtt_host, args.mqtt_puerto, rc)
        c.on_disconnect = lambda cl, ud, *a: log.warning("MQTT desconectado, reintentando...")
        c.connect_async(args.mqtt_host, args.mqtt_puerto, keepalive=60)
        c.loop_start()
        self.cliente = c

    def publicar(self, tipo: str, payload: dict):
        topic = f"{self.args.raiz}/{self.args.estacion}/{tipo}"
        texto = json.dumps(payload, ensure_ascii=False)
        log.info("%s %s", topic, texto)
        if self.api and not self.args.sin_mqtt:
            import urllib.request
            try:
                req = urllib.request.Request(f"{self.api}/ingest/{tipo}", data=texto.encode(), headers={"Content-Type":"application/json", "X-Ingest-Key":os.environ["INGEST_API_KEY"]}, method="POST")
                with urllib.request.urlopen(req, timeout=10) as r:
                    log.info("HTTPS %s: %s", tipo, r.status)
            except Exception as exc:
                log.warning("HTTPS no entregado: %s", exc)
        if self.cliente is not None:
            # QoS 1: si no hay conexion, paho guarda el mensaje y lo reenvia al reconectar
            self.cliente.publish(topic, texto, qos=1)
        if tipo == "telemetry" and self.args.archivo_json:
            try:
                Path(self.args.archivo_json).write_text(texto, encoding="utf-8")
            except OSError as exc:
                log.warning("No pude escribir %s: %s", self.args.archivo_json, exc)

    def cerrar(self):
        if self.cliente is not None:
            self.cliente.loop_stop()
            self.cliente.disconnect()


# ------------------------------------------------------------------ estacion
class Estacion:
    def __init__(self, args):
        self.args = args
        self.pub = Publicador(args)
        self.dht = DHT11()
        self.bmp = None
        try:
            self.bmp = BMP280(bus=args.bus_i2c)
        except Exception as exc:
            log.warning("BMP280 no disponible: %s", exc)
        self.gps = None
        if not args.sin_a7:
            try:
                self.gps = GPSA7(args.puerto_serial, args.baudios)
                self.gps.start()
            except Exception as exc:
                log.warning("A7 no disponible en %s: %s", args.puerto_serial, exc)
        self.estado_sensores = {"dht11": True, "bmp280": self.bmp is not None}
        self.gps_fix_anterior = False

    def evento(self, tipo: str, severidad: str, detalle: str):
        self.pub.publicar("events", {
            "station_id": self.args.estacion,
            "timestamp_utc": ahora_utc(),
            "type": tipo,
            "severity": severidad,
            "detail": detalle,
        })

    def _vigilar_sensor(self, nombre: str, ok: bool):
        if self.estado_sensores.get(nombre) != ok:
            self.estado_sensores[nombre] = ok
            if ok:
                self.evento("sensor_ok", "INFO", f"{nombre} responde de nuevo")
            else:
                self.evento("sensor_error", "WARNING", f"{nombre} no responde")

    def telemetria(self):
        t_dht, hr = self.dht.leer()
        self._vigilar_sensor("dht11", t_dht is not None)

        t_bmp = presion = None
        if self.bmp is not None:
            try:
                t_bmp, presion = self.bmp.leer()
            except OSError as exc:
                log.warning("Error leyendo BMP280: %s", exc)
            self._vigilar_sensor("bmp280", presion is not None)

        t_aire = t_bmp if t_bmp is not None else t_dht
        da_ft = None
        if None not in (t_aire, presion, hr):
            da_ft = altitud_densidad_m(t_aire, presion, hr) * M_A_FT

        presentes = [v is not None for v in (t_aire, hr, presion)]
        calidad = "VALID" if all(presentes) else ("MISSING" if not any(presentes) else "SUSPECT")

        gps = self.gps.leer() if self.gps else {"fix": False, "sats": 0, "lat": None, "lon": None, "alt": None}
        if gps["fix"] != self.gps_fix_anterior and self.gps is not None:
            self.gps_fix_anterior = gps["fix"]
            if gps["fix"]:
                self.evento("gps_fix", "INFO", f"GPS con posicion ({gps['sats']} satelites)")
            else:
                self.evento("gps_fix_lost", "WARNING", "GPS sin posicion")

        self.pub.publicar("telemetry", {
            # --- campos del contrato SkySense ---
            "schema_version": "1.0",
            "message_id": str(uuid.uuid4()),
            "station_id": self.args.estacion,
            "timestamp_utc": ahora_utc(),
            "temperature_c": redondear(t_aire, 1),
            "humidity_pct": redondear(hr, 0),
            "pressure_hpa": redondear(presion, 1),
            "wind_speed_ms": None,             # sin anemometro en el prototipo
            "wind_direction_deg": None,
            "density_altitude_ft": redondear(da_ft, 0),
            "quality_flag": calidad,
            # --- campos adicionales (opcionales para la plataforma) ---
            "pressure_altitude_m": redondear(altitud_presion_m(presion), 0) if presion else None,
            "temperature_dht_c": redondear(t_dht, 1),
            "latitude": redondear(gps["lat"], 6),
            "longitude": redondear(gps["lon"], 6),
            "gps_altitude_m": redondear(gps["alt"], 1),
            "gps_fix": gps["fix"],
            "gps_satellites": gps["sats"],
        })

    def health(self):
        gps = self.gps.leer() if self.gps else {"fix": False, "sats": 0}
        self.pub.publicar("health", {
            "station_id": self.args.estacion,
            "timestamp_utc": ahora_utc(),
            "rssi_dbm": rssi_wifi(),
            "uptime_s": uptime_s(),
            "memory_pct": memoria_pct(),
            "firmware": VERSION,
            # adicionales
            "cpu_temp_c": temperatura_cpu(),
            "dht11_ok": self.estado_sensores.get("dht11"),
            "bmp280_ok": self.estado_sensores.get("bmp280"),
            "gps_activo": self.gps is not None,
            "gps_fix": gps["fix"],
            "gps_satellites": gps["sats"],
        })

    def ejecutar(self, parar: threading.Event):
        self.evento("boot", "INFO", f"{VERSION} iniciado en Raspberry Pi")
        prox_tel = prox_health = 0.0
        while not parar.is_set():
            ahora = time.monotonic()
            if ahora >= prox_tel:
                prox_tel = ahora + self.args.intervalo
                self.telemetria()
            if ahora >= prox_health:
                prox_health = ahora + self.args.intervalo_health
                self.health()
            parar.wait(0.5)
        if self.gps:
            self.gps.activo = False
        self.pub.cerrar()


# ------------------------------------------------------------------ main
def argumentos():
    pre = argparse.ArgumentParser(add_help=False)
    pre.add_argument("--env-file")
    conocidos, _ = pre.parse_known_args()
    if conocidos.env_file:
        cargar_env(conocidos.env_file)

    e = os.environ.get
    ap = argparse.ArgumentParser(description="SkyNode en Raspberry Pi 4 -> MQTT (contrato SkySense)",
                                 parents=[pre])
    ap.add_argument("--mqtt-host", default=e("MQTT_HOST", "localhost"))
    ap.add_argument("--mqtt-puerto", type=int, default=int(e("MQTT_PORT", "1883")))
    ap.add_argument("--mqtt-usuario", default=e("MQTT_USERNAME"))
    ap.add_argument("--mqtt-clave", default=e("MQTT_PASSWORD"))
    ap.add_argument("--raiz", default=e("MQTT_TOPIC_ROOT", "skysense"))
    ap.add_argument("--estacion", default=e("STATION_ID", "SKY-001"))
    ap.add_argument("--puerto-serial", default=e("SKYNODE_SERIAL", "/dev/serial0"))
    ap.add_argument("--baudios", type=int, default=int(e("SKYNODE_BAUDIOS", "19200")))
    ap.add_argument("--bus-i2c", type=int, default=int(e("SKYNODE_I2C_BUS", "1")))
    ap.add_argument("--intervalo", type=float, default=float(e("SKYNODE_INTERVALO", "10")))
    ap.add_argument("--intervalo-health", type=float, default=float(e("SKYNODE_INTERVALO_HEALTH", "60")))
    ap.add_argument("--archivo-json", default=e("SKYNODE_ARCHIVO_JSON"),
                    help="ruta donde guardar la ultima telemetria (opcional)")
    ap.add_argument("--sin-a7", action="store_true", default=e("SKYNODE_SIN_A7", "") == "1")
    ap.add_argument("--sin-mqtt", action="store_true")
    ap.add_argument("--debug", action="store_true")
    return ap.parse_args()


def main():
    args = argumentos()
    logging.basicConfig(level=logging.DEBUG if args.debug else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S")
    log.info("%s | estacion %s | broker %s:%s", VERSION, args.estacion, args.mqtt_host, args.mqtt_puerto)
    parar = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: parar.set())
    signal.signal(signal.SIGINT, lambda *_: parar.set())
    Estacion(args).ejecutar(parar)
    log.info("SkyNode detenido")


if __name__ == "__main__":
    main()
