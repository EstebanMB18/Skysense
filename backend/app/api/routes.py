import json, hmac, secrets
from datetime import datetime, timezone

from fastapi import BackgroundTasks, APIRouter, Depends, HTTPException, Request, Response, Cookie
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import current_user, require_ingest_key, require_roles
from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_token,
    generate_otp,
    verify_password,
)
from app.db.base import get_db
from app.models.entities import Alert, Audit, Event, Health, Station, Telemetry, User, Role, UserMFA
from app.models.invitation import RegistrationInvitation
from app.schemas.api import EventIn, HealthIn, LoginRequest, OTPRequest, OTPVerify, TelemetryIn, TokenResponse
from app.schemas.api import RegistrationRequest, MFAVerify
from app.core.security import hash_password
from app.services import mfa
from app.services.redis_store import get_value, delete
from app.services.alerts import evaluate_rules
from app.services.email import send_otp, send_notification
from pydantic import BaseModel
from typing import Literal
from app.services.otp import save_otp, verify_otp
from app.services.redis_store import ping as redis_ping
from app.services.tokens import refresh_is_active, remember_refresh, revoke_refresh

router = APIRouter()
REFRESH_COOKIE = "skysense_refresh"


def audit(db, user_id, action, resource, result, ip=None):
    db.add(Audit(user_id=user_id, action=action, resource=resource, result=result, ip=ip))
    db.commit()


def client_ip(request: Request) -> str | None:
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else None


def set_refresh_cookie(response: Response, user: User) -> str:
    refresh, jti = create_refresh_token(user.id, user.role.name)
    remember_refresh(jti, user.id)
    response.set_cookie(
        REFRESH_COOKIE,
        refresh,
        httponly=True,
        secure=settings.COOKIE_SECURE,
        samesite=settings.COOKIE_SAMESITE,
        max_age=settings.REFRESH_TOKEN_DAYS * 86400,
        path="/api/v1/auth",
    )
    return refresh


def token_response(user: User) -> TokenResponse:
    return TokenResponse(
        access_token=create_access_token(user.id, user.role.name),
        expires_in=settings.ACCESS_TOKEN_MINUTES * 60,
    )


