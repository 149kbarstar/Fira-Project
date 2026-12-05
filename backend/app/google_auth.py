"""OAuth 2.0 Google untuk akses Google Sheets.

Scope hanya `drive.file`: aplikasi hanya dapat membuka file yang dibuatnya
sendiri (spreadsheet hasil ekspor), bukan seluruh Drive pengguna.
Password Google tidak pernah diminta atau disimpan; token disimpan terenkripsi.
"""

from __future__ import annotations

import json
import secrets

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AppSetting, OAuthToken

SCOPES = ["https://www.googleapis.com/auth/drive.file"]
PROVIDER = "google"


class GoogleNotConfigured(Exception):
    pass


class GoogleNotConnected(Exception):
    pass


def _fernet() -> Fernet:
    key = get_settings().app_secret_key
    if not key:
        raise GoogleNotConfigured("APP_SECRET_KEY belum diisi; token Google tidak dapat disimpan dengan aman.")
    try:
        return Fernet(key.encode())
    except ValueError as exc:
        raise GoogleNotConfigured("APP_SECRET_KEY bukan kunci Fernet yang valid.") from exc


def _client_config() -> dict:
    s = get_settings()
    if not (s.google_client_id and s.google_client_secret):
        raise GoogleNotConfigured("GOOGLE_CLIENT_ID dan GOOGLE_CLIENT_SECRET belum diisi.")
    return {"web": {
        "client_id": s.google_client_id,
        "client_secret": s.google_client_secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [s.google_redirect_uri],
    }}


def get_setting(session: Session, key: str) -> str | None:
    row = session.get(AppSetting, key)
    return row.value if row else None


def set_setting(session: Session, key: str, value: str | None) -> None:
    row = session.get(AppSetting, key)
    if value is None:
        if row:
            session.delete(row)
    elif row:
        row.value = value
    else:
        session.add(AppSetting(key=key, value=value))


def start_authorization(session: Session) -> str:
    from google_auth_oauthlib.flow import Flow

    _fernet()  # gagal lebih awal jika token nanti tidak bisa disimpan
    flow = Flow.from_client_config(_client_config(), scopes=SCOPES, redirect_uri=get_settings().google_redirect_uri)
    flow.code_verifier = secrets.token_urlsafe(64)
    url, state = flow.authorization_url(access_type="offline", prompt="consent", include_granted_scopes="true")
    set_setting(session, "google_oauth_state", json.dumps({"state": state, "verifier": flow.code_verifier}))
    session.commit()
    return url


def finish_authorization(session: Session, state: str, code: str) -> None:
    from google_auth_oauthlib.flow import Flow

    saved = get_setting(session, "google_oauth_state")
    if not saved:
        raise GoogleNotConnected("Tidak ada proses otorisasi yang sedang berjalan.")
    saved = json.loads(saved)
    if not secrets.compare_digest(saved["state"], state):
        raise GoogleNotConnected("State OAuth tidak cocok.")
    flow = Flow.from_client_config(
        _client_config(), scopes=SCOPES, redirect_uri=get_settings().google_redirect_uri, state=state,
    )
    flow.code_verifier = saved["verifier"]
    flow.fetch_token(code=code)
    _store(session, flow.credentials.to_json())
    set_setting(session, "google_oauth_state", None)
    session.commit()


def _store(session: Session, token_json: str) -> None:
    encrypted = _fernet().encrypt(token_json.encode()).decode()
    row = session.get(OAuthToken, PROVIDER)
    if row:
        row.encrypted_token = encrypted
    else:
        session.add(OAuthToken(provider=PROVIDER, encrypted_token=encrypted))


def is_connected(session: Session) -> bool:
    return session.get(OAuthToken, PROVIDER) is not None


def get_credentials(session: Session):
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials

    row = session.get(OAuthToken, PROVIDER)
    if row is None:
        raise GoogleNotConnected("Akun Google belum dihubungkan.")
    try:
        info = json.loads(_fernet().decrypt(row.encrypted_token.encode()))
    except InvalidToken as exc:
        raise GoogleNotConnected("Token Google tidak dapat dibuka (APP_SECRET_KEY berubah?). Hubungkan ulang.") from exc
    creds = Credentials.from_authorized_user_info(info, SCOPES)
    if not creds.valid:
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            _store(session, creds.to_json())
            session.commit()
        else:
            raise GoogleNotConnected("Token Google kedaluwarsa. Hubungkan ulang.")
    return creds


def disconnect(session: Session) -> None:
    row = session.get(OAuthToken, PROVIDER)
    if row:
        session.delete(row)
    session.commit()
