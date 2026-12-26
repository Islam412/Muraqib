from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import json, smtplib, ssl
from email.message import EmailMessage
import httpx
from .db import get_conn, q, q1, utc_now

MIN_PASSWORD_LENGTH = 5
_USERNAME_RE = re.compile(r"^[a-z0-9._-]{2,32}$")


def _pbkdf2(password: str, salt: bytes, iterations: int = 200_000) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations)
    return dk.hex()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    iterations = 200_000
    return f"pbkdf2_sha256${iterations}${salt.hex()}${_pbkdf2(password, salt, iterations)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, it_s, salt_hex, digest = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = _pbkdf2(password, salt, int(it_s))
        return hmac.compare_digest(expected, digest)
    except Exception:
        return False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def create_session(user_id: int, ttl_hours: int = 24 * 14) -> str:
    token = secrets.token_urlsafe(32)
    now = _now()
    expires = now + timedelta(hours=ttl_hours)
    conn = get_conn()
    conn.execute(
        "INSERT INTO sessions(token,user_id,created_at,expires_at) VALUES(?,?,?,?)",
        (token, user_id, _iso(now), _iso(expires)),
    )
    conn.commit()
    conn.close()
    return token


def delete_session(token: str) -> None:
    if not token:
        return
    conn = get_conn()
    conn.execute("DELETE FROM sessions WHERE token=?", (token,))
    conn.commit()
    conn.close()


def _parse_permissions(raw: Any) -> list[str]:
    if not raw:
        return []
    if isinstance(raw, list):
        return [str(x) for x in raw if str(x).strip()]
    try:
        import json
        data = json.loads(raw)
        if isinstance(data, list):
            return [str(x) for x in data if str(x).strip()]
    except Exception:
        pass
    return []


def _user_public(row: dict[str, Any]) -> dict[str, Any]:
    perms = _parse_permissions(row.get("permissions_json"))
    role = row.get("role") or "user"
    is_super = bool(row.get("is_super")) or role == "superuser"
    is_admin = role in ("admin", "superuser") or is_super
    return {
        "id": row["id"],
        "email": row["email"],
        "username": row.get("username") or "",
        "name": row.get("name") or "",
        "phone": row.get("phone") or "",
        "role": "superuser" if is_super else role,
        "is_admin": is_admin,
        "is_super": is_super,
        "permissions": perms,
        "must_change_password": bool(row.get("must_change_password")),
    }


