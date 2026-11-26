from pathlib import Path
import secrets
root = Path(__file__).resolve().parents[1]
if (root / '.env').exists():
    raise SystemExit('.env already exists; refusing to overwrite')
template = (root / '.env.example').read_text(encoding='utf-8')
for old, size in [('CHANGE_ME_WITH_AT_LEAST_64_RANDOM_CHARS',64),('CHANGE_ME_WITH_AT_LEAST_48_RANDOM_CHARS',48),('CHANGE_ME_POSTGRES_PASSWORD',32),('CHANGE_ME_MQTT_PASSWORD',32)]:
    template = template.replace(old, secrets.token_urlsafe(size))
with (root / '.env').open('x', encoding='utf-8') as f:
    f.write(template)
(root / '.env').chmod(0o600)
print('Created .env; configure administrator and domain.')
