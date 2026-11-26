from app.core.config import settings


def send_otp(email: str, code: str) -> None:
    if settings.OTP_DELIVERY_MODE == "console":
        print(f"[SkySense OTP] email={email} code={code} ttl={settings.OTP_TTL_SECONDS}s")
        return
    if settings.OTP_DELIVERY_MODE == "ses":
        import boto3
        ses = boto3.client("ses", region_name=settings.AWS_REGION)
        ses.send_email(
            Source=settings.SES_FROM_EMAIL,
            Destination={"ToAddresses": [email]},
            Message={
                "Subject": {"Data": "Código de verificación SkySense"},
                "Body": {"Text": {"Data": f"Tu código OTP es {code}. Expira en {settings.OTP_TTL_SECONDS // 60} minutos."}},
            },
        )
        return
    raise RuntimeError(f"Unsupported OTP_DELIVERY_MODE={settings.OTP_DELIVERY_MODE}")


import logging
from html import escape

log = logging.getLogger(__name__)

def send_notification(recipient: str, subject: str, message: str):
    if settings.NOTIFICATION_MODE == "disabled":
        return
    if settings.NOTIFICATION_MODE == "console":
        log.warning("SkySense notification preview: %s", subject)
        return
    try:
        if settings.NOTIFICATION_MODE != "ses":
            raise ValueError("Invalid notification mode")
        import boto3
        from botocore.config import Config
        ses = boto3.client("ses", region_name=settings.AWS_REGION, config=Config(connect_timeout=5, read_timeout=10, retries={"max_attempts": 2}))
        ses.send_email(Source=settings.SES_FROM_EMAIL, Destination={"ToAddresses":[recipient]}, Message={"Subject":{"Data":subject,"Charset":"UTF-8"},"Body":{"Text":{"Data":message+"\n\nhttps://skysense.sigi-e.com","Charset":"UTF-8"},"Html":{"Data":f'<div style="font-family:Arial;color:#123456;max-width:560px;margin:auto"><h1 style="color:#147fbd">SkySense</h1><h2>{escape(subject)}</h2><p>{escape(message)}</p><p><a href="https://skysense.sigi-e.com">Abrir SkySense</a></p><small>Prototipo académico · Universidad Piloto de Colombia</small></div>',"Charset":"UTF-8"}}})
    except Exception:
        log.exception("SkySense notification failed: %s", subject)
