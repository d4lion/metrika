from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.auth import NotAuthenticatedRedirect
from app.config import settings
from app.controllers import (
    auth_controller,
    conteos_controller,
    dashboard_controller,
    maestros_controller,
    operacion_controller,
)
from app.database import Base, SessionLocal, engine, ensure_immutability_triggers
from app.services.seed_service import seed_initial_data

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_immutability_triggers()
    db = SessionLocal()
    try:
        seed_initial_data(db)
    finally:
        db.close()
    yield


app = FastAPI(title=settings.APP_NAME, lifespan=lifespan)

STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.exception_handler(NotAuthenticatedRedirect)
async def not_authenticated_handler(request: Request, exc: NotAuthenticatedRedirect):
    return RedirectResponse(url="/login", status_code=303)


app.include_router(auth_controller.router)
app.include_router(dashboard_controller.router)
app.include_router(maestros_controller.router)
app.include_router(operacion_controller.router)
app.include_router(conteos_controller.router)
