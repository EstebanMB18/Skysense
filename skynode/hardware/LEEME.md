# SkyNode en Raspberry Pi 4 — paquete para el ingeniero de sistemas

La Raspberry Pi 4 reemplaza a la ESP32. El programa `skynode_rpi.py` lee el DHT11, el BMP280
y el GPS del A7, y publica la telemetría por MQTT **en la misma Raspberry**, con el contrato
de SkySense (`docs/CONTRATOS_MQTT.md`).

**Si la página web es SkySense corriendo en Docker en esta Pi, no hay que cambiar nada de la
plataforma:** su `mqtt-worker` ya está suscrito a `skysense/+/telemetry`, `health` y `events`,
y la estación `SKY-001` ya existe en la base de datos. Los datos aparecen solos en el dashboard.

```
DHT11 ─┐
BMP280 ┼─► Raspberry Pi 4 ─► skynode_rpi.py ─► Mosquitto 127.0.0.1:1883 ─► mqtt-worker ─► backend ─► página web
A7 GPS ┘                                       skysense/SKY-001/{telemetry,health,events}
```

## Contenido

| Archivo | Para qué |
|---|---|
| `SkyNode_RPi_Conexiones.png` | Diagrama de conexiones (Pi en vista desde arriba + ampliación de pines 1–10) |
| `skynode_rpi.py` | Programa que lee los sensores y publica por MQTT |
| `instalar.sh` | Configura la Pi y deja todo instalado (I2C, UART, DHT11, Python, servicio) |
| `diagnostico.sh` | Revisa que la Pi vea los sensores y hace una prueba sin MQTT |
| `skynode.env.ejemplo` | Configuración: broker, usuario y clave, estación |
| `skynode.service` | Servicio systemd (el instalador lo ajusta a tu usuario y ruta) |
| `requirements.txt` | Librerías: smbus2, pyserial, paho-mqtt |

## Inicio rápido

```bash
# 1. Copia la carpeta a la Raspberry (por ejemplo a ~/skynode) y entra
cd ~/skynode
chmod +x instalar.sh diagnostico.sh

# 2. Instala (activa I2C/UART/DHT11, crea el entorno Python y el servicio)
sudo ./instalar.sh

# 3. Pon el usuario y la clave del broker (los mismos MQTT_USERNAME / MQTT_PASSWORD del .env de SkySense)
nano skynode.env

# 4. Reinicia para aplicar los cambios de hardware
sudo reboot

# 5. Revisa sensores (incluye 25 s de prueba sin MQTT)
cd ~/skynode && ./diagnostico.sh

# 6. Arranca el servicio (queda activo en cada encendido)
sudo systemctl enable --now skynode
journalctl -u skynode -f
```

Para ver lo que llega al broker:
```bash
mosquitto_sub -h localhost -u USUARIO -P CLAVE -t 'skysense/#' -v
docker compose logs -f mqtt-worker      # en la carpeta de SkySense: debe responder 200 "accepted"
```

## Conexiones (números = pines físicos del conector GPIO)

Ver `SkyNode_RPi_Conexiones.png`. Con la Pi vista desde arriba (GPIO en el borde superior y USB a la
derecha), los pines 1–10 están en el extremo izquierdo del conector. El pin 1 tiene el pad
cuadrado y está en la fila de adentro.

| Módulo | Pin del módulo | Pin de la Raspberry |
|---|---|---|
| BMP280 | VCC | 1 (3V3) |
| BMP280 | CSB | 1 (3V3), para modo I2C |
| BMP280 | GND | 9 (GND) |
| BMP280 | SDO | 9 (GND), dirección 0x76 |
| BMP280 | SDA | 3 (GPIO2 / SDA) |
| BMP280 | SCL | 5 (GPIO3 / SCL) |
| DHT11 | VCC | 1 (3V3) |
| DHT11 | DATA | 7 (GPIO4) |
| DHT11 | GND | 9 (GND) |
| A7 | U_TXD | 10 (GPIO15 / RXD), directo |
| A7 | U_RXD | 8 (GPIO14 / TXD) **a través de 1 kΩ**; además U_RXD → **10 kΩ → GND** |
| A7 | GND (el de al lado de U_RXD) | 6 (GND) |

- Los pines 1 y 9 se usan para varios módulos: unirlos en una protoboard (riel de 3V3 y riel de GND).
- **Todo a 3.3 V.** No usar los pines 5V (2 y 4): los GPIO de la Raspberry no toleran 5 V.
- **El A7 se alimenta con su fuente de 9 V** por el jack DC, nunca desde la Raspberry, y comparte GND con la Pi.
- **Del A7 se usan solo U_TXD, U_RXD y GND.** Nunca 232_RXD/232_TXD (nivel RS-232) ni H_RXD/H_TXD.
- El A7 se enciende con su botón PWR KEY (2–3 s). Habla a 19200 baudios. El GPS necesita ver el cielo; el primer fix tarda 5–15 min.
- La Raspberry va con su fuente USB-C de 5 V y 3 A.

## Contrato MQTT

- **Broker:** `MQTT_HOST:MQTT_PORT` de `skynode.env` (por defecto `localhost:1883`, con usuario y clave).
- **QoS 1** en todas las publicaciones. Si se cae la conexión, paho reconecta y reenvía.

