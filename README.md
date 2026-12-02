# SereneMind AI V1 — Encrypted Mental Health & CBT Companion

[![CI Pipeline](https://github.com/Chiru9030/AI-MENTAL-HEALTH-CHATBBOT/actions/workflows/ci.yml/badge.svg)](https://github.com/Chiru9030/AI-MENTAL-HEALTH-CHATBBOT/actions/workflows/ci.yml)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](requirements.txt)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white)](app/api.py)
[![Fernet Encryption](https://img.shields.io/badge/Crypto-Fernet%20AES--128%2BHMAC-10B981)](app/security.py)
[![SQLite WAL / PostgreSQL](https://img.shields.io/badge/Database-SQLite%20WAL%20%7C%20PostgreSQL-4169E1?logo=postgresql&logoColor=white)](app/storage.py)
[![Docker](https://img.shields.io/badge/Docker-Non--Root_UID_1000-2496ED?logo=docker&logoColor=white)](Dockerfile)
[![Kubernetes](https://img.shields.io/badge/Kubernetes-Hardened-326CE5?logo=kubernetes&logoColor=white)](k8s/deployment.yaml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

A privacy-first, production-hardened **Mental Health Companion & Daily Mood Telemetry Platform** built with **Python 3.12**, **FastAPI**, **Fernet AES-128-CBC + HMAC-SHA256 at-rest encryption**, **SQLite WAL / PostgreSQL**, **per-user scrypt + HS256 JWT authentication**, **VADER sentiment + CBT grounding engine**, **deterministic crisis escalation safeguard**, and **Gemini (`gemini-3.5-flash-lite`)** conversational support.

> **Clinical Disclaimer:** SereneMind AI is an automated wellness companion and journaling tool, not a medical device, therapist, or emergency service. Crisis phrases immediately bypass LLM generation to display 24/7 crisis lines (`988`, `741741`, `findahelpline.com`).

---

## Live Demo & Screenshot

![SereneMind AI Live Demo](docs/demo.gif)

![SereneMind AI Workspace](docs/screenshot.png)

---

## Core Architecture

```mermaid
flowchart LR
    UI["jQuery + CSP-Strict Companion Console"] -->|Bearer JWT + TLS| API["FastAPI Router + Rate Limiter"]
    API --> SAFE["Crisis Short-Circuit + VADER CBT Guard"]
    SAFE -->|Safe Turns| LLM["Gemini 3.5 Flash Lite / Offline CBT"]
    API -->|Fernet Encrypt| DB[("SQLite WAL / PostgreSQL")]
```

```text
app/
├── config.py     # Strict production validation (JWT_SECRET >=32 chars, valid Fernet ENCRYPTION_KEY)
├── logger.py     # Structured single-line JSON logger with secret/message redaction
├── security.py   # Salted scrypt hashing, HS256 JWT, Fernet FieldCipher, sliding-window limiter
├── storage.py    # Dual SqliteStorage (WAL + FK) & PostgresStorage (`users`, `messages`, `mood_checkins`)
├── safety.py     # Crisis pattern safeguard, VADER sentiment classifier, CBT grounding library
├── llm_client.py # Gemini (`gemini-3.5-flash-lite`) async REST client + offline CBT fallback
├── api.py        # FastAPI routes, Pydantic validation, strict CORS/CSP headers, /metrics
└── main.py       # Application bootstrap & Uvicorn runner
static/
├── index.html    # CSP-strict clinical safety banner + session console
├── app.js        # XSS-safe jQuery client (`textContent` / DOM builders only)
└── style.css     # Responsive dark theme UI
```

---

## API Endpoints

| Method | Endpoint | Auth | Description |
|---|---|---|---|
| `GET` | `/health`, `/healthz` | Public | Liveness probe |
| `GET` | `/readyz` | Public | Database ping + encryption & AI readiness check |
| `GET` | `/metrics` | Public | Prometheus request, error, turn & crisis counters |
| `POST` | `/api/auth/register` | Public | Register encrypted tenant account (returns JWT) |
| `POST` | `/api/auth/login` | Public | Verify credentials (returns JWT) |
| `GET` | `/api/auth/me` | Bearer JWT | Return current authenticated account profile |
| `POST` | `/api/chat` | Bearer JWT | Safety screen, CBT/Gemini reply, encrypt & store turn |
| `GET` | `/api/history` | Bearer JWT | Decrypt & list authenticated user's conversation history |
| `DELETE` | `/api/history` | Bearer JWT | Delete authenticated user's stored history |
| `POST` | `/api/moods` | Bearer JWT | Save encrypted mood/anxiety/energy daily check-in |
| `GET` | `/api/moods` | Bearer JWT | Decrypt check-ins + average mood telemetry summary |
| `DELETE` | `/api/moods/:id` | Bearer JWT | Remove owned mood check-in |

---

## Setup & Installation

### 1. Local Development
```bash
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pytest -v
python3 -m app.main
# Open http://localhost:8000
```

### 2. Docker & Docker Compose (PostgreSQL 16 + Non-Root Container)
```bash
JWT_SECRET=$(openssl rand -hex 32) \
ENCRYPTION_KEY=$(python3 -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())") \
POSTGRES_PASSWORD=strong_local_pw \
docker compose up --build
```

### 3. Kubernetes, Cloud & VM Deployment
- **Kubernetes**: Apply [`k8s/deployment.yaml`](k8s/deployment.yaml) (ConfigMap, non-root `readOnlyRootFilesystem: true` Deployment, `/healthz` & `/readyz` probes, ClusterIP Service) after provisioning [`k8s/secret.example.yaml`](k8s/secret.example.yaml).
- **Render**: Blueprint defined in [`render.yaml`](render.yaml).
- **Ubuntu VM**: Automated Docker + systemd provisioning script in [`deploy/vm/provision.sh`](deploy/vm/provision.sh).

---

## Environment Variables

See [`.env.example`](.env.example):
- `PORT` (default `8000`), `APP_ENV` (`development` | `production`)
- `JWT_SECRET` (`>=32` chars required in production)
- `ENCRYPTION_KEY` (valid 32-byte URL-safe base64 Fernet key required in production)
- `ALLOWED_ORIGINS`, `RATE_LIMIT_MAX`, `RATE_LIMIT_WINDOW_SEC`
- `SQLITE_PATH` (`./data/serenemind.db`) or `DATABASE_URL` + `POSTGRES_SSL`
- `GEMINI_API_KEY`, `GEMINI_MODEL` (default `gemini-3.5-flash-lite`)

---

## Testing

```bash
pytest -v
```

Automated coverage (`tests/test_app_v1.py`):
- Enforces strict production startup failures on missing `JWT_SECRET` or `ENCRYPTION_KEY`.
- Confirms SQLite rows contain encrypted Fernet ciphertext (zero plaintext leaks) and verifies cross-user tenant isolation.
- Validates deterministic crisis short-circuiting (`988` safety lines without invoking external LLMs) and mocked `gemini-3.5-flash-lite` integration.
- Verifies strict CORS origin enforcement, Pydantic validation, `/readyz`, and `/metrics`.

## License
MIT License — see [LICENSE](LICENSE).
