"""Comptes protégés par mot de passe.

- Tant qu'aucun compte n'existe, l'application reste ouverte (comportement historique).
- Le premier compte administrateur est créé au démarrage à partir de ADMIN_EMAIL et ADMIN_PASSWORD
  (variables d'environnement de osint-api) ; l'administrateur ajoute ensuite les autres comptes dans
  « Paramètres ».
- Session : jeton signé (HMAC-SHA256, 14 jours) dans un cookie httpOnly posé sur le domaine de
  l'interface ; mots de passe hachés avec scrypt (bibliothèque standard, aucune dépendance).
- Les appels de service directs à l'API (tâche planifiée de surveillance) restent possibles avec API_KEY,
  sauf s'ils passent par le proxy de l'interface, qui exige alors une session."""
from __future__ import annotations

import base64
import logging
import hashlib
import hmac
import os
import secrets
import time
from datetime import datetime, timezone

from fastapi import Request
from sqlalchemy import func, select

from .config import get_settings
from .db import SessionLocal
from .models import User

log = logging.getLogger(__name__)
COOKIE = "osint_session"
TTL = 14 * 24 * 3600
PUBLIC_PATHS = {"/api/health", "/api/auth/login", "/api/auth/me"}
_users_exist_cache: dict[str, tuple[float, bool]] = {}
_fallback_secret = secrets.token_hex(32)


def _secret() -> bytes:
    s = get_settings()
    return (s.auth_secret or s.api_key or _fallback_secret).encode()


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${base64.b64encode(salt).decode()}${base64.b64encode(h).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(h))
    except (ValueError, TypeError):
        return False


def make_token(user_id: str, now: float | None = None) -> str:
    exp = int((time.time() if now is None else now) + TTL)
    body = f"{user_id}.{exp}"
    sig = hmac.new(_secret(), body.encode(), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def read_token(token: str | None) -> str | None:
    if not token or token.count(".") != 2:
        return None
    uid, exp, sig = token.split(".")
    good = hmac.new(_secret(), f"{uid}.{exp}".encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, good) or not exp.isdigit() or int(exp) < time.time():
        return None
    return uid


def users_exist() -> bool:
    """Vrai dès qu'un compte existe (cache de 30 s pour ne pas interroger la base à chaque requête)."""
    hit = _users_exist_cache.get("v")
    if hit and time.time() - hit[0] < 30:
        return hit[1]
    with SessionLocal() as db:
        val = (db.scalar(select(func.count()).select_from(User)) or 0) > 0
    if not val and get_settings().admin_email and get_settings().admin_password:
        bootstrap_admin()  # filet de sécurité si la création au démarrage a échoué (base en veille, etc.)
        with SessionLocal() as db:
            val = (db.scalar(select(func.count()).select_from(User)) or 0) > 0
    _users_exist_cache["v"] = (time.time(), val)
    return val


def reset_cache():
    _users_exist_cache.clear()


def current_user(request: Request) -> User | None:
    uid = read_token(request.cookies.get(COOKIE))
    if not uid:
        auth = request.headers.get("authorization") or ""
        uid = read_token(auth[7:]) if auth.lower().startswith("bearer ") else None
    if not uid:
        return None
    with SessionLocal() as db:
        return db.get(User, uid)


def bootstrap_admin() -> None:
    s = get_settings()
    if not (s.admin_email and s.admin_password):
        return
    email = s.admin_email.strip().lower()
    with SessionLocal() as db:
        if db.scalar(select(User).where(User.email == email)):
            return
        log.info("Création du compte administrateur %s", email)
        db.add(User(email=email, name="Administrateur", password_hash=hash_password(s.admin_password), is_admin=True))
        db.commit()
    reset_cache()


def touch_login(user_id: str) -> None:
    with SessionLocal() as db:
        u = db.get(User, user_id)
        if u:
            u.last_login_at = datetime.now(timezone.utc)
            db.commit()
