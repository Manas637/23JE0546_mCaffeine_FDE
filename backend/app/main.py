from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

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

    # Serve built React SPA in production if present
    static_dir = Path(__file__).resolve().parent.parent / "static"
    if static_dir.exists() and (static_dir / "index.html").exists():
        assets_dir = static_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        def serve_spa(full_path: str):
            if full_path == "api" or full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Endpoint not found.")
            resolved_root = static_dir.resolve()
            candidate = (resolved_root / full_path).resolve()
            if full_path and candidate.is_relative_to(resolved_root) and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(resolved_root / "index.html"))

    return app


app = create_app()
