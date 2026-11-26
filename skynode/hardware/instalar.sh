#!/usr/bin/env bash
# =====================================================================
#  SkyNode - instalador para Raspberry Pi 4 (Raspberry Pi OS)
#  Uso:  sudo ./instalar.sh
#
#  Que hace:
#   1. Activa I2C y el puerto serie (sin consola) con raspi-config.
#   2. Agrega a config.txt (con copia de respaldo):
#        dtoverlay=dht11,gpiopin=4   -> driver del kernel para el DHT11
#        dtoverlay=disable-bt        -> UART completa en los pines 8/10 para el A7
#        enable_uart=1
#   3. Instala paquetes: python3-venv, i2c-tools, mosquitto-clients.
#   4. Crea el entorno Python (.venv) e instala requirements.txt.
#   5. Crea skynode.env (si no existe) e instala el servicio systemd (sin activarlo).
#  No toca Docker, la pagina web ni el broker.
# =====================================================================
set -euo pipefail

DIR="$(cd "$(dirname "$0")" && pwd)"
USUARIO="${SUDO_USER:-$USER}"

if [ "$(id -u)" -ne 0 ]; then
  echo "Ejecuta con sudo:  sudo ./instalar.sh"
  exit 1
fi

CONFIG=/boot/firmware/config.txt
[ -f "$CONFIG" ] || CONFIG=/boot/config.txt

echo "[1/5] Activando I2C y puerto serie..."
raspi-config nonint do_i2c 0
if raspi-config nonint do_serial_hw 0 2>/dev/null; then
  raspi-config nonint do_serial_cons 1
else
  raspi-config nonint do_serial 2          # versiones antiguas: sin consola, con hardware
fi

echo "[2/5] Ajustando $CONFIG (respaldo: $CONFIG.bak-skynode)..."
cp -n "$CONFIG" "$CONFIG.bak-skynode" || true
grep -q '^dtoverlay=dht11' "$CONFIG"     || echo 'dtoverlay=dht11,gpiopin=4' >> "$CONFIG"
grep -q '^dtoverlay=disable-bt' "$CONFIG" || echo 'dtoverlay=disable-bt'      >> "$CONFIG"
grep -q '^enable_uart=1' "$CONFIG"        || echo 'enable_uart=1'             >> "$CONFIG"
systemctl disable hciuart 2>/dev/null || true

echo "[3/5] Instalando paquetes del sistema..."
apt-get update -qq
apt-get install -y -qq python3-venv i2c-tools mosquitto-clients
usermod -aG i2c,dialout "$USUARIO"

echo "[4/5] Creando entorno Python..."
sudo -u "$USUARIO" python3 -m venv "$DIR/.venv"
sudo -u "$USUARIO" "$DIR/.venv/bin/pip" install -q --upgrade pip
sudo -u "$USUARIO" "$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"
if [ ! -f "$DIR/skynode.env" ]; then
  sudo -u "$USUARIO" cp "$DIR/skynode.env.ejemplo" "$DIR/skynode.env"
  chmod 600 "$DIR/skynode.env"
fi

echo "[5/5] Instalando el servicio (todavia sin activarlo)..."
sed -e "s|^User=.*|User=$USUARIO|" -e "s|/home/pi/skynode|$DIR|g" \
    "$DIR/skynode.service" > /etc/systemd/system/skynode.service
systemctl daemon-reload

cat <<EOF

Instalacion lista. Siguientes pasos:
  1. Edita $DIR/skynode.env  (usuario y clave del broker MQTT)
  2. Reinicia para aplicar I2C, UART y DHT11:   sudo reboot
  3. Revisa sensores:                            ./diagnostico.sh
  4. Activa el servicio:                         sudo systemctl enable --now skynode
  5. Registro en vivo:                           journalctl -u skynode -f
EOF