@router.get("/system/health")
def system_health(db: Session = Depends(get_db)):
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False
    redis_ok = redis_ping()
    status = "ok" if db_ok and redis_ok else "degraded"
    return {
        "status": status,
        "service": "skysense-api",
        "database": "ok" if db_ok else "error",
        "redis": "ok" if redis_ok else "error",
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


@router.post("/auth/login")
def login(data: LoginRequest, response: Response, request: Request, db: Session = Depends(get_db)):
    mfa.limit('login:'+data.email.lower(), 12)
    user = db.query(User).filter(User.email == data.email.lower()).first()
    if not user or user.status != "ACTIVE" or not verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Credenciales incorrectas")
    response.headers['Cache-Control']='no-store'
    return mfa.challenge(user, db.get(UserMFA,user.id) is not None)


@router.post('/auth/register')
def register(data: RegistrationRequest, response: Response, background_tasks: BackgroundTasks, db: Session = Depends(get_db)):
    mfa.limit('registration:'+data.email.lower(), 5)
    # Same transaction lock as invitation rotation. A successful rotation
    # invalidates the old code for all subsequent registrations.
    db.query(Role).filter_by(name="ADMIN").with_for_update().one()
    invitation = db.get(RegistrationInvitation, 1)
    valid = (verify_password(data.invitation, invitation.code_hash) if invitation.code_hash else False) if invitation is not None else bool(settings.REGISTRATION_CODE and hmac.compare_digest(data.invitation.encode(), settings.REGISTRATION_CODE.encode()))
    if not valid:
        raise HTTPException(403,'Invitación inválida o registro cerrado')
    previous = db.query(User).filter_by(email=data.email.lower()).with_for_update().first()
    if previous:
        if previous.status != "DELETED":
            raise HTTPException(409,'No se pudo registrar la cuenta')
        # Legacy soft-deleted account: release the address only after a valid invitation.
        old_id = previous.id
        purge_user(db, previous)
        db.add(Audit(user_id=None, action="PURGE_LEGACY_USER", resource=f"user:{old_id}", result="SUCCESS"))
    role=db.query(Role).filter_by(name='VIEWER').one()
    user=User(email=data.email.lower(),password_hash=hash_password(data.password),role_id=role.id,status='ACTIVE')
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback(); raise HTTPException(409,'No se pudo registrar la cuenta')
    response.headers['Cache-Control']='no-store'
    background_tasks.add_task(send_notification,user.email,'Bienvenido a SkySense','Tu cuenta ha sido creada con el rol Consulta. Completa la configuración MFA con tu autenticador para ingresar. Si no solicitaste esta cuenta, contacta al administrador.')
    return mfa.challenge(user,False)


@router.post('/auth/mfa/verify',response_model=TokenResponse)
def verify_mfa(data: MFAVerify,response: Response,request: Request,db: Session=Depends(get_db)):
    raw=get_value('mfa:challenge:'+data.challenge)
    if not raw:
        raise HTTPException(401,'Sesión de verificación vencida. Ingresa nuevamente.')
    challenge=json.loads(raw)
    mfa.limit('verify:'+str(challenge['uid']),5)
    user=db.query(User).filter_by(id=challenge['uid']).with_for_update().first()
    if not user or user.status!='ACTIVE':
        raise HTTPException(401,'Cuenta no disponible')
    existing=db.get(UserMFA,user.id)
    if existing and challenge['secret']:
        raise HTTPException(401,'Configuración ya realizada. Ingresa nuevamente.')
    encrypted=existing.secret if existing else challenge['secret']
    if not encrypted:
        raise HTTPException(401,'Configuración no disponible')
    step=mfa.valid_step(mfa.decrypt(encrypted),data.code,existing.last_step if existing else -1)
    if step is None:
        raise HTTPException(401,'Código incorrecto o ya utilizado')
    if existing:
        existing.last_step=step
    else:
        db.add(UserMFA(user_id=user.id,secret=encrypted,last_step=step))
    user.last_access=datetime.now(timezone.utc)
    db.commit()
    delete('mfa:challenge:'+data.challenge)
    set_refresh_cookie(response,user)
    audit(db,user.id,'LOGIN_MFA','auth','SUCCESS',client_ip(request))
    response.headers['Cache-Control']='no-store'
    return token_response(user)


@router.post("/auth/refresh", response_model=TokenResponse)
def refresh_session(
    response: Response,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    db: Session = Depends(get_db),
):
    if not refresh_cookie:
        raise HTTPException(401, "Missing refresh token")
    try:
        payload = decode_token(refresh_cookie, expected_type="refresh")
        user_id = int(payload["sub"])
        jti = payload["jti"]
    except Exception:
        raise HTTPException(401, "Invalid refresh token")
    if not refresh_is_active(jti, user_id):
        raise HTTPException(401, "Refresh token revoked")
    user = db.get(User, user_id)
    if not user or user.status != "ACTIVE":
        raise HTTPException(401, "User inactive or not found")
    # Refresh token rotation: revoke current and issue a new cookie.
    revoke_refresh(jti)
    set_refresh_cookie(response, user)
    return token_response(user)


@router.post("/auth/logout")
def logout(
    response: Response,
    refresh_cookie: str | None = Cookie(default=None, alias=REFRESH_COOKIE),
    user=Depends(current_user),
    db: Session = Depends(get_db),
):
    if refresh_cookie:
        try:
            payload = decode_token(refresh_cookie, expected_type="refresh")
            revoke_refresh(payload["jti"])
        except Exception:
            pass
    response.delete_cookie(REFRESH_COOKIE, path="/api/v1/auth")
    audit(db, user.id, "LOGOUT", "auth", "SUCCESS")
    return {"status": "ok"}


@router.get("/auth/me")
def auth_me(user=Depends(current_user)):
    return {
        "id": user.id,
        "email": user.email,
        "role": user.role.name,
        "role_description": user.role.description,
        "status": user.status,
        "last_access": user.last_access,
    }


@router.get("/users")
def list_users(user=Depends(require_roles("ADMIN")), db: Session = Depends(get_db)):
    rows = db.query(User).filter(User.status != "DELETED").order_by(User.email.asc()).all()
    return [
        {"id": x.id, "email": x.email, "role": x.role.name, "status": x.status, "last_access": x.last_access}
        for x in rows
    ]


def lock_user_administration(db: Session, actor_id: int):
    # Serialize administrative changes and recheck permissions after locking.
    admin_role = db.query(Role).filter_by(name="ADMIN").with_for_update().one()
    actor = db.query(User).filter_by(id=actor_id).populate_existing().with_for_update().first()
    if not actor or actor.status != "ACTIVE" or actor.role_id != admin_role.id:
        raise HTTPException(403, "Permisos de administración no disponibles")
    return admin_role


class InvitationChange(BaseModel):
    mode: Literal["manual", "random", "closed"]
    code: str | None = None


@router.get("/admin/invitation")
def invitation_status(response: Response, user=Depends(require_roles("ADMIN")), db: Session=Depends(get_db)):
    response.headers["Cache-Control"] = "no-store"
    row = db.get(RegistrationInvitation, 1)
    return {"enabled": bool(row.code_hash) if row is not None else bool(settings.REGISTRATION_CODE),
            "updated_at": row.updated_at if row is not None else None,
            "source": "database" if row is not None else "environment"}


@router.post("/admin/invitation")
def change_invitation(data: InvitationChange, request: Request, response: Response,
                      user=Depends(require_roles("ADMIN")), db: Session=Depends(get_db)):
    actor_id = user.id
    lock_user_administration(db, actor_id)
    if data.mode == "manual":
        code = data.code or ""
        if not 16 <= len(code) <= 128 or any(c.isspace() for c in code):
            raise HTTPException(400, "Usa entre 16 y 128 caracteres sin espacios")
    elif data.mode == "random":
        code = secrets.token_urlsafe(32)
    else:
        code = None
    row = db.get(RegistrationInvitation, 1)
    if code and ((row is not None and row.code_hash and verify_password(code, row.code_hash)) or
                 (row is None and settings.REGISTRATION_CODE and hmac.compare_digest(code.encode(), settings.REGISTRATION_CODE.encode()))):
        raise HTTPException(409, "Elige un código diferente al actual")
    now = datetime.now(timezone.utc)
    if row is None:
        row = RegistrationInvitation(id=1, updated_at=now)
        db.add(row)
    row.code_hash = hash_password(code) if code else None
    row.updated_at = now
    db.add(Audit(user_id=actor_id, action="CLOSE_REGISTRATION" if not code else "ROTATE_INVITATION",
                 resource="registration_invitation", result="SUCCESS", ip=client_ip(request)))
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return {"enabled": bool(code), "code": code, "updated_at": now, "source": "database"}


def purge_user(db: Session, target: User):
    # Keep audit rows, including their original resource, while removing the FK.
    db.query(Audit).filter(Audit.user_id == target.id).update(
        {Audit.user_id: None}, synchronize_session=False)
    db.query(UserMFA).filter(UserMFA.user_id == target.id).delete(synchronize_session=False)
    db.delete(target)
    db.flush()


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: int, request: Request, user=Depends(require_roles("ADMIN")), db: Session=Depends(get_db)):
    actor_id = user.id
    if user_id == actor_id:
        raise HTTPException(403, "No puedes eliminar tu propia cuenta")
    admin_role = lock_user_administration(db, actor_id)
    target = db.query(User).filter_by(id=user_id).populate_existing().with_for_update().first()
    if not target:
        raise HTTPException(404, "Usuario no encontrado")
    if target.role_id == admin_role.id and target.status == "ACTIVE":
        if db.query(User).filter_by(role_id=admin_role.id, status="ACTIVE").count() <= 1:
            raise HTTPException(409, "No puedes eliminar al último administrador activo")
    purge_user(db, target)
    db.add(Audit(user_id=actor_id, action="DELETE_USER", resource=f"user:{user_id}", result="SUCCESS", ip=client_ip(request)))
    db.commit()
    return Response(status_code=204)