def get_user_by_session(token: str) -> dict[str, Any] | None:
    if not token:
        return None
    conn = get_conn()
    row = q1(
        conn,
        """SELECT u.*, s.expires_at
           FROM sessions s JOIN users u ON u.id=s.user_id
           WHERE s.token=?""",
        (token,),
    )
    if not row:
        conn.close()
        return None
    try:
        exp = datetime.fromisoformat(row["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
    except Exception:
        exp = _now() - timedelta(seconds=1)
    if exp <= _now() or not row.get("is_active"):
        conn.execute("DELETE FROM sessions WHERE token=?", (token,))
        conn.commit()
        conn.close()
        return None
    conn.close()
    return _user_public(row)


def get_user_by_email(email: str) -> dict[str, Any] | None:
    conn = get_conn()
    row = q1(conn, "SELECT * FROM users WHERE lower(email)=lower(?)", (email.strip(),))
    conn.close()
    return row


def get_user_by_login(identifier: str) -> dict[str, Any] | None:
    ident = (identifier or "").strip().lower()
    if not ident:
        return None
    conn = get_conn()
    row = q1(
        conn,
        """SELECT * FROM users
           WHERE lower(coalesce(username,''))=? OR lower(email)=?
           ORDER BY CASE WHEN lower(coalesce(username,''))=? THEN 0 ELSE 1 END
           LIMIT 1""",
        (ident, ident, ident),
    )
    conn.close()
    return row


def authenticate(identifier: str, password: str) -> dict[str, Any] | None:
    user = get_user_by_login(identifier)
    if not user or not user.get("is_active"):
        return None
    if not verify_password(password or "", user.get("password_hash") or ""):
        return None
    return _user_public(user)


def _clean_username(username: str) -> str:
    return (username or "").strip().lower()


def _validate_username(username: str) -> str:
    username = _clean_username(username)
    if not username:
        raise ValueError("invalid_username")
    if not _USERNAME_RE.match(username):
        raise ValueError("invalid_username")
    return username


def ensure_admin_seed() -> dict[str, Any]:
    """Create default superuser admin if missing. Returns status info."""
    email = (os.environ.get("ADMIN_EMAIL") or "admin@muraqib.local").strip().lower()
    password = os.environ.get("ADMIN_PASSWORD") or "admin1234"
    name = (os.environ.get("ADMIN_NAME") or "Super Admin").strip() or "Super Admin"
    username = _clean_username(os.environ.get("ADMIN_USERNAME") or "") or email.split("@")[0]
    conn = get_conn()
    existing = q1(conn, "SELECT * FROM users WHERE lower(email)=lower(?)", (email,))
    if existing:
        taken = q1(conn, "SELECT id FROM users WHERE lower(coalesce(username,''))=? AND id!=?", (username, existing["id"]))
        if not existing.get("username") and not taken:
            conn.execute("UPDATE users SET username=? WHERE id=?", (username, existing["id"]))
        conn.execute("UPDATE users SET role='superuser', is_super=1, is_active=1 WHERE id=?", (existing["id"],))
        conn.commit()
        conn.close()
        return {"created": False, "email": email, "username": username}
    conn.execute(
        "INSERT INTO users(username,email,name,password_hash,role,is_active,is_super,permissions_json,must_change_password,created_at) VALUES(?,?,?,?,?,1,1,'[\"*\"]',0,?)",
        (username, email, name, hash_password(password), "superuser", utc_now()),
    )
    conn.commit()
    conn.close()
    return {"created": True, "email": email, "username": username}


def _clean_email(email: str) -> str:
    return (email or "").strip().lower()


def list_users() -> list[dict[str, Any]]:
    conn = get_conn()
    rows = q(conn, "SELECT * FROM users ORDER BY id DESC")
    conn.close()
    return [_user_public(r) for r in rows]


def create_user(email: str, name: str, password: str, role: str = 'user', phone: str = '', permissions: list[str] | None = None, username: str = '') -> dict[str, Any]:
    email = _clean_email(email)
    if not email or '@' not in email:
        raise ValueError('invalid_email')
    if not password or len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError('weak_password')
    username = _validate_username(_clean_username(username) or email.split('@')[0])
    role = 'admin' if role == 'admin' else 'user'
    perms = [str(p) for p in (permissions or []) if str(p).strip()]
    conn = get_conn()
    exists = q1(conn, "SELECT id FROM users WHERE lower(email)=lower(?)", (email,))
    if exists:
        conn.close()
        raise ValueError('email_exists')
    username_exists = q1(conn, "SELECT id FROM users WHERE lower(coalesce(username,''))=lower(?)", (username,))
    if username_exists:
        conn.close()
        raise ValueError('username_exists')
    conn.execute(
        "INSERT INTO users(username,email,name,phone,password_hash,role,is_active,is_super,permissions_json,must_change_password,created_at) VALUES(?,?,?,?,?,?,1,0,?,0,?)",
        (username, email, (name or '').strip() or email.split('@')[0], (phone or '').strip(), hash_password(password), role, json.dumps(perms, ensure_ascii=False), utc_now()),
    )
    conn.commit()
    row = q1(conn, "SELECT * FROM users WHERE lower(email)=lower(?)", (email,))
    conn.close()
    return _user_public(row)


def update_user(user_id: int, *, name: str | None = None, role: str | None = None, is_active: bool | None = None, phone: str | None = None, permissions: list[str] | None = None, password: str | None = None, username: str | None = None) -> dict[str, Any] | None:
    conn = get_conn()
    row = q1(conn, "SELECT * FROM users WHERE id=?", (user_id,))
    if not row:
        conn.close()
        return None
    if row.get('is_super'):
        # protect superuser core flags
        role = 'superuser'
        is_active = True
    sets = []
    args: list[Any] = []
    if username is not None:
        try:
            uname = _validate_username(username)
        except ValueError:
            conn.close()
            raise
        taken = q1(conn, "SELECT id FROM users WHERE lower(coalesce(username,''))=? AND id!=?", (uname, user_id))
        if taken:
            conn.close()
            raise ValueError('username_exists')
        sets.append('username=?'); args.append(uname)
    if name is not None:
        sets.append('name=?'); args.append((name or '').strip())
    if phone is not None:
        sets.append('phone=?'); args.append((phone or '').strip())
    if role is not None and not row.get('is_super'):
        role = 'admin' if role == 'admin' else 'user'
        sets.append('role=?'); args.append(role)
    if is_active is not None and not row.get('is_super'):
        sets.append('is_active=?'); args.append(1 if is_active else 0)
    if permissions is not None and not row.get('is_super'):
        perms = [str(p) for p in permissions if str(p).strip()]
        sets.append('permissions_json=?'); args.append(json.dumps(perms, ensure_ascii=False))
    if password:
        if len(password) < MIN_PASSWORD_LENGTH:
            conn.close(); raise ValueError('weak_password')
        sets.append('password_hash=?'); args.append(hash_password(password))
        sets.append('must_change_password=?'); args.append(0)
    if sets:
        args.append(user_id)
        conn.execute(f"UPDATE users SET {', '.join(sets)} WHERE id=?", tuple(args))
        conn.commit()
    out = q1(conn, "SELECT * FROM users WHERE id=?", (user_id,))
    conn.close()
    return _user_public(out) if out else None


def change_own_password(user_id: int, old_password: str, new_password: str) -> bool:
    if not new_password or len(new_password) < MIN_PASSWORD_LENGTH:
        raise ValueError('weak_password')
    conn = get_conn()
    row = q1(conn, "SELECT * FROM users WHERE id=?", (user_id,))
    if not row or not verify_password(old_password or '', row.get('password_hash') or ''):
        conn.close(); return False
    conn.execute("UPDATE users SET password_hash=?, must_change_password=0 WHERE id=?", (hash_password(new_password), user_id))
    conn.commit(); conn.close(); return True


def get_user_public_by_id(user_id: int) -> dict[str, Any] | None:
    conn = get_conn(); row = q1(conn, "SELECT * FROM users WHERE id=?", (user_id,)); conn.close()
    return _user_public(row) if row else None


def send_account_credentials(email: str, password: str, name: str = '', login_url: str = '') -> dict[str, Any]:
    result = {"email": {"sent": False, "error": None}, "whatsapp": {"sent": False, "error": None}}
    # Email via SMTP
    smtp_host = (os.environ.get('SMTP_HOST') or '').strip()
    smtp_port = int(os.environ.get('SMTP_PORT') or '587')
    smtp_user = (os.environ.get('SMTP_USER') or '').strip()
    smtp_pass = (os.environ.get('SMTP_PASSWORD') or '').strip()
    smtp_from = (os.environ.get('SMTP_FROM') or smtp_user or '').strip()
    use_tls = (os.environ.get('SMTP_TLS') or '1').strip().lower() in ('1','true','yes')
    subject = 'Your Muraqib account'
    body = f"Hello {name or email},\n\nYour Muraqib account is ready.\nEmail: {email}\nPassword: {password}\n" + (f"Login: {login_url}\n" if login_url else "") + "\nPlease change your password after login."
    if smtp_host and smtp_from:
        try:
            msg = EmailMessage()
            msg['Subject'] = subject
            msg['From'] = smtp_from
            msg['To'] = email
            msg.set_content(body)
            with smtplib.SMTP(smtp_host, smtp_port, timeout=15) as s:
                if use_tls:
                    s.starttls(context=ssl.create_default_context())
                if smtp_user:
                    s.login(smtp_user, smtp_pass)
                s.send_message(msg)
            result['email']['sent'] = True
        except Exception as e:
            result['email']['error'] = type(e).__name__
    else:
        result['email']['error'] = 'smtp_not_configured'

    # WhatsApp via Twilio (optional)
    sid = (os.environ.get('TWILIO_ACCOUNT_SID') or '').strip()
    token = (os.environ.get('TWILIO_AUTH_TOKEN') or '').strip()
    wa_from = (os.environ.get('TWILIO_WHATSAPP_FROM') or '').strip()  # e.g. whatsapp:+14155238886
    # We don't have user's whatsapp number stored except maybe phone; caller passes via env-less param not here.
    result['whatsapp']['error'] = 'whatsapp_not_configured'
    # actual sending handled in send_account_credentials_with_phone
    _ = (sid, token, wa_from)
    return result


def send_account_credentials_with_phone(email: str, password: str, name: str = '', login_url: str = '', phone: str = '') -> dict[str, Any]:
    result = send_account_credentials(email, password, name=name, login_url=login_url)
    sid = (os.environ.get('TWILIO_ACCOUNT_SID') or '').strip()
    token = (os.environ.get('TWILIO_AUTH_TOKEN') or '').strip()
    wa_from = (os.environ.get('TWILIO_WHATSAPP_FROM') or '').strip()
    phone = (phone or '').strip()
    if phone and sid and token and wa_from:
        to = phone if phone.startswith('whatsapp:') else (f"whatsapp:{phone}" if phone.startswith('+') else f"whatsapp:+{phone}")
        text = f"Muraqib account\nEmail: {email}\nPassword: {password}" + (f"\nLogin: {login_url}" if login_url else "")
        try:
            url = f"https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json"
            r = httpx.post(url, data={"From": wa_from, "To": to, "Body": text}, auth=(sid, token), timeout=15)
            if r.status_code >= 200 and r.status_code < 300:
                result['whatsapp'] = {"sent": True, "error": None}
            else:
                result['whatsapp'] = {"sent": False, "error": f"http_{r.status_code}"}
        except Exception as e:
            result['whatsapp'] = {"sent": False, "error": type(e).__name__}
    elif phone:
        result['whatsapp'] = {"sent": False, "error": "whatsapp_not_configured"}
    else:
        result['whatsapp'] = {"sent": False, "error": "no_phone"}
    return result
