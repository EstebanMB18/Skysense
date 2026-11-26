#!/usr/bin/env bash
# SkyNode - revisa que la Raspberry vea los sensores. Uso: ./diagnostico.sh
DIR="$(cd "$(dirname "$0")" && pwd)"

echo "=== I2C: el BMP280 debe aparecer como 76 (o 77) ==="
i2cdetect -y 1 || echo "!! I2C no disponible: corre sudo ./instalar.sh y reinicia"
echo

echo "=== DHT11 (driver del kernel) ==="
encontrado=0
for d in /sys/bus/iio/devices/iio:device*; do
  [ -e "$d/name" ] || continue
  if grep -q '^dht11' "$d/name"; then
    encontrado=1
    echo "Encontrado en $d"
    t=$(cat "$d/in_temp_input" 2>/dev/null) && h=$(cat "$d/in_humidityrelative_input" 2>/dev/null) \
      && echo "Temperatura: $((t/1000)) C | Humedad: $((h/1000)) %" \
      || echo "Lectura fallida (normal a veces en el DHT11: vuelve a intentar en 2 s)"
  fi
done
[ $encontrado -eq 1 ] || echo "!! DHT11 no encontrado: falta dtoverlay=dht11,gpiopin=4 o no reiniciaste"
echo

echo "=== UART para el A7 ==="
ls -l /dev/serial0 2>/dev/null || echo "!! /dev/serial0 no existe: activa el puerto serie y reinicia"
echo

echo "=== Prueba del programa por 25 s, sin MQTT (Ctrl+C para cortar) ==="
timeout 25 "$DIR/.venv/bin/python" "$DIR/skynode_rpi.py" --sin-mqtt --intervalo 5 \
  --env-file "$DIR/skynode.env" || true
