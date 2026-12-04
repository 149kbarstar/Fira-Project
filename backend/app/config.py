from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=BACKEND_DIR / ".env", extra="ignore")

    # Default lokal: SQLite. Untuk Supabase isi dengan URL Postgres, mis.
    # postgresql+psycopg://postgres:<password>@db.<project>.supabase.co:5432/postgres
    database_url: str = f"sqlite:///{BACKEND_DIR / 'storage' / 'fira.db'}"
    storage_dir: Path = BACKEND_DIR / "storage" / "files"

    # Kunci Fernet untuk mengenkripsi token OAuth Google di database.
    # Buat dengan: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    app_secret_key: str = ""

    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/google/callback"
    spreadsheet_title: str = "Fira – Rekonsiliasi Rekening"

    frontend_url: str = "http://localhost:3000"

    # "none" hanya untuk pemakaian lokal. "supabase" memverifikasi JWT Supabase Auth.
    auth_mode: str = "none"
    supabase_jwt_secret: str = ""
    supabase_url: str = ""

    max_upload_mb: int = 20


@lru_cache
def get_settings() -> Settings:
    return Settings()
