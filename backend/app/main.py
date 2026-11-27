from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db import check_db_health
from app.logging_config import logger
from app.routers.auth import router as auth_router
from app.routers.pos import router as pos_router
from app.seed import init_db_and_seed


@asynccontextmanager
async def lifespan(_: FastAPI):
    settings = get_settings()
    if not settings.testing:
        try:
            init_db_and_seed()
        except Exception as exc:
            logger.exception("Startup DB init/seed failed: %s", exc)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="PEP Brands PO Approval Portal",
        version="1.0.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception):
        logger.exception(
            "Unhandled error on %s %s: %s", request.method, request.url.path, exc
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An unexpected error occurred. Please try again."},
        )

    @app.get("/health", tags=["system"])
    def health():
        ok, error = check_db_health()
        if not ok:
            return JSONResponse(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                content={"status": "error", "database": "unreachable", "detail": error},
            )
        return {"status": "ok", "database": "connected"}

    app.include_router(auth_router)
    app.include_router(pos_router)

    return app


app = create_app()
