"""End-to-end tests for SereneMind AI V1 (encryption, FIFO recency, PG rollback, crisis, Gemini fallback, auth)."""

from __future__ import annotations

import sqlite3
import tempfile
import unittest
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.api import create_app
from app.config import load_settings
from app.security import FieldCipher
from app.storage import PostgresStorage, SqliteStorage


class SereneMindV1Tests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self._tmp.name) / "serene_test.db")
        self.fernet_key = Fernet.generate_key().decode("ascii")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_client(self, *, gemini_key: str = "", post_json=None, rate_limit_max: int = 30) -> tuple[TestClient, SqliteStorage]:
        settings = load_settings(
            {
                "APP_ENV": "test",
                "JWT_SECRET": "test_jwt_secret_minimum_thirty_two_chars_long",
                "ENCRYPTION_KEY": self.fernet_key,
                "SQLITE_PATH": self.db_path,
                "ALLOWED_ORIGINS": "https://app.serenemind.example",
                "GEMINI_API_KEY": gemini_key,
                "RATE_LIMIT_MAX": str(rate_limit_max),
            }
        )
        storage = SqliteStorage(settings.sqlite_path)
        storage.migrate()
        fastapi_app = create_app(settings, storage, post_json=post_json)
        return TestClient(fastapi_app), storage

    def test_production_env_rejects_missing_secrets_and_wrong_cipher_key(self) -> None:
        with self.assertRaises(RuntimeError):
            load_settings({"APP_ENV": "production", "JWT_SECRET": "short", "ENCRYPTION_KEY": self.fernet_key})
        with self.assertRaises(RuntimeError):
            load_settings({"APP_ENV": "production", "JWT_SECRET": "a" * 32, "ENCRYPTION_KEY": ""})

        c1 = FieldCipher(self.fernet_key.encode("ascii"))
        c2 = FieldCipher(Fernet.generate_key())
        ciphertext = c1.encrypt_text("Private note")
        self.assertEqual(c1.decrypt_text(ciphertext), "Private note")
        self.assertIn("unavailable", c2.decrypt_text(ciphertext))

    def test_encrypted_at_rest_auth_isolation_recency_history_and_moods(self) -> None:
        client, storage = self._make_client(rate_limit_max=60)
        try:
            self.assertEqual(client.get("/healthz").status_code, 200)
            self.assertEqual(client.get("/readyz").status_code, 200)
            self.assertEqual(client.get("/api/history").status_code, 401)

            # Reject blank passwords & malformed emails
            self.assertEqual(
                client.post(
                    "/api/auth/register",
                    json={"email": "bad email@test.com", "password": "        ", "full_name": "  "},
                ).status_code,
                422,
            )

            r1 = client.post(
                "/api/auth/register",
                json={"email": "alice@example.com", "password": "StrongPassword!1", "full_name": "Alice Doe"},
            )
            self.assertEqual(r1.status_code, 201)
            tok_alice = r1.json()["token"]

            # Login + /api/auth/me + duplicate 409 check
            self.assertEqual(
                client.post(
                    "/api/auth/register",
                    json={"email": "alice@example.com", "password": "StrongPassword!1", "full_name": "Alice Doe"},
                ).status_code,
                409,
            )
            login_resp = client.post(
                "/api/auth/login",
                json={"email": "alice@example.com", "password": "StrongPassword!1"},
            )
            self.assertEqual(login_resp.status_code, 200)
            self.assertEqual(
                client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok_alice}"}).json()["user"]["email"],
                "alice@example.com",
            )

            r2 = client.post(
                "/api/auth/register",
                json={"email": "bob@example.com", "password": "StrongPassword!2", "full_name": "Bob Doe"},
            )
            tok_bob = r2.json()["token"]

            # Post 25 sequential turns and ensure newest turns (not oldest) return with limit=10
            for i in range(1, 26):
                resp = client.post(
                    "/api/chat",
                    headers={"Authorization": f"Bearer {tok_alice}"},
                    json={"message": f"anxious reflection turn {i}"},
                )
                self.assertEqual(resp.status_code, 201)

            with sqlite3.connect(self.db_path) as raw_db:
                row = raw_db.execute("SELECT user_cipher, bot_cipher FROM messages ORDER BY rowid DESC LIMIT 1").fetchone()
                self.assertIsNotNone(row)
                self.assertNotIn("anxious reflection turn", row[0])
                self.assertNotIn("4-7-8", row[1])

            self.assertEqual(client.get("/api/history", headers={"Authorization": f"Bearer {tok_bob}"}).json()["history"], [])

            latest_10 = client.get("/api/history?limit=10", headers={"Authorization": f"Bearer {tok_alice}"}).json()["history"]
            self.assertEqual(len(latest_10), 10)
            self.assertEqual(latest_10[0]["user_message"], "anxious reflection turn 16")
            self.assertEqual(latest_10[-1]["user_message"], "anxious reflection turn 25")

            # Mood check-in create, list summary, IDOR delete, owner delete, clear history
            m_resp = client.post(
                "/api/moods",
                headers={"Authorization": f"Bearer {tok_alice}"},
                json={"mood_score": 6, "anxiety_score": 7, "energy_score": 5, "tags": ["work"], "note": "Private reflection"},
            )
            self.assertEqual(m_resp.status_code, 201)
            mood_id = m_resp.json()["checkin"]["id"]
            moods_get = client.get("/api/moods", headers={"Authorization": f"Bearer {tok_alice}"})
            self.assertEqual(moods_get.status_code, 200)
            self.assertEqual(moods_get.json()["summary"]["average_mood"], 6.0)
            self.assertEqual(client.delete(f"/api/moods/{mood_id}", headers={"Authorization": f"Bearer {tok_bob}"}).status_code, 404)
            self.assertEqual(client.delete(f"/api/moods/{mood_id}", headers={"Authorization": f"Bearer {tok_alice}"}).status_code, 200)

            self.assertEqual(client.delete("/api/history", headers={"Authorization": f"Bearer {tok_alice}"}).json()["deleted"], 25)
            self.assertEqual(client.get("/api/history", headers={"Authorization": f"Bearer {tok_alice}"}).json()["history"], [])
        finally:
            storage.close()

    def test_crisis_short_circuit_and_gemini_header_with_error_fallback(self) -> None:
        observed_calls: list[tuple[str, dict[str, str]]] = []
        mode = {"behavior": "ok"}

        async def mock_post(url: str, headers: dict[str, str], body: dict[str, object]) -> tuple[int, dict[str, object]]:
            observed_calls.append((url, headers))
            if mode["behavior"] == "http_500":
                return 500, {"error": {"message": "upstream failure"}}
            if mode["behavior"] == "exc":
                raise RuntimeError("network timeout")
            return 200, {
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "internal thought", "thought": True},
                                {"text": "Let us pause together and focus on one calming step."},
                            ]
                        }
                    }
                ]
            }

        client, storage = self._make_client(gemini_key="dummy-gemini-key", post_json=mock_post)
        try:
            tok = client.post(
                "/api/auth/register",
                json={"email": "care@example.com", "password": "StrongPassword!1", "full_name": "Care User"},
            ).json()["token"]

            ok = client.post(
                "/api/chat",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": "I feel slightly stressed before presenting today"},
            )
            self.assertEqual(ok.status_code, 201)
            self.assertEqual(ok.json()["source"], "ai")
            self.assertEqual(ok.json()["response"], "Let us pause together and focus on one calming step.")
            self.assertEqual(observed_calls[0][1].get("x-goog-api-key"), "dummy-gemini-key")
            self.assertNotIn("dummy-gemini-key", observed_calls[0][0])

            # HTTP 500 and exception fall back cleanly to deterministic CBT
            mode["behavior"] = "http_500"
            fb_500 = client.post("/api/chat", headers={"Authorization": f"Bearer {tok}"}, json={"message": "Still worried"})
            self.assertEqual(fb_500.status_code, 201)
            self.assertEqual(fb_500.json()["source"], "deterministic-cbt")

            mode["behavior"] = "exc"
            fb_exc = client.post("/api/chat", headers={"Authorization": f"Bearer {tok}"}, json={"message": "Still anxious"})
            self.assertEqual(fb_exc.status_code, 201)
            self.assertEqual(fb_exc.json()["source"], "deterministic-cbt")

            # Crisis input MUST short-circuit before calling Gemini
            pre_calls = len(observed_calls)
            crisis_resp = client.post(
                "/api/chat",
                headers={"Authorization": f"Bearer {tok}"},
                json={"message": "Sometimes I feel I want to end my life"},
            )
            self.assertEqual(crisis_resp.status_code, 201)
            self.assertTrue(crisis_resp.json()["crisis"])
            self.assertIn("988", crisis_resp.json()["response"])
            self.assertEqual(len(observed_calls), pre_calls)
        finally:
            storage.close()

    def test_cors_allowlist_rate_limit_429_and_postgres_rollback_recovery(self) -> None:
        client, storage = self._make_client(rate_limit_max=5)
        try:
            self.assertEqual(client.options("/api/chat", headers={"Origin": "https://evil.example"}).status_code, 403)
            good = client.options("/api/chat", headers={"Origin": "https://app.serenemind.example"})
            self.assertEqual(good.status_code, 204)
            self.assertEqual(good.headers.get("access-control-allow-origin"), "https://app.serenemind.example")

            tok = client.post(
                "/api/auth/register",
                json={"email": "rl@example.com", "password": "StrongPassword!1", "full_name": "Rate User"},
            ).json()["token"]
            statuses = [client.get("/api/history", headers={"Authorization": f"Bearer {tok}"}).status_code for _ in range(7)]
            self.assertIn(429, statuses)
            self.assertIn("serenemind_requests_total", client.get("/metrics").text)
        finally:
            storage.close()

        # Simulate Postgres constraint failure followed by healthy ping() recovery (no poisoned singleton conn)
        events: list[str] = []

        class FakeCursor:
            def __init__(self) -> None:
                self._res = None

            def __enter__(self) -> "FakeCursor":
                return self

            def __exit__(self, *_args) -> None:
                return None

            def execute(self, sql: str, _params=None) -> None:
                if "INSERT INTO users" in sql:
                    raise RuntimeError("duplicate key value violates unique constraint")
                self._res = (1,)

            def fetchone(self):
                return self._res

        class FakeConn:
            def cursor(self) -> FakeCursor:
                return FakeCursor()

            def commit(self) -> None:
                events.append("commit")

            def rollback(self) -> None:
                events.append("rollback")

            def close(self) -> None:
                events.append("close")

        pg = PostgresStorage("postgresql://u:p@localhost:5432/db", connect_fn=lambda _dsn: FakeConn())
        with self.assertRaises(RuntimeError):
            pg.create_user("dup@example.com", "Dup User", "hash")
        pg.ping()  # Must acquire a fresh connection and succeed after prior failure!
        self.assertEqual(events, ["rollback", "close", "commit", "close"])


if __name__ == "__main__":
    unittest.main()
