"""Application configuration with strict production validation."""

from __future__ import annotations

import base64
import binascii
import os
import secrets
from dataclasses import dataclass
from typing import Mapping

from cryptography.fernet import Fernet


@dataclass(frozen=True)
class AppSettings:
    port: int
    app_env: str
    jwt_signing_key: str
    cipher_key: bytes
    ephemeral_keys_generated: bool
    sqlite_path: str
    database_url: str | None
    postgres_ssl: bool
    allowed_origins: tuple[str, ...]
    gemini_api_key: str | None
    gemini_model: str
    rate_limit_max: int
    rate_limit_window_sec: int


def _validate_fernet_key(raw: str) -> bytes:
    cleaned = raw.strip()
    try:
        decoded = base64.urlsafe_b64decode(cleaned.encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise ValueError("ENCRYPTION_KEY must be a valid URL-safe base64 Fernet key") from exc
    if len(decoded) != 32:
        raise ValueError("ENCRYPTION_KEY must decode to exactly 32 bytes")
    # Validate directly with Fernet constructor
    Fernet(cleaned.encode("ascii"))
    return cleaned.encode("ascii")


def load_settings(env: Mapping[str, str] | None = None) -> AppSettings:
    src = os.environ if env is None else env
    app_env = (src.get("APP_ENV") or "development").strip().lower()
    raw_port = (src.get("PORT") or "8000").strip()
    try:
        port = int(raw_port)
    except ValueError:
        port = 8000
    if not (1 <= port <= 65535):
        port = 8000

    raw_jwt = (src.get("JWT_SECRET") or "").strip()
    raw_enc = (src.get("ENCRYPTION_KEY") or "").strip()

    if app_env == "production":
        if len(raw_jwt) < 32:
            raise RuntimeError("JWT_SECRET (>= 32 characters) must be configured when APP_ENV=production")
        if not raw_enc:
            raise RuntimeError("ENCRYPTION_KEY (Fernet 32-byte urlsafe base64 key) must be configured when APP_ENV=production")

    ephemeral = False
    if len(raw_jwt) >= 16:
        jwt_signing_key = raw_jwt
    else:
        jwt_signing_key = secrets.token_hex(32)
        ephemeral = True

    if raw_enc:
        cipher_key = _validate_fernet_key(raw_enc)
    else:
        cipher_key = Fernet.generate_key()
        ephemeral = True

    default_origin = f"http://127.0.0.1:{port}"
    default_origins = f"{default_origin},http://localhost:{port}"
    raw_origins = (src.get("ALLOWED_ORIGINS") or default_origins).strip()
    origins = tuple(o.strip() for o in raw_origins.split(",") if o.strip() and o.strip() != "*")
    if not origins:
        origins = (default_origin,)

    rl_max = max(5, int((src.get("RATE_LIMIT_MAX") or "40").strip() or "40"))
    rl_win = max(5, int((src.get("RATE_LIMIT_WINDOW_SEC") or "60").strip() or "60"))

    return AppSettings(
        port=port,
        app_env=app_env,
        jwt_signing_key=jwt_signing_key,
        cipher_key=cipher_key,
        ephemeral_keys_generated=ephemeral,
        sqlite_path=(src.get("SQLITE_PATH") or "./data/serenemind.db").strip(),
        database_url=(src.get("DATABASE_URL") or "").strip() or None,
        postgres_ssl=(src.get("POSTGRES_SSL") or "false").strip().lower() == "true",
        allowed_origins=origins,
        gemini_api_key=(src.get("GEMINI_API_KEY") or "").strip() or None,
        gemini_model=(src.get("GEMINI_MODEL") or "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite",
        rate_limit_max=rl_max,
        rate_limit_window_sec=rl_win,
    )