| Topic | Frecuencia | Contenido |
|---|---|---|
| `skysense/SKY-001/telemetry` | cada 10 s | variables meteorológicas y derivadas |
| `skysense/SKY-001/health` | cada 60 s | estado técnico del nodo |
| `skysense/SKY-001/events` | cuando pasa algo | arranque, fallas de sensor, GPS con/sin posición |

### telemetry
Los primeros 11 campos son exactamente los de `TelemetryIn` de SkySense. Los demás son adicionales;
Pydantic con su configuración por defecto los ignora, así que no rompen la ingesta.

```json
{
  "schema_version": "1.0",
  "message_id": "e5f9f2db-74bd-4250-937f-66f692f0bf1a",
  "station_id": "SKY-001",
  "timestamp_utc": "2026-11-22T02:55:02Z",
  "temperature_c": 24.7,
  "humidity_pct": 56,
  "pressure_hpa": 749.9,
  "wind_speed_ms": null,
  "wind_direction_deg": null,
  "density_altitude_ft": 11258,
  "quality_flag": "VALID",
  "pressure_altitude_m": 2466,
  "temperature_dht_c": 25.3,
  "latitude": 4.702057,
  "longitude": -74.142797,
  "gps_altitude_m": 2580.3,
  "gps_fix": true,
  "gps_satellites": 7
}
```
- `temperature_c` viene del BMP280 (más preciso); si falla, del DHT11.
- `density_altitude_ft` se calcula en el nodo con temperatura, presión y humedad.
- `quality_flag`: `VALID` (todo bien), `SUSPECT` (falta algún sensor), `MISSING` (no hay datos).
- `wind_*` en `null`: el prototipo no tiene anemómetro, así que las tarjetas de viento quedan vacías y la regla "Viento fuerte" no se dispara.
- `latitude`/`longitude` en `null` mientras el GPS no tenga posición (`gps_fix: false`).
- `message_id` es un UUID nuevo en cada mensaje (la plataforma descarta duplicados por este campo).

### health
Campos de `HealthIn` (`station_id`, `timestamp_utc`, `rssi_dbm`, `uptime_s`, `memory_pct`, `firmware`) más adicionales:
```json
{
  "station_id": "SKY-001",
  "timestamp_utc": "2026-11-22T02:55:02Z",
  "rssi_dbm": -56.0,
  "uptime_s": 3600,
  "memory_pct": 23.4,
  "firmware": "skynode-rpi-1.0",
  "cpu_temp_c": 48.2,
  "dht11_ok": true,
  "bmp280_ok": true,
  "gps_activo": true,
  "gps_fix": true,
  "gps_satellites": 7
}
```

### events
```json
{
  "station_id": "SKY-001",
  "timestamp_utc": "2026-11-22T02:55:02Z",
  "type": "sensor_error",
  "severity": "WARNING",
  "detail": "dht11 no responde"
}
```
Tipos: `boot`, `sensor_error`, `sensor_ok`, `gps_fix`, `gps_fix_lost`. Severidades: `INFO`, `WARNING`.

### Si la web no usa MQTT
Define `SKYNODE_ARCHIVO_JSON` en `skynode.env`: el programa escribe ahí la última telemetría cada 10 s.

## Opciones del programa

```
.venv/bin/python skynode_rpi.py --help
  --env-file RUTA     carga la configuración de un archivo (por ejemplo skynode.env)
  --sin-mqtt          solo imprime el JSON, sin broker (para pruebas)
  --sin-a7            no usa el GPS del A7
  --estacion SKY-001  --mqtt-host  --mqtt-puerto  --intervalo 10  --debug
```

## Instalación manual (si no se usa instalar.sh)

1. `sudo raspi-config` → Interface Options → **I2C: Enable** · **Serial Port: login shell No, hardware Yes**.
2. Agregar a `/boot/firmware/config.txt` (o `/boot/config.txt` en sistemas anteriores a Bookworm):
   ```
   dtoverlay=dht11,gpiopin=4
   dtoverlay=disable-bt
   enable_uart=1
   ```
3. `sudo systemctl disable hciuart` y `sudo reboot`.
4. `sudo apt install -y python3-venv i2c-tools mosquitto-clients`
5. `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`
6. `cp skynode.env.ejemplo skynode.env` y editarlo.
7. Ajustar `User` y rutas en `skynode.service`, copiarlo a `/etc/systemd/system/` y `sudo systemctl enable --now skynode`.

## Problemas comunes

| Síntoma | Causa probable |
|---|---|
| `DHT11 no encontrado` | Falta `dtoverlay=dht11,gpiopin=4` o no se reinició |
| El DHT11 falla de vez en cuando | Normal en este sensor; el programa reintenta |
| `BMP280 no encontrado` | I2C apagado, o SDA/SCL invertidos; revisar `i2cdetect -y 1` |
| El A7 no responde | UART (`disable-bt`, consola serie apagada), GND común, A7 encendido con PWR KEY |
| GPS sin posición (`gps_fix: false`) | La antena necesita ver el cielo; el primer fix tarda 5–15 min |
| `MQTT desconectado` / Not authorized | Broker apagado, o usuario/clave distintos a los del `.env` de SkySense |
| El worker responde 404 | `STATION_ID` no existe en la base de datos (usar `SKY-001`) |
| El worker responde 422 | Algún campo fuera de rango; revisar el JSON con `mosquitto_sub` |
