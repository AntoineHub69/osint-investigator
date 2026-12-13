import logging

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .api.routes import router
from .config import get_settings
from .db import init_db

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
    """Protection simple par clé partagée quand API_KEY est définie (exposition Internet)."""
    if settings.api_key and request.url.path.startswith("/api") and request.url.path != "/api/health" \
            and request.method != "OPTIONS":
        key = request.headers.get("x-api-key") or request.query_params.get("api_key")
        if key != settings.api_key:
            return JSONResponse({"detail": "Clé d'API invalide ou absente"}, status_code=401)
    return await call_next(request)


@app.on_event("startup")
async def startup():
    from .services.investigation import resume_interrupted

    init_db()
    resume_interrupted()


app.include_router(router)


@app.get("/")
def root():
    return {"app": settings.app_name, "docs": "/docs", "health": "/api/health"}
