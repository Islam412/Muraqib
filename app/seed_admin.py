from __future__ import annotations

import argparse
import os

from dotenv import load_dotenv

from .auth import hash_password
from .db import get_conn, init_db, q1, utc_now


def seed_admin(email: str, password: str, name: str = "Admin", force: bool = False) -> dict:
    init_db()
    email = (email or "").strip().lower()
    if not email or not password:
        raise ValueError("email and password are required")
    conn = get_conn()
    existing = q1(conn, "SELECT id FROM users WHERE lower(email)=lower(?)", (email,))
    if existing:
        if not force:
            conn.close()
            return {"created": False, "updated": False, "email": email, "message": "user already exists (use --force to reset password)"}
        conn.execute(
            """UPDATE users SET password_hash=?, name=?, role='superuser', is_active=1,
                      is_super=1, must_change_password=0 WHERE id=?""",
            (hash_password(password), name or "Super Admin", existing["id"]),
        )
        conn.commit()
        conn.close()
        return {"created": False, "updated": True, "email": email}
    conn.execute(
        """INSERT INTO users(email,name,password_hash,role,is_active,is_super,permissions_json,must_change_password,created_at)
           VALUES(?,?,?, 'superuser',1,1,'[]',0,?)""",
        (email, name or "Super Admin", hash_password(password), utc_now()),
    )
    conn.commit()
    conn.close()
    return {"created": True, "updated": False, "email": email}


def main() -> int:
    load_dotenv()
    p = argparse.ArgumentParser(description="Seed/reset Muraqib admin user")
    p.add_argument("--email", default=os.environ.get("ADMIN_EMAIL", "admin@muraqib.local"))
    p.add_argument("--password", default=os.environ.get("ADMIN_PASSWORD", "admin1234"))
    p.add_argument("--name", default=os.environ.get("ADMIN_NAME", "Admin"))
    p.add_argument("--force", action="store_true", help="Reset password if user exists")
    args = p.parse_args()
    r = seed_admin(args.email, args.password, args.name, force=args.force)
    status = "created" if r.get("created") else ("updated" if r.get("updated") else "exists")
    print(f"[muraqib] admin {status}: {r['email']}")
    if r.get("message"):
        print(f"[muraqib] {r['message']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
