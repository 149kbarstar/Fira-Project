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
    # Google Picker (memilih spreadsheet yang sudah ada tanpa izin ke seluruh Drive).
    # API key dari Google Cloud Console (batasi ke Google Picker API + domain frontend) dan
    # nomor proyek (Project number, bukan Project ID).
    google_picker_api_key: str = ""
    google_project_number: str = ""

    frontend_url: str = "http://localhost:3000"

    # "none" hanya untuk pemakaian lokal. "supabase" memverifikasi JWT Supabase Auth.
    auth_mode: str = "none"
    supabase_jwt_secret: str = ""
    supabase_url: str = ""
    # Daftar email (dipisah koma) yang boleh login. Kosong = semua akun Supabase proyek ini.
    allowed_emails: str = ""

    max_upload_mb: int = 20

    # Saran kategori dari Claude. Mengirim keterangan transaksi + arah DB/CR ke API Anthropic,
    # jadi harus diaktifkan secara sadar oleh pemilik data. Kredensial: `ant auth login` atau ANTHROPIC_API_KEY.
    ai_suggestions_enabled: bool = False
    # Master kategori bawaan (Pendapatan/Beban/...) hanya untuk demo dan tes. Bawaan: master kosong,
    # diisi pengguna di halaman Kategori.
    seed_default_categories: bool = False
    ai_model: str = "claude-opus-5-5"

    @property
    def allowed_email_set(self) -> set[str]:
        return {e.strip().lower() for e in self.allowed_emails.split(",") if e.strip()}

    def startup_problems(self) -> list[str]:
        """Konfigurasi yang tidak aman untuk produksi. Mode supabase menolak berjalan jika ada."""
        problems = []
        if self.auth_mode == "supabase":
            if not self.app_secret_key:
                problems.append("APP_SECRET_KEY wajib diisi pada AUTH_MODE=supabase (enkripsi PDF dan token).")
            if not (self.supabase_url or self.supabase_jwt_secret):
                problems.append("SUPABASE_URL atau SUPABASE_JWT_SECRET wajib diisi pada AUTH_MODE=supabase.")
        elif self.auth_mode != "none":
            problems.append(f"AUTH_MODE tidak dikenal: {self.auth_mode}")
        return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
