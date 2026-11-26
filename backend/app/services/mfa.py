import base64, hashlib, hmac, io, json, secrets, struct, time
from urllib.parse import urlencode, quote
import qrcode
from cryptography.fernet import Fernet
from fastapi import HTTPException
from app.core.config import settings
from app.services.redis_store import get_value, set_value, delete, incr


def cipher():
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(('skysense-mfa-v1:'+settings.JWT_SECRET).encode()).digest()))


def encrypt(secret):
    return cipher().encrypt(secret.encode()).decode()


def decrypt(secret):
    return cipher().decrypt(secret.encode()).decode()


def new_secret():
    return base64.b32encode(secrets.token_bytes(20)).decode()


def totp(secret, step):
    digest = hmac.new(base64.b32decode(secret), struct.pack('>Q',step), hashlib.sha1).digest()
    offset = digest[-1] & 15
    return f'{(struct.unpack(">I",digest[offset:offset+4])[0] & 0x7fffffff)%1000000:06d}'


def valid_step(secret, code, last=-1):
    now = int(time.time())//30
    return next((s for s in (now,now-1,now+1) if s>last and hmac.compare_digest(totp(secret,s),code)),None)


def limit(key, count, ttl=300):
    if incr('mfa:limit:'+key,ttl)>count:
        raise HTTPException(429,'Demasiados intentos. Intenta más tarde.')


def challenge(user, existing):
    limit('challenge:'+str(user.id), 8)
    token=secrets.token_urlsafe(32)
    secret=None if existing else new_secret()
    set_value('mfa:challenge:'+token,json.dumps({'uid':user.id,'secret':encrypt(secret) if secret else None}),300)
    result={'mfa_required':True,'setup_required':not existing,'challenge':token}
    if secret:
        uri='otpauth://totp/'+quote('SkySense:'+user.email,safe='')+'?'+urlencode({'secret':secret,'issuer':'SkySense','algorithm':'SHA1','digits':6,'period':30})
        buf=io.BytesIO(); qrcode.make(uri).save(buf,format='PNG')
        result.update(qr='data:image/png;base64,'+base64.b64encode(buf.getvalue()).decode(),manual_key=secret)
    return result
