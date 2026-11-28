import os
from functools import lru_cache
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
ROOT_DIR = BACKEND_DIR.parent

INSECURE_JWT_DEFAULTS = {
    "",
    "dev-only-override-in-env",
    "change-me-to-a-long-random-secret",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(ROOT_DIR / ".env"), str(BACKEND_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Environment: development | production
    environment: str = "development"

    # Database
    database_url: str = "sqlite:///./local_dev.db"

    # Auth / Security
    jwt_secret: str = "dev-only-override-in-env"
    jwt_algorithm: str = "HS256"
    jwt_expire_hours: int = 24
    cookie_secure: bool = False
    cookie_name: str = "po_session"

    # Supabase Storage
    supabase_url: str = ""
    supabase_service_role_key: str = ""
    supabase_storage_bucket: str = "po-pdfs"

    # App settings
    max_pdf_size_bytes: int = 5 * 1024 * 1024  # 5 MB
    enable_ocr: bool = True
    ocr_dpi: int = 150
    ocr_max_pages: int = 5
    ocr_max_concurrent: int = Field(default=1, ge=1)
    tesseract_cmd: str = ""
    cors_origins: str = "http://localhost:5173,http://localhost:8000"
    testing: bool = False

    @property
    def is_production(self) -> bool:
        env = self.environment.strip().lower()
        if env in {"production", "prod"}:
            return True
        if os.environ.get("RENDER", "").strip().lower() == "true" and env != "testing":
            return True
        return False

    @model_validator(mode="after")
    def validate_production_settings(self) -> "Settings":
        if self.testing or not self.is_production:
            return self

        errors: list[str] = []
        db_url = self.database_url.strip()
        if not db_url or db_url.startswith("sqlite"):
            errors.append("DATABASE_URL must be set to a hosted PostgreSQL URL in production (SQLite is not allowed).")

        secret = self.jwt_secret.strip()
        if secret in INSECURE_JWT_DEFAULTS or len(secret) < 16:
            errors.append("JWT_SECRET must be set to a secure random string (>= 16 chars) in production.")

        if not self.cookie_secure:
            errors.append("COOKIE_SECURE must be true in production.")

        sb_url = self.supabase_url.strip()
        if not sb_url or "<project-ref>" in sb_url or not sb_url.startswith("https://"):
            errors.append("SUPABASE_URL must be set to a valid https://*.supabase.co URL in production.")

        sb_key = self.supabase_service_role_key.strip()
        if not sb_key or sb_key == "your-supabase-service-role-key":
            errors.append("SUPABASE_SERVICE_ROLE_KEY must be set in production.")

        if not self.supabase_storage_bucket.strip():
            errors.append("SUPABASE_STORAGE_BUCKET must be set in production.")

        if errors:
            raise ValueError("Invalid production configuration: " + " | ".join(errors))
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def normalized_database_url(self) -> str:
        url = self.database_url.strip()
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://") and "+psycopg" not in url:
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return url


@lru_cache
def get_settings() -> Settings:
    return Settings()
