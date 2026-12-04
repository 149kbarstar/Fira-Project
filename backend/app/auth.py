"""Autentikasi API.

AUTH_MODE=none     : tanpa login. Hanya untuk dijalankan lokal (bind ke 127.0.0.1).
AUTH_MODE=supabase : setiap request wajib membawa JWT Supabase Auth
                     (header Authorization: Bearer <access_token>).
                     Diverifikasi dengan SUPABASE_JWT_SECRET (HS256) atau,
                     jika SUPABASE_URL diisi, dengan JWKS proyek Supabase.
"""

from __future__ import annotations

from functools import lru_cache

import jwt
from fastapi import Header, HTTPException

from app.config import get_settings


@lru_cache
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{url.rstrip('/')}/auth/v1/.well-known/jwks.json")


def require_user(authorization: str | None = Header(default=None)) -> dict:
    s = get_settings()
    if s.auth_mode == "none":
        return {"sub": "local"}
    if s.auth_mode != "supabase":
        raise HTTPException(500, "AUTH_MODE tidak dikenal.")
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(401, "Login diperlukan.")
    token = authorization.split(" ", 1)[1]
    try:
        if s.supabase_url:
            key = _jwks_client(s.supabase_url).get_signing_key_from_jwt(token).key
            return jwt.decode(token, key, algorithms=["ES256", "RS256"], audience="authenticated")
        if not s.supabase_jwt_secret:
            raise HTTPException(500, "SUPABASE_JWT_SECRET atau SUPABASE_URL belum diisi.")
        return jwt.decode(token, s.supabase_jwt_secret, algorithms=["HS256"], audience="authenticated")
    except jwt.PyJWTError as exc:
        raise HTTPException(401, "Sesi tidak valid atau kedaluwarsa.") from exc