class RoleChange(BaseModel):
    role: Literal["ADMIN", "OPERATOR", "MAINTENANCE", "VIEWER"]

@router.patch("/users/{user_id}/role")
def change_role(user_id: int, data: RoleChange, background_tasks: BackgroundTasks, user=Depends(require_roles("ADMIN")), db: Session=Depends(get_db)):
    if user_id == user.id:
        raise HTTPException(403, "No puedes cambiar tu propio rol")
    admin_role = lock_user_administration(db, user.id)
    target = db.query(User).filter_by(id=user_id).populate_existing().with_for_update().first()
    if not target or target.status == "DELETED":
        raise HTTPException(404, "Usuario no encontrado")
    old = target.role.name
    if old == data.role:
        return {"id":target.id,"role":old}
    if target.role_id == admin_role.id and target.status == "ACTIVE" and data.role != "ADMIN":
        if db.query(User).filter_by(role_id=admin_role.id, status="ACTIVE").count() <= 1:
            raise HTTPException(409, "No puedes cambiar el rol del último administrador activo")
    role = db.query(Role).filter_by(name=data.role).one()
    target.role_id = role.id
    db.add(Audit(user_id=user.id,action="CHANGE_ROLE",resource=f"user:{target.id}",result="SUCCESS"))
    db.commit()
    background_tasks.add_task(send_notification,target.email,"Tu rol en SkySense ha cambiado",f"Tu perfil cambió de {old} a {data.role}. Si no reconoces el cambio, contacta al administrador.")
    return {"id":target.id,"role":data.role}


