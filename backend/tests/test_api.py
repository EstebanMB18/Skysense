import os
import time
from pathlib import Path

TEST_DB = Path("./test_skysense.db")
if TEST_DB.exists():
    TEST_DB.unlink()

os.environ["ENV"] = "test"
os.environ["DATABASE_URL"] = "sqlite:///./test_skysense.db"
os.environ["JWT_SECRET"] = "test-secret-long-enough-for-tests-only-123456789"
os.environ["INGEST_API_KEY"] = "test-ingest-key-12345678901234567890"
os.environ["REDIS_REQUIRED"] = "false"
os.environ["OTP_COOLDOWN_SECONDS"] = "0"

from fastapi.testclient import TestClient
from app.main import app
from app.services.mfa import totp

INGEST = {"X-Ingest-Key": os.environ["INGEST_API_KEY"]}


def auth_headers(client: TestClient):
    r = client.post("/api/v1/auth/login", json={"email": "admin@skysense.co", "password": "Admin123!"})
    assert r.status_code == 200, r.text
    challenge=r.json()
    assert 'access_token' not in challenge and challenge['setup_required']
    assert client.get('/api/v1/auth/me').status_code == 401
    code=totp(challenge['manual_key'],int(time.time())//30)
    result=client.post('/api/v1/auth/mfa/verify',json={'challenge':challenge['challenge'],'code':code})
    assert result.status_code==200,result.text
    assert client.post('/api/v1/auth/mfa/verify',json={'challenge':challenge['challenge'],'code':code}).status_code==401
    again=client.post('/api/v1/auth/login',json={'email':'admin@skysense.co','password':'Admin123!'}).json()
    assert not again['setup_required'] and 'manual_key' not in again
    assert client.post('/api/v1/auth/mfa/verify',json={'challenge':again['challenge'],'code':code}).status_code==401
    return {"Authorization": f"Bearer {result.json()['access_token']}"}


def test_security_and_data_flow():
    with TestClient(app) as client:
        health = client.get("/api/v1/system/health")
        assert health.status_code == 200
        assert health.json()["database"] == "ok"

        h = auth_headers(client)
        me = client.get("/api/v1/auth/me", headers=h)
        assert me.status_code == 200 and me.json()["role"] == "ADMIN"

        # Ingesta sin clave debe rechazarse.
        payload = {
            "message_id": "test-001",
            "station_id": "SKY-001",
            "timestamp_utc": "2026-11-04T12:00:00Z",
            "temperature_c": 22.4,
            "humidity_pct": 56,
            "pressure_hpa": 1016.2,
            "wind_speed_ms": 13.1,
            "wind_direction_deg": 270,
            "density_altitude_ft": 1240,
            "quality_flag": "VALID",
            "gps_fix": True, "latitude": 4.6, "longitude": -74.1,
        }
        assert client.post("/api/v1/ingest/telemetry", json=payload).status_code == 401
        assert client.post("/api/v1/ingest/telemetry", json=payload, headers=INGEST).status_code == 200

        latest = client.get("/api/v1/stations/SKY-001/latest", headers=h)
        assert latest.status_code == 200
        assert latest.json()["temperature_c"] == 22.4
        stations = client.get("/api/v1/stations", headers=h).json()
        assert stations[0]["latitude"] == 4.6 and stations[0]["longitude"] == -74.1

        alerts = client.get("/api/v1/alerts", headers=h).json()
        assert any(a["rule"] == "Viento fuerte" for a in alerts)

        # El refresh token queda en cookie HttpOnly y rota.
        refreshed = client.post("/api/v1/auth/refresh")
        assert refreshed.status_code == 200
        assert "access_token" in refreshed.json()

        h2 = {"Authorization": f"Bearer {refreshed.json()['access_token']}"}
        users = client.get("/api/v1/users", headers=h2)
        assert users.status_code == 200

        assert client.post('/api/v1/auth/otp/request',json={'email':'admin@skysense.co'}).status_code==410
        assert client.post('/api/v1/auth/otp/verify',json={'email':'admin@skysense.co','code':'123456'}).status_code==410

        logout = client.post("/api/v1/auth/logout", headers=h2)
        assert logout.status_code == 200


def test_registration_mfa(monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings,'REGISTRATION_CODE','test-invitation-only')
    with TestClient(app) as client:
        payload={'email':'new@example.com','password':'StrongTestPassword123','invitation':'wrong'}
        assert client.post('/api/v1/auth/register',json=payload).status_code==403
        payload['invitation']='test-invitation-only'
        r=client.post('/api/v1/auth/register',json=payload)
        assert r.status_code==200,r.text
        c=r.json(); assert c['setup_required'] and c['qr'].startswith('data:image/png;base64,') and 'access_token' not in c
        step=int(time.time())//30
        code=totp(c['manual_key'],step)
        verified=client.post('/api/v1/auth/mfa/verify',json={'challenge':c['challenge'],'code':code})
        assert verified.status_code==200,verified.text
        h={'Authorization':'Bearer '+verified.json()['access_token']}
        assert client.get('/api/v1/auth/me',headers=h).json()['role']=='VIEWER'
        assert client.get('/api/v1/users',headers=h).status_code==403
        again=client.post('/api/v1/auth/login',json={'email':payload['email'],'password':payload['password']}).json()
        assert not again['setup_required'] and 'qr' not in again
        next_code=totp(c['manual_key'],step+1)
        assert client.post('/api/v1/auth/mfa/verify',json={'challenge':again['challenge'],'code':next_code}).status_code==200
