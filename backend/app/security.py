"""Penguatan keamanan dan monitoring (Fase 3).

- `current_actor`: siapa yang sedang melakukan aksi, untuk audit log.
- `redact()` + `RedactingFilter`: sensor token/kredensial sebelum teks masuk log
  atau tabel error_events.
- `install_middleware()`: request ID, header keamanan, dan penangkap error tak
  terduga (respons 500 tanpa detail internal, kejadian dicatat).
"""

from __future__ import annotations

import logging
import re
import time
import uuid
from contextvars import ContextVar

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

log = logging.getLogger("fira")

current_actor: ContextVar[str] = ContextVar("current_actor", default="system")
current_request_id: ContextVar[str | None] = ContextVar("current_request_id", default=None)

_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer [REDACTED]"),
    (re.compile(r"\beyJ[\w-]{5,}\.[\w-]{5,}\.[\w-]*"), "[REDACTED_JWT]"),
    (re.compile(r"\bsk-ant-[\w-]+"), "[REDACTED_KEY]"),
    (re.compile(r"\bya29\.[\w.-]+"), "[REDACTED_TOKEN]"),
    (re.compile(r"\b1//[\w-]{10,}"), "[REDACTED_TOKEN]"),
    (re.compile(r"\bgAAAAA[\w-]{20,}=*"), "[REDACTED_ENCRYPTED]"),
    (re.compile(r"(?i)(\"?\b(?:access_token|refresh_token|id_token|client_secret|api[_-]?key|password|secret|"
                r"authorization|code|state)\b\"?\s*[:=]\s*\"?)[^\"&\s,}]+"), r"\1[REDACTED]"),
]


def redact(text: object) -> str:
    out = str(text)
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out


class RedactingFilter(logging.Filter):
    """Pasang di handler log agar token tidak pernah tertulis, termasuk dari pustaka pihak ketiga."""

    def filter(self, record: logging.LogRecord) -> bool:
        # Sensor pesan dan setiap argumen tanpa mengubah strukturnya: formatter seperti
        # access log uvicorn membaca record.args sebagai tuple.
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact(a) if isinstance(a, str) else a for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: redact(v) if isinstance(v, str) else v for k, v in record.args.items()}
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        return True


def configure_logging() -> None:
    root = logging.getLogger()
    if not any(isinstance(f, RedactingFilter) for h in root.handlers for f in h.filters):
        if not root.handlers:
            logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
        for h in root.handlers:
            h.addFilter(RedactingFilter())
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        for h in logging.getLogger(name).handlers:
            if not any(isinstance(f, RedactingFilter) for f in h.filters):
                h.addFilter(RedactingFilter())


def record_error(source: str, exc: BaseException | str, *, entity: str | None = None,
                 method: str | None = None, path: str | None = None) -> None:
    """Simpan kejadian error di sesi database terpisah (sesi request mungkin sudah rusak)."""
    from app import db
    from app.models import ErrorEvent

    error_type = type(exc).__name__ if isinstance(exc, BaseException) else "Error"
    message = redact(exc)[:2000] or error_type
    log.error("%s error %s: %s (request_id=%s)", source, error_type, message, current_request_id.get())
    try:
        if db._SessionLocal is None:
            db.init_engine()
        with db._SessionLocal() as s:
            s.add(ErrorEvent(source=source, request_id=current_request_id.get(), method=method, path=path,
                             error_type=error_type, message=message, entity=entity))
            s.commit()
    except Exception:  # pragma: no cover - jangan sampai pencatatan error memicu error baru
        log.exception("Gagal mencatat error_event")


SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}


def install_middleware(app: FastAPI) -> None:
    @app.middleware("http")
    async def guard(request: Request, call_next):
        rid = request.headers.get("x-request-id")
        rid = rid if rid and re.fullmatch(r"[\w-]{1,64}", rid) else uuid.uuid4().hex[:16]
        token = current_request_id.set(rid)
        actor_token = current_actor.set("system")
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception as exc:  # error tak terduga: jangan bocorkan detail ke klien
            record_error("api", exc, method=request.method, path=request.url.path)
            response = JSONResponse(
                {"detail": f"Terjadi kesalahan internal. Kode referensi: {rid}", "request_id": rid}, status_code=500)
        finally:
            current_request_id.reset(token)
            current_actor.reset(actor_token)
        response.headers["X-Request-ID"] = rid
        for k, v in SECURITY_HEADERS.items():
            response.headers.setdefault(k, v)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
            response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
        log.info("%s %s -> %s (%.0f ms, request_id=%s)", request.method, request.url.path,
                 response.status_code, (time.perf_counter() - started) * 1000, rid)
        return response
