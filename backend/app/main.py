import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api.auth_routes import router as auth_router
from .api.routes import router
from .api.watch_routes import router as watch_router
from .config import get_settings
from .db import SessionLocal, init_db
from . import auth, ratelimit

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
settings = get_settings()

app = FastAPI(
    title="OSINT Investigator API",
    version="0.1.0",
    description="Investigation OSINT, intelligence économique et audit financier des entreprises françaises.",
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def api_key_guard(request: Request, call_next):
    """Protection simple par clé partagée quand API_KEY est définie (exposition Internet),
    puis limitation de débit par adresse IP."""
    if request.method == "OPTIONS" or not request.url.path.startswith("/api"):
        return await call_next(request)
    key = request.headers.get("x-api-key") or request.query_params.get("api_key")
    if settings.api_key and request.url.path != "/api/health" and key != settings.api_key:
        return JSONResponse({"detail": "Clé d'API invalide ou absente"}, status_code=401)
    trusted = bool(settings.api_key) and key == settings.api_key
    via_ui = request.headers.get("x-osint-proxy") == "1" and trusted
    if request.url.path not in auth.PUBLIC_PATHS and auth.users_exist() and (via_ui or not trusted):
        user = auth.current_user(request)
        if not user:
            return JSONResponse({"detail": "Connexion requise", "code": "auth_required"}, status_code=401)
        request.state.user = user
    blocked = ratelimit.check(request, trusted)
    if blocked:
        msg, retry = blocked
        return JSONResponse({"detail": msg + f" Réessayez dans {retry // 60 or 1} min."}, status_code=429,
                            headers={"Retry-After": str(retry)})
    return await call_next(request)


@app.on_event("startup")
async def startup():
    from .services import jobs
    from .services.global_index import backfill
    from .services.redflags import backfill_scores

    init_db()
    try:
        auth.bootstrap_admin()
    except Exception:  # ne jamais empêcher le démarrage ; nouvel essai à la première requête
        logging.getLogger(__name__).exception("Création du compte administrateur impossible au démarrage")
    try:
        with SessionLocal() as db:
            backfill_scores(db)
    except Exception:
        logging.getLogger(__name__).exception("Score des investigations antérieures non calculé")
    try:
        with SessionLocal() as db:
            backfill(db)
    except Exception:
        logging.getLogger(__name__).exception("Index global des dossiers antérieurs non construit")
    jobs.startup()  # investigations en attente ou interrompues
    if get_settings().watch_auto:
        from .services import watch

        watch.start_auto()
    if get_settings().referentials_autoload:
        from .services.referentials import schedule_refresh_if_stale

        schedule_refresh_if_stale()  # élus et représentants d'intérêts : chargement en tâche de fond si vides ou anciens


@app.on_event("shutdown")
async def shutdown():
    from .services import jobs, watch

    watch.stop_auto()
    await jobs.shutdown()


app.include_router(router)
app.include_router(auth_router)
app.include_router(watch_router)


@app.get("/")
def root():
    return {"app": settings.app_name, "docs": "/docs", "health": "/api/health"}
