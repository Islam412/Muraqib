from __future__ import annotations

import pytest


def test_login_accepts_username_or_email(tmp_db):
    from app import auth

    user = auth.create_user(
        email="Test@Example.com",
        name="Test User",
        password="12345",
        username="Test_User",
    )
    assert user["username"] == "test_user"
    assert user["email"] == "test@example.com"

    by_username = auth.authenticate("test_user", "12345")
    by_email = auth.authenticate("test@example.com", "12345")
    assert by_username and by_username["id"] == user["id"]
    assert by_email and by_email["id"] == user["id"]
    assert auth.authenticate("TEST_USER", "12345")["id"] == user["id"]
    assert auth.authenticate("test_user", "wrong") is None


def test_create_user_rejects_duplicate_username(tmp_db):
    from app import auth

    auth.create_user(email="one@example.com", name="One", password="12345", username="taken")
    with pytest.raises(ValueError, match="username_exists"):
        auth.create_user(email="two@example.com", name="Two", password="12345", username="TAKEN")


def test_seed_admin_creates_username_superuser(tmp_db):
    from app import auth
    from app.seed_admin import seed_admin

    result = seed_admin("super@gmail.com", "super", "Super", force=True, username="super")
    assert result["created"] is True
    user = auth.authenticate("super", "super")
    assert user and user["username"] == "super"
    assert user["email"] == "super@gmail.com"
    assert user["is_super"] is True
    assert auth.authenticate("super@gmail.com", "super")["id"] == user["id"]
