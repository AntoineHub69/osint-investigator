"""Connexion, déconnexion et gestion des comptes (administrateur)."""
from fastapi.encoders import jsonable_encoder
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import auth
from ..db import get_db
from ..models import User

router = APIRouter(prefix="/api")
_attempts: dict[str, list[float]] = {}


class LoginBody(BaseModel):
    email: str = Field(min_length=3, max_length=200)
    password: str = Field(min_length=1, max_length=200)


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    name: str = Field(default="", max_length=200)
    password: str = Field(min_length=10, max_length=200)
    is_admin: bool = False


class PasswordBody(BaseModel):
    current: str = Field(min_length=1, max_length=200)
    new: str = Field(min_length=10, max_length=200)


def user_out(u: User) -> dict:
    return {"id": u.id, "email": u.email, "name": u.name, "is_admin": u.is_admin,
            "created_at": u.created_at, "last_login_at": u.last_login_at}


def require_user(request: Request) -> User:
    u = getattr(request.state, "user", None) or auth.current_user(request)
    if not u:
        raise HTTPException(401, "Connexion requise")
    return u


def require_admin(request: Request) -> User:
    u = require_user(request)
    if not u.is_admin:
        raise HTTPException(403, "Réservé aux administrateurs")
    return u


def _throttle(key: str):
    import time

    now = time.time()
    hits = [t for t in _attempts.get(key, []) if now - t < 900]
    if len(hits) >= 8:
        raise HTTPException(429, "Trop de tentatives de connexion. Réessayez dans 15 minutes.")
    _attempts[key] = hits + [now]


@router.post("/auth/login")
def login(body: LoginBody, request: Request, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    _throttle(request.headers.get("x-osint-client-ip") or (request.client.host if request.client else "?"))
    u = db.scalar(select(User).where(User.email == email))
    if not u or not auth.verify_password(body.password, u.password_hash):
        raise HTTPException(401, "E-mail ou mot de passe incorrect")
    auth.touch_login(u.id)
    token = auth.make_token(u.id)
    res = JSONResponse(jsonable_encoder({"user": user_out(u)}))
    secure = request.headers.get("x-forwarded-proto", request.url.scheme) == "https" or request.headers.get("x-osint-proxy") == "1"
    res.set_cookie(auth.COOKIE, token, max_age=auth.TTL, httponly=True, samesite="lax", secure=secure, path="/")
    return res


@router.post("/auth/logout")
def logout():
    res = JSONResponse({"ok": True})
    res.delete_cookie(auth.COOKIE, path="/")
    return res


@router.get("/auth/me")
def me(request: Request):
    u = auth.current_user(request)
    from ..config import get_settings

    s = get_settings()
    return {"auth_enabled": auth.users_exist(), "user": user_out(u) if u else None,
            # diagnostic sans secret : les variables ADMIN_EMAIL / ADMIN_PASSWORD sont-elles lues par l'API ?
            "admin_configure": bool(s.admin_email and s.admin_password),
            "admin_password_trop_court": bool(s.admin_password) and len(s.admin_password) < 10}


@router.post("/auth/password")
def change_password(body: PasswordBody, request: Request, db: Session = Depends(get_db)):
    u = db.get(User, require_user(request).id)
    if not auth.verify_password(body.current, u.password_hash):
        raise HTTPException(400, "Mot de passe actuel incorrect")
    u.password_hash = auth.hash_password(body.new)
    db.commit()
    return {"ok": True}


@router.get("/users")
def list_users(request: Request, db: Session = Depends(get_db)):
    require_admin(request)
    return [user_out(u) for u in db.scalars(select(User).order_by(User.created_at))]


@router.post("/users", status_code=201)
def create_user(body: UserCreate, request: Request, db: Session = Depends(get_db)):
    # Le premier administrateur est créé par ADMIN_EMAIL / ADMIN_PASSWORD (jamais depuis Internet).
    require_admin(request)
    email = body.email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "Un compte existe déjà avec cet e-mail")
    u = User(email=email, name=body.name.strip(), password_hash=auth.hash_password(body.password), is_admin=body.is_admin)
    db.add(u)
    db.commit()
    auth.reset_cache()
    return user_out(u)


@router.delete("/users/{user_id}", status_code=204)
def delete_user(user_id: str, request: Request, db: Session = Depends(get_db)):
    me_ = require_admin(request)
    if user_id == me_.id:
        raise HTTPException(400, "Vous ne pouvez pas supprimer votre propre compte")
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "Compte introuvable")
    db.delete(u)
    db.commit()
    auth.reset_cache()
