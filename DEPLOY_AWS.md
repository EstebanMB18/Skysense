# SkySense — despliegue EC2 Ubuntu (instalación nueva)

1. Crear EC2 Ubuntu 24.04, x86_64, preferiblemente t3.small o superior, disco 20 GB y Elastic IP. Security group: TCP 443 y 80 públicos, 22 limitado a tu IP. No abrir 1883, 8080, 5432, 6379 ni 8000.
2. Crear registro DNS A `skysense` en el dominio SIGI-A apuntando a la Elastic IP. Sustituir `skysense.TU-DOMINIO` por el FQDN real.
3. En EC2:

```bash
sudo apt update && sudo apt install -y docker.io docker-compose-v2 nginx certbot python3-certbot-nginx git
sudo systemctl enable --now docker nginx
# Copiar código integrado a ~/Skysense (o clonar tras publicar cambios)
cd ~/Skysense
python3 scripts/prepare_env.py
chmod 600 .env
nano .env
```

Configurar ADMIN_EMAIL, ADMIN_PASSWORD (contraseña nueva de al menos 16 caracteres), COOKIE_SECURE=true, CORS_ORIGINS=https://skysense.TU-DOMINIO, SEED_DEMO_USERS=false, OTP_DELIVERY_MODE=disabled. No regenerar .env en una instalación existente. No reutilizar bases con usuarios demo sin rotar/desactivar sus cuentas.

```bash
sudo docker compose up -d --build
sudo docker compose ps
curl -f http://127.0.0.1:8080/api/v1/system/health
```

Crear `/etc/nginx/sites-available/skysense` con:

```nginx
server {
    listen 80;
    server_name skysense.TU-DOMINIO;
    location / {
        proxy_pass http://127.0.0.1:8080;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

```bash
sudo ln -s /etc/nginx/sites-available/skysense /etc/nginx/sites-enabled/skysense
sudo nginx -t && sudo systemctl reload nginx
sudo certbot --nginx -d skysense.TU-DOMINIO
curl -f https://skysense.TU-DOMINIO/api/v1/system/health
```

Raspberry: usar `skynode/hardware`, seguir LEEME.md e instalar.sh. Editar skynode.env con `SKYNODE_API_BASE=https://skysense.TU-DOMINIO/api/v1` e `INGEST_API_KEY` igual a .env del servidor. No copiar el .env completo. HTTPS requiere acceso a Internet por Wi-Fi/Ethernet; no implica conectividad LTE del A7. MQTT local sigue disponible. HTTPS registra fallos, pero no tiene cola persistente de reenvío. GPS muestra última posición válida, no historial GPS. No se ha probado hardware.

Validar con un envío real, sesión de administrador, gráficos, mapa y logs. No enviar datos simulados a SKY-001 en producción. OTP queda deshabilitado hasta configurar SES. Prototipo no certificado.

Git: aplicar los archivos sobre un clon de desarrollo, revisar git diff, confirmar, push desarrollo; tras pruebas hacer merge a pruebas, y solo tras aceptación merge a produccion. No usar force push ni copiar .env. Revisar ramas remotas antes de iniciar.
