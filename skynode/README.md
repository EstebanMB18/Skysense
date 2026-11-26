# SkyNode — Raspberry Pi

Publicador HTTP compatible con la API SkySense v3.1. La ingesta requiere que exista la estación `SKY-001` (seed de demostración). No publica valores ficticios de viento ni GPS.

## Simulación desde PC (sin Raspberry)

```powershell
$env:SIMULATE='1'
$env:SKYSENSE_API_BASE='http://localhost:8080/api/v1'
$env:INGEST_API_KEY='PON_AQUI_LA_CLAVE_DEL_ENV'
python skynode/publisher.py
```

Primero levantar `docker compose up -d --build` desde la raíz. La simulación marca `quality_flag=SUSPECT` y debe usarse exclusivamente para demostración.

## Raspberry Pi OS

Habilitar I2C con `sudo raspi-config` y reiniciar. Conectar DHT11 a 3.3V, GND y GPIO4 (según módulo y resistencia pull-up); BMP280 a 3.3V, GND, SDA GPIO2 y SCL GPIO3. Verificar alimentación y compatibilidad de voltajes antes de conectar.

```bash
sudo apt update
sudo apt install -y python3-venv libgpiod2 i2c-tools
python3 -m venv --system-site-packages .venv
source .venv/bin/activate
pip install -r skynode/requirements-pi.txt
export INGEST_API_KEY='CLAVE_CONFIGURADA_EN_SERVIDOR'
export SKYSENSE_API_BASE='http://IP_SERVIDOR:8080/api/v1'
python skynode/publisher.py
```

Si el BMP280 usa dirección 0x77, definir `BMP280_I2C_ADDRESS=0x77`. Para despliegue público, usar HTTPS, no exponer directamente el puerto de ingesta sin TLS y configurar credenciales únicas.

## GPS A7

Pendiente de confirmar el modelo exacto, alimentación, nivel lógico UART y comandos/formatos de salida. El esquema de telemetría actual no incluye latitud/longitud. No se debe anunciar integración GPS completa sin ampliar el contrato y probar el módulo.
