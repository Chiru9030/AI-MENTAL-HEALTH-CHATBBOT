"""FastAPI HTTP router, strict CSP/CORS security, Pydantic validation, auth, chat, and mood APIs."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, field_validator

from .config import AppSettings
from .llm_client import HttpPostFn, generate_companion_reply
from .logger import log_event
from .safety import CLINICAL_DISCLAIMER, assess_message
from .security import FieldCipher, SlidingWindowLimiter, hash_password, issue_jwt, verify_jwt, verify_password
from .storage import StorageBackend

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class RegisterPayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str = Field(..., min_length=2, max_length=100)

    @field_validator("email", "full_name", mode="before")
    @classmethod
    def _strip_fields(cls, v: Any) -> Any:
        return v.strip() if isinstance(v, str) else v

    @field_validator("password")
    @classmethod
    def _password_non_blank(cls, v: str) -> str:
        if len(v.strip()) < 8:
            raise ValueError("Password must contain at least 8 non-whitespace characters")
        return v

    @field_validator("email")
    @classmethod
    def _valid_email(cls, v: str) -> str:
        if not _EMAIL_RE.match(v):
            raise ValueError("Invalid email address format")
        return v.lower()


class LoginPayload(BaseModel):
    email: str = Field(..., min_length=5, max_length=254)
    password: str = Field(..., min_length=1, max_length=128)


class ChatPayload(BaseModel):
    message: str = Field(..., min_length=1, max_length=2000)


class MoodPayload(BaseModel):
    mood_score: int = Field(..., ge=1, le=10)
    anxiety_score: int = Field(..., ge=1, le=10)
    energy_score: int = Field(..., ge=1, le=10)
    tags: list[str] = Field(default_factory=list, max_length=10)
    note: str = Field(default="", max_length=1000)


class MetricsState:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.requests_total = 0
        self.errors_total = 0
        self.chat_turns_total = 0
        self.crisis_escalations_total = 0
        self.mood_checkins_total = 0

    def inc_request(self, status_code: int) -> None:
        with self._lock:
            self.requests_total += 1
            if status_code >= 400:
                self.errors_total += 1


def create_app(
    settings: AppSettings,
    storage: StorageBackend,
    *,
    post_json: HttpPostFn | None = None,
) -> FastAPI:
    app = FastAPI(title="SereneMind AI V1", version="1.0.0", docs_url="/api/docs", openapi_url="/api/openapi.json")
    cipher = FieldCipher(settings.cipher_key)
    limiter = SlidingWindowLimiter(settings.rate_limit_max, settings.rate_limit_window_sec)
    metrics = MetricsState()
    allowed_origin_set = set(settings.allowed_origins)

    if settings.ephemeral_keys_generated:
        log_event("warn", "ephemeral_dev_keys_active", env=settings.app_env)

    @app.middleware("http")
    async def security_and_cors_middleware(request: Request, call_next: Any) -> Response:
        origin = request.headers.get("origin")
        if request.method == "OPTIONS":
            if origin and origin in allowed_origin_set:
                resp = Response(status_code=204)
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Methods"] = "GET,POST,DELETE,OPTIONS"
                resp.headers["Access-Control-Allow-Headers"] = "Content-Type,Authorization"
                return resp
            return JSONResponse({"detail": "Origin not allowed"}, status_code=403)

        response: Response = await call_next(request)
        metrics.inc_request(response.status_code)

        if origin:
            if origin in allowed_origin_set:
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers["Vary"] = "Origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' https://code.jquery.com; "
            "style-src 'self' 'unsafe-inline'; connect-src 'self'"
        )
        return response

    def require_user(
        request: Request,
        authorization: str | None = Header(default=None),
    ) -> str:
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(status_code=401, detail="Missing or invalid Bearer token")
        token = authorization[7:].strip()
        try:
            payload = verify_jwt(token, settings.jwt_signing_key)
        except ValueError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc
        user_id = str(payload["sub"])
        user = storage.get_user_by_id(user_id)
        if not user:
            raise HTTPException(status_code=401, detail="User session not found")
        allowed, retry_after = limiter.allow(f"user:{user.id}")
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded",
                headers={"Retry-After": str(retry_after)},
            )
        return user.id

    def check_public_rate_limit(request: Request) -> None:
        fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        client_host = fwd or (request.client.host if request.client else "unknown")
        allowed, retry_after = limiter.allow(f"ip:{client_host}")
        if not allowed:
            raise HTTPException(
                status_code=429,
                detail="Rate limit exceeded",
                headers={"Retry-After": str(retry_after)},
            )

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @app.get("/static/app.js", include_in_schema=False)
    def serve_app_js() -> FileResponse:
        return FileResponse(STATIC_DIR / "app.js", media_type="application/javascript")

    @app.get("/static/style.css", include_in_schema=False)
    def serve_style_css() -> FileResponse:
        return FileResponse(STATIC_DIR / "style.css", media_type="text/css")

    @app.get("/healthz")
    @app.get("/health")
    def healthz() -> dict[str, Any]:
        return {"status": "ok", "service": "serenemind-ai", "version": "1.0.0"}

    @app.get("/readyz")
    def readyz() -> Response:
        try:
            storage.ping()
        except Exception as exc:
            log_event("error", "readiness_db_failed", error=str(exc))
            return JSONResponse({"status": "unready", "storage": "error"}, status_code=503)
        return JSONResponse(
            {
                "status": "ready",
                "storage": "ok",
                "encryption": "fernet-aes128-hmac",
                "ai_mode": f"gemini:{settings.gemini_model}" if settings.gemini_api_key else "deterministic-cbt",
            },
            status_code=200,
        )

    @app.get("/metrics", response_class=PlainTextResponse)
    def prometheus_metrics() -> str:
        return "\n".join(
            [
                "# HELP serenemind_requests_total Total HTTP requests processed",
                "# TYPE serenemind_requests_total counter",
                f"serenemind_requests_total {metrics.requests_total}",
                "# HELP serenemind_errors_total Total 4xx/5xx responses",
                "# TYPE serenemind_errors_total counter",
                f"serenemind_errors_total {metrics.errors_total}",
                "# HELP serenemind_chat_turns_total Total encrypted chat turns saved",
                "# TYPE serenemind_chat_turns_total counter",
                f"serenemind_chat_turns_total {metrics.chat_turns_total}",
                "# HELP serenemind_crisis_escalations_total Total crisis safeguard escalations",
                "# TYPE serenemind_crisis_escalations_total counter",
                f"serenemind_crisis_escalations_total {metrics.crisis_escalations_total}",
                "# HELP serenemind_mood_checkins_total Total encrypted mood check-ins saved",
                "# TYPE serenemind_mood_checkins_total counter",
                f"serenemind_mood_checkins_total {metrics.mood_checkins_total}",
                "",
            ]
        )

    @app.post("/api/auth/register", status_code=201)
    def register(payload: RegisterPayload, _rl: None = Depends(check_public_rate_limit)) -> dict[str, Any]:
        email = payload.email.strip().lower()
        if storage.get_user_by_email(email):
            raise HTTPException(status_code=409, detail="Email is already registered")
        try:
            user = storage.create_user(email, payload.full_name, hash_password(payload.password))
        except Exception as exc:
            err_msg = str(exc).lower()
            if isinstance(exc, sqlite3.IntegrityError) or "unique" in err_msg or "duplicate key" in err_msg:
                raise HTTPException(status_code=409, detail="Email is already registered") from exc
            raise
        token = issue_jwt(user.id, user.email, settings.jwt_signing_key)
        log_event("info", "user_registered", userId=user.id)
        return {
            "token": token,
            "user": {"id": user.id, "email": user.email, "full_name": user.full_name, "created_at": user.created_at},
        }

    @app.post("/api/auth/login")
    def login(payload: LoginPayload, _rl: None = Depends(check_public_rate_limit)) -> dict[str, Any]:
        user = storage.get_user_by_email(payload.email)
        if not user or not verify_password(payload.password, user.password_hash):
            raise HTTPException(status_code=401, detail="Invalid email or password")
        token = issue_jwt(user.id, user.email, settings.jwt_signing_key)
        return {
            "token": token,
            "user": {"id": user.id, "email": user.email, "full_name": user.full_name, "created_at": user.created_at},
        }

    @app.get("/api/auth/me")
    def get_me(user_id: str = Depends(require_user)) -> dict[str, Any]:
        user = storage.get_user_by_id(user_id)
        if not user:
            raise HTTPException(status_code=401, detail="User not found")
        return {"user": {"id": user.id, "email": user.email, "full_name": user.full_name, "created_at": user.created_at}}

    @app.post("/api/chat", status_code=201)
    async def chat_turn(payload: ChatPayload, user_id: str = Depends(require_user)) -> dict[str, Any]:
        started = time.monotonic()
        clean_msg = payload.message.strip()
        if not clean_msg:
            raise HTTPException(status_code=400, detail="Message cannot be blank")

        assessment = assess_message(clean_msg)
        prior_rows = storage.list_messages(user_id, limit=20)
        recent_pairs = [(cipher.decrypt_text(r.user_cipher), cipher.decrypt_text(r.bot_cipher)) for r in prior_rows[-4:]]

        reply = await generate_companion_reply(
            clean_msg,
            assessment,
            recent_pairs,
            gemini_api_key=settings.gemini_api_key,
            gemini_model=settings.gemini_model,
            post_json=post_json,
        )

        saved = storage.save_message(
            user_id=user_id,
            user_cipher=cipher.encrypt_text(clean_msg),
            bot_cipher=cipher.encrypt_text(reply.text),
            emotion=assessment.emotion,
            crisis=assessment.crisis_detected,
            source=reply.source,
        )
        metrics.chat_turns_total += 1
        if assessment.crisis_detected:
            metrics.crisis_escalations_total += 1

        latency_ms = round((time.monotonic() - started) * 1000, 1)
        log_event("info", "chat_turn_completed", userId=user_id, emotion=assessment.emotion, crisis=assessment.crisis_detected, source=reply.source, latency_ms=latency_ms)

        return {
            "id": saved.id,
            "response": reply.text,
            "emotion": assessment.emotion,
            "sentiment_compound": assessment.sentiment_compound,
            "crisis": assessment.crisis_detected,
            "grounding_exercise": assessment.grounding_exercise,
            "source": reply.source,
            "provider": reply.provider,
            "disclaimer": CLINICAL_DISCLAIMER,
            "created_at": saved.created_at,
        }

    @app.get("/api/history")
    def get_history(user_id: str = Depends(require_user), limit: int = 50) -> dict[str, Any]:
        rows = storage.list_messages(user_id, limit=limit)
        items = [
            {
                "id": r.id,
                "user_message": cipher.decrypt_text(r.user_cipher),
                "bot_response": cipher.decrypt_text(r.bot_cipher),
                "emotion": r.emotion,
                "crisis": r.crisis,
                "source": r.source,
                "created_at": r.created_at,
            }
            for r in rows
        ]
        return {"history": items}

    @app.delete("/api/history")
    def clear_history(user_id: str = Depends(require_user)) -> dict[str, Any]:
        deleted = storage.clear_messages(user_id)
        log_event("info", "chat_history_cleared", userId=user_id, deleted=deleted)
        return {"ok": True, "deleted": deleted}

    @app.post("/api/moods", status_code=201)
    def create_mood(payload: MoodPayload, user_id: str = Depends(require_user)) -> dict[str, Any]:
        clean_tags = [t.strip()[:32] for t in payload.tags if t.strip()][:10]
        note_text = payload.note.strip()
        row = storage.save_mood(
            user_id=user_id,
            mood_score=payload.mood_score,
            anxiety_score=payload.anxiety_score,
            energy_score=payload.energy_score,
            tags=clean_tags,
            note_cipher=cipher.encrypt_text(note_text),
        )
        metrics.mood_checkins_total += 1
        return {
            "checkin": {
                "id": row.id,
                "mood_score": row.mood_score,
                "anxiety_score": row.anxiety_score,
                "energy_score": row.energy_score,
                "tags": row.tags,
                "note": note_text,
                "created_at": row.created_at,
            }
        }

    @app.get("/api/moods")
    def list_moods(user_id: str = Depends(require_user), limit: int = 30) -> dict[str, Any]:
        rows = storage.list_moods(user_id, limit=limit)
        items = [
            {
                "id": r.id,
                "mood_score": r.mood_score,
                "anxiety_score": r.anxiety_score,
                "energy_score": r.energy_score,
                "tags": r.tags,
                "note": cipher.decrypt_text(r.note_cipher),
                "created_at": r.created_at,
            }
            for r in rows
        ]
        avg_mood = round(sum(i["mood_score"] for i in items) / len(items), 1) if items else None
        return {"checkins": items, "summary": {"count": len(items), "average_mood": avg_mood}}

    @app.delete("/api/moods/{mood_id}")
    def remove_mood(mood_id: str, user_id: str = Depends(require_user)) -> dict[str, Any]:
        if not storage.delete_mood(mood_id, user_id):
            raise HTTPException(status_code=404, detail="Mood check-in not found")
        return {"ok": True, "id": mood_id}

    return app