@router.post('/auth/otp/request')
@router.post('/auth/otp/verify')
def legacy_otp_disabled():
    raise HTTPException(410,'Utiliza la autenticación MFA de SkySense')


@router.get("/stations")
def stations(user=Depends(current_user), db: Session = Depends(get_db)):
    return [
        {
            "id": s.id,
            "station_code": s.station_code,
            "name": s.name,
            "status": s.status,
            "latitude": s.latitude,
            "longitude": s.longitude,
            "firmware": s.firmware,
        }
        for s in db.query(Station).all()
    ]


class StationCreate(BaseModel):
    station_code: str
    name: str


@router.post("/stations", status_code=201)
def create_station(data: StationCreate, request: Request, user=Depends(require_roles("ADMIN")), db: Session = Depends(get_db)):
    import re
    code = data.station_code.strip().upper()
    name = data.name.strip()
    if not re.fullmatch(r"SKY-[A-Z0-9][A-Z0-9-]{0,45}", code) or not 1 <= len(name) <= 120:
        raise HTTPException(422, "Código SKY- válido y nombre obligatorio (máximo 120 caracteres)")
    station = Station(station_code=code, name=name, status="OFFLINE")
    db.add(station)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(409, "El código de estación ya existe")
    audit(db, user.id, "CREATE_STATION", f"station:{code}", "SUCCESS", client_ip(request))
    return {"id": station.id, "station_code": code, "name": name, "status": station.status}


@router.get("/stations/{station_code}/latest")
def latest(station_code: str, user=Depends(current_user), db: Session = Depends(get_db)):
    s = db.query(Station).filter_by(station_code=station_code).first()
    if not s:
        raise HTTPException(404, "Station not found")
    t = db.query(Telemetry).filter_by(station_id=s.id).order_by(Telemetry.timestamp_utc.desc()).first()
    if not t:
        raise HTTPException(404, "No telemetry")
    ts = t.timestamp_utc.replace(tzinfo=t.timestamp_utc.tzinfo or timezone.utc)
    age = max(0, (datetime.now(timezone.utc) - ts).total_seconds())
    return {
        "station_id": s.station_code,
        "timestamp_utc": t.timestamp_utc,
        "age_seconds": round(age, 1),
        "quality": t.quality_flag,
        "temperature_c": t.temperature,
        "humidity_pct": t.humidity,
        "pressure_hpa": t.pressure,
        "wind_speed_ms": t.wind_speed,
        "wind_direction_deg": t.wind_direction,
        "density_altitude_ft": t.density_altitude,
    }


@router.get("/stations/{station_code}/history")
def history(station_code: str, limit: int = 100, user=Depends(current_user), db: Session = Depends(get_db)):
    s = db.query(Station).filter_by(station_code=station_code).first()
    if not s:
        raise HTTPException(404, "Station not found")
    rows = (
        db.query(Telemetry)
        .filter_by(station_id=s.id)
        .order_by(Telemetry.timestamp_utc.desc())
        .limit(min(max(limit, 1), 1000))
        .all()
    )
    return [
        {
            "timestamp_utc": x.timestamp_utc,
            "temperature_c": x.temperature,
            "humidity_pct": x.humidity,
            "pressure_hpa": x.pressure,
            "wind_speed_ms": x.wind_speed,
            "wind_direction_deg": x.wind_direction,
            "density_altitude_ft": x.density_altitude,
            "quality": x.quality_flag,
        }
        for x in rows
    ]


