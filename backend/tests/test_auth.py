"""Comptes et sessions : l'application reste ouverte sans compte, puis exige une connexion."""
import os

from fastapi.testclient import TestClient

from app import auth
from app.config import get_settings
from app.db import SessionLocal, init_db
from app.main import app
from app.models import User


def test_password_and_token():
    h = auth.hash_password("motdepasse-solide")
    assert auth.verify_password("motdepasse-solide", h) and not auth.verify_password("autre", h)
    t = auth.make_token("abc")
    assert auth.read_token(t) == "abc"
    assert auth.read_token(t[:-1] + ("0" if t[-1] != "0" else "1")) is None
    assert auth.read_token(auth.make_token("abc", now=0)) is None  # expiré


def test_login_flow():
    init_db()
    with SessionLocal() as db:
        db.query(User).delete()
        db.commit()
    auth.reset_cache()
    c = TestClient(app)
    assert c.get("/api/auth/me").json()["auth_enabled"] is False
    assert c.get("/api/investigations").status_code == 200  # ouvert tant qu'aucun compte n'existe
    with SessionLocal() as db:
        db.add(User(email="admin@exemple.fr", password_hash=auth.hash_password("motdepasse-solide"), is_admin=True))
        db.commit()
    auth.reset_cache()
    r = c.get("/api/investigations")
    assert r.status_code == 401 and r.json()["code"] == "auth_required"
    assert c.post("/api/auth/login", json={"email": "admin@exemple.fr", "password": "faux"}).status_code == 401
    r = c.post("/api/auth/login", json={"email": "Admin@exemple.fr", "password": "motdepasse-solide"})
    assert r.status_code == 200 and auth.COOKIE in r.cookies
    assert c.get("/api/investigations").status_code == 200
    r = c.post("/api/users", json={"email": "analyste@exemple.fr", "password": "un-autre-mot-de-passe"})
    assert r.status_code == 201 and r.json()["is_admin"] is False
    assert len(c.get("/api/users").json()) == 2
    c.post("/api/auth/logout")
    c.cookies.clear()
    assert c.get("/api/investigations").status_code == 401
    with SessionLocal() as db:
        db.query(User).delete()
        db.commit()
    auth.reset_cache()


def test_bootstrap_from_env(monkeypatch):
    init_db()
    with SessionLocal() as db:
        db.query(User).delete()
        db.commit()
    auth.reset_cache()
    s = get_settings()
    monkeypatch.setattr(s, "admin_email", " Chef@Exemple.fr ")
    monkeypatch.setattr(s, "admin_password", "motdepasse-solide")
    assert auth.users_exist() is True  # créé à la volée si besoin
    c = TestClient(app)
    assert c.get("/api/auth/me").json()["admin_configure"] is True
    assert c.post("/api/auth/login", json={"email": "chef@exemple.fr", "password": "motdepasse-solide"}).status_code == 200
    with SessionLocal() as db:
        db.query(User).delete()
        db.commit()
    auth.reset_cache()
