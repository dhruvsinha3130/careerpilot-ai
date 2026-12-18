import os
import re
from pathlib import Path
from typing import List
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent.parent
# Only read local .env files outside production; production must read strictly from Render/cloud env vars.
if os.getenv("APP_ENV", "development").strip().lower() != "production":
    load_dotenv(BASE_DIR / ".env")
    load_dotenv(BASE_DIR / "backend" / ".env")

DATA_DIR = BASE_DIR / "backend" / "data"
STORAGE_DIR = DATA_DIR / "storage"
DB_PATH = DATA_DIR / "careerpilot.db"

DATA_DIR.mkdir(parents=True, exist_ok=True)
STORAGE_DIR.mkdir(parents=True, exist_ok=True)

INSECURE_JWT_PLACEHOLDERS = {
    "",
    "careerpilot-dev-secret-change-in-production",
    "change-this-to-a-long-random-secret-in-production",
}


class Settings:
    APP_ENV: str = os.getenv("APP_ENV", "development").strip().lower()
    FRONTEND_URL: str = (
        os.getenv("FRONTEND_URL", "").strip()
        or ("" if os.getenv("APP_ENV", "development").strip().lower() == "production" else "http://localhost:3000")
    )
    CORS_ORIGIN_REGEX: str = os.getenv("CORS_ORIGIN_REGEX", "").strip()
    JWT_SECRET: str = os.getenv(
        "JWT_SECRET",
        "" if os.getenv("APP_ENV", "development").strip().lower() == "production" else "careerpilot-dev-secret-change-in-production",
    ).strip()
    CRON_SECRET: str = os.getenv("CRON_SECRET", "").strip()

    SUPABASE_URL: str = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    SUPABASE_ANON_KEY: str = os.getenv("SUPABASE_ANON_KEY", "").strip()
    SUPABASE_SERVICE_ROLE_KEY: str = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "").strip()

    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "").strip()
    GROQ_API_KEY: str = os.getenv("GROQ_API_KEY", "").strip()

    GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "").strip()
    GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
    GOOGLE_REDIRECT_URI: str = (
        os.getenv("GOOGLE_REDIRECT_URI", "").strip()
        or ("" if os.getenv("APP_ENV", "development").strip().lower() == "production" else "http://localhost:8000/api/gmail/callback")
    )

    LINKEDIN_CLIENT_ID: str = os.getenv("LINKEDIN_CLIENT_ID", "").strip()
    LINKEDIN_CLIENT_SECRET: str = os.getenv("LINKEDIN_CLIENT_SECRET", "").strip()
    LINKEDIN_REDIRECT_URI: str = (
        os.getenv("LINKEDIN_REDIRECT_URI", "").strip()
        or ("" if os.getenv("APP_ENV", "development").strip().lower() == "production" else "http://localhost:8000/api/linkedin/callback")
    )

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def supabase_configured(self) -> bool:
        return bool(self.SUPABASE_URL and self.SUPABASE_ANON_KEY and self.SUPABASE_SERVICE_ROLE_KEY)

    @property
    def jwt_configured(self) -> bool:
        return self.JWT_SECRET.strip() not in INSECURE_JWT_PLACEHOLDERS and len(self.JWT_SECRET.strip()) >= 16

    def get_jwt_secret(self) -> str:
        if self.is_production and not self.jwt_configured:
            raise RuntimeError(
                "Missing or insecure JWT_SECRET in production. Set JWT_SECRET in Render environment variables."
            )
        return self.JWT_SECRET or "careerpilot-dev-secret-change-in-production"

    def missing_production_vars(self) -> List[str]:
        missing: List[str] = []
        if not self.SUPABASE_URL:
            missing.append("SUPABASE_URL")
        if not self.SUPABASE_ANON_KEY:
            missing.append("SUPABASE_ANON_KEY")
        if not self.SUPABASE_SERVICE_ROLE_KEY:
            missing.append("SUPABASE_SERVICE_ROLE_KEY")
        if not self.jwt_configured:
            missing.append("JWT_SECRET")
        return missing

    def assert_production_ready(self) -> None:
        if not self.is_production:
            return
        missing = self.missing_production_vars()
        if missing:
            raise RuntimeError(
                f"Production deployment misconfigured. Missing or placeholder environment variables: {', '.join(missing)}"
            )

    @property
    def cors_origins(self) -> List[str]:
        origins = [o.strip().rstrip("/") for o in self.FRONTEND_URL.split(",") if o.strip()]
        if not self.is_production:
            for dev_origin in ("http://localhost:3000", "http://127.0.0.1:3000"):
                if dev_origin not in origins:
                    origins.append(dev_origin)
        return origins

    @property
    def primary_frontend_url(self) -> str:
        if self.cors_origins:
            return self.cors_origins[0]
        return "" if self.is_production else "http://localhost:3000"

    def is_allowed_origin(self, origin: str) -> bool:
        clean = (origin or "").strip().rstrip("/")
        if not clean:
            return False
        if clean in self.cors_origins:
            return True
        if self.CORS_ORIGIN_REGEX:
            try:
                return bool(re.fullmatch(self.CORS_ORIGIN_REGEX, clean))
            except re.error:
                return False
        return False


settings = Settings()