@router.get("/stations/{station_code}/health")
def station_health(station_code: str, user=Depends(current_user), db: Session = Depends(get_db)):
    s = db.query(Station).filter_by(station_code=station_code).first()
    if not s:
        raise HTTPException(404, "Station not found")
    h = db.query(Health).filter_by(station_id=s.id).order_by(Health.timestamp_utc.desc()).first()
    return None if not h else {
        "timestamp_utc": h.timestamp_utc,
        "battery_pct": h.battery,
        "rssi_dbm": h.rssi,
        "uptime_s": h.uptime,
        "memory_pct": h.memory,
        "reboots": h.reboots,
        "firmware": h.firmware,
    }


@router.get("/alerts")
def alerts(user=Depends(current_user), db: Session = Depends(get_db)):
    rows = db.query(Alert).order_by(Alert.started_at.desc()).limit(100).all()
    return [
        {
            "id": a.id,
            "station": a.station.station_code,
            "rule": a.rule.name,
            "severity": a.rule.severity,
            "status": a.status,
            "value": a.trigger_value,
            "started_at": a.started_at,
        }
        for a in rows
    ]


@router.patch("/alerts/{alert_id}")
def close_alert(
    alert_id: int,
    request: Request,
    user=Depends(require_roles("ADMIN", "OPERATOR")),
    db: Session = Depends(get_db),
):
    a = db.get(Alert, alert_id)
    if not a:
        raise HTTPException(404, "Alert not found")
    a.status = "CLOSED"
    a.ended_at = datetime.now(timezone.utc)
    db.commit()
    audit(db, user.id, "CLOSE_ALERT", f"alert:{alert_id}", "SUCCESS", client_ip(request))
    return {"status": "closed"}


@router.post("/ingest/telemetry")
def ingest_telemetry(data: TelemetryIn, _=Depends(require_ingest_key), db: Session = Depends(get_db)):
    s = db.query(Station).filter_by(station_code=data.station_id).first()
    if not s:
        raise HTTPException(404, "Unknown station")
    t = Telemetry(
        station_id=s.id,
        message_id=data.message_id,
        timestamp_utc=data.timestamp_utc,
        temperature=data.temperature_c,
        humidity=data.humidity_pct,
        pressure=data.pressure_hpa,
        wind_speed=data.wind_speed_ms,
        wind_direction=data.wind_direction_deg,
        density_altitude=data.density_altitude_ft,
        quality_flag=data.quality_flag,
    )
    db.add(t)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        return {"status": "duplicate"}
    s.status = "ONLINE"
    if data.gps_fix and data.latitude is not None and data.longitude is not None:
        s.latitude, s.longitude = data.latitude, data.longitude
    evaluate_rules(
        db,
        s.id,
        {
            "temperature": data.temperature_c,
            "humidity": data.humidity_pct,
            "pressure": data.pressure_hpa,
            "wind_speed": data.wind_speed_ms,
            "wind_direction": data.wind_direction_deg,
            "density_altitude": data.density_altitude_ft,
        },
    )
    db.commit()
    return {"status": "accepted", "station": s.station_code}


@router.post("/ingest/health")
def ingest_health(data: HealthIn, _=Depends(require_ingest_key), db: Session = Depends(get_db)):
    s = db.query(Station).filter_by(station_code=data.station_id).first()
    if not s:
        raise HTTPException(404, "Station not found")
    db.add(
        Health(
            station_id=s.id,
            timestamp_utc=data.timestamp_utc,
            battery=data.battery_pct,
            rssi=data.rssi_dbm,
            uptime=data.uptime_s,
            memory=data.memory_pct,
            reboots=data.reboots,
            firmware=data.firmware,
        )
    )
    db.commit()
    return {"status": "accepted"}


@router.post("/ingest/events")
def ingest_event(data: EventIn, _=Depends(require_ingest_key), db: Session = Depends(get_db)):
    s = db.query(Station).filter_by(station_code=data.station_id).first()
    if not s:
        raise HTTPException(404, "Station not found")
    db.add(Event(station_id=s.id, timestamp_utc=data.timestamp_utc, type=data.type, severity=data.severity, detail=data.detail))
    db.commit()
    return {"status": "accepted"}
