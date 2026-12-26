from __future__ import annotations

import argparse
import os

from dotenv import load_dotenv

from .auth import _validate_username, hash_password
from .db import get_conn, init_db, q1, utc_now


def seed_admin(email: str, password: str, name: str = "Admin", force: bool = False, username: str = "") -> dict:
    init_db()
    email = (email or "").strip().lower()
    if not email or not password:
        raise ValueError("email and password are required")
    username = _validate_username((username or "").strip().lower() or email.split("@")[0])
    conn = get_conn()
    existing = q1(conn, "SELECT * FROM users WHERE lower(email)=lower(?)", (email,))
    if existing:
        other = q1(conn, "SELECT id FROM users WHERE lower(coalesce(username,''))=lower(?) AND id!=?", (username, existing["id"]))
        if other:
            conn.close()
            raise ValueError("username_exists")
        if not force:
            conn.close()
            return {"created": False, "updated": False, "email": email, "username": username, "message": "user already exists (use --force to reset password)"}
        conn.execute(
            """UPDATE users SET username=?, password_hash=?, name=?, role='superuser', is_active=1,
                      is_super=1, permissions_json='["*"]', must_change_password=0 WHERE id=?""",
            (username, hash_password(password), name or "Super Admin", existing["id"]),
        )
        conn.commit()
        conn.close()
        return {"created": False, "updated": True, "email": email, "username": username}
    other = q1(conn, "SELECT id FROM users WHERE lower(coalesce(username,''))=lower(?)", (username,))
    if other:
        conn.close()
        raise ValueError("username_exists")
    conn.execute(
        """INSERT INTO users(username,email,name,password_hash,role,is_active,is_super,permissions_json,must_change_password,created_at)
           VALUES(?,?,?,?, 'superuser',1,1,'["*"]',0,?)""",
        (username, email, name or "Super Admin", hash_password(password), utc_now()),
    )
    conn.commit()
    conn.close()
    return {"created": True, "updated": False, "email": email, "username": username}


def main() -> int:
    load_dotenv()
    p = argparse.ArgumentParser(description="Seed/reset Muraqib admin user")
    p.add_argument("--email", default=os.environ.get("ADMIN_EMAIL", "admin@muraqib.local"))
    p.add_argument("--username", default=os.environ.get("ADMIN_USERNAME", ""))
    p.add_argument("--password", default=os.environ.get("ADMIN_PASSWORD", "admin1234"))
    p.add_argument("--name", default=os.environ.get("ADMIN_NAME", "Admin"))
    p.add_argument("--force", action="store_true", help="Reset password if user exists")
    args = p.parse_args()
    r = seed_admin(args.email, args.password, args.name, force=args.force, username=args.username)
    status = "created" if r.get("created") else ("updated" if r.get("updated") else "exists")
    print(f"[muraqib] admin {status}: {r['username']} <{r['email']}>")
    if r.get("message"):
        print(f"[muraqib] {r['message']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
