"""Penyimpanan PDF asli.

Jika APP_SECRET_KEY diisi, file dienkripsi (Fernet: AES-128-CBC + HMAC-SHA256)
sebelum ditulis ke disk, dan nama file tidak memuat nama asli. Pada
AUTH_MODE=supabase kunci wajib ada (lihat Settings.startup_problems).
"""

from __future__ import annotations

from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings


class FileUnavailable(Exception):
    pass


def _fernet() -> Fernet | None:
    key = get_settings().app_secret_key
    if not key:
        return None
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise RuntimeError("APP_SECRET_KEY bukan kunci Fernet yang valid.") from exc


def encryption_enabled() -> bool:
    return _fernet() is not None


def save(file_hash: str, data: bytes) -> tuple[Path, bool]:
    storage = Path(get_settings().storage_dir)
    storage.mkdir(parents=True, exist_ok=True)
    f = _fernet()
    if f is None:
        path = storage / f"{file_hash}.pdf"
        path.write_bytes(data)
        return path, False
    path = storage / f"{file_hash}.pdf.enc"
    path.write_bytes(f.encrypt(data))
    return path, True


def load(path: str | None, encrypted: bool | None) -> bytes:
    if not path or not Path(path).exists():
        raise FileUnavailable("File PDF asli tidak tersedia (sudah dihapus sesuai kebijakan retensi atau dipindah).")
    raw = Path(path).read_bytes()
    if not encrypted:
        return raw
    f = _fernet()
    if f is None:
        raise FileUnavailable("File terenkripsi, tetapi APP_SECRET_KEY tidak diisi.")
    try:
        return f.decrypt(raw)
    except InvalidToken as exc:
        raise FileUnavailable("File tidak dapat didekripsi dengan APP_SECRET_KEY saat ini.") from exc


def delete(path: str | None) -> None:
    if path:
        Path(path).unlink(missing_ok=True)
