import os

os.environ.setdefault("DATABASE_URL", "postgresql://lab:lab@127.0.0.1:55432/lab")
os.environ.setdefault("JWT_SECRET", "integration-test-secret-value-0123456789")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6399/0")

import time

import pytest
from fastapi.testclient import TestClient

import src.cache as cache
from src.app import app
from src.database import pool
from src.models import users
from src.security import password_digest


class _Pipeline:
    def lpush(self, *args):
        return self

    def ltrim(self, *args):
        return self

    def execute(self):
        return []


class _MemoryCache:
    """Minimal stand-in for the Redis features the app uses in tests."""

    def __init__(self):
        self._counters = {}

    def eval(self, script, numkeys, key, window=60):
        # Mirrors the fixed-window quota: INCR, EXPIRE on first hit.
        now = int(time.time())
        count, expires = self._counters.get(key, (0, now + int(window)))
        if now >= expires:
            count, expires = 0, now + int(window)
        count += 1
        self._counters[key] = (count, expires)
        return count

    def pipeline(self):
        return _Pipeline()

    def blpop(self, *args, **kwargs):
        return None

    def ping(self):
        return True

    def close(self):
        return None


cache.client = _MemoryCache()

ACCOUNTS = {
    "analyst": "analyst",
    "reviewer": "reviewer",
    "reviewer2": "reviewer",
    "reviewer3": "reviewer",
    "reader": "reader",
}
PASSWORD = "Integration-pass-2026!"


@pytest.fixture(scope="session")
def client():
    import psycopg

    try:
        with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=2):
            pass
    except Exception as error:  # pragma: no cover - environment guard
        pytest.skip(f"Integration tests need a PostgreSQL at {os.environ['DATABASE_URL']}: {error}")
    pool.open(wait=True)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="session", autouse=True)
def _accounts(client):
    with pool.connection() as conn:
        # The embedded test database survives between runs; start each session clean.
        conn.execute(
            "TRUNCATE audit_confirmations, audit_slips, audit_items, audit_shifts, audit_events CASCADE")
        for username, role in ACCOUNTS.items():
            if users.by_username(conn, username) is None:
                users.insert(conn, username, role, password_digest(PASSWORD))


_TOKENS = {}


def token(client, username):
    if username in _TOKENS:
        return _TOKENS[username]
    response = client.post("/api/auth/login", json={"username": username, "password": PASSWORD})
    assert response.status_code == 200, response.text
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    _TOKENS[username] = headers
    return headers


def make_shift(client, desk, rate):
    response = client.post(
        "/api/audit/shifts", json={"desk": desk, "sampling_rate": rate}, headers=token(client, "analyst"),
    )
    assert response.status_code == 201, response.text
    return response.json()


def decide(client, shift_id, item_ref, verdict):
    response = client.post(
        "/api/audit/items",
        json={"shift_id": shift_id, "item_ref": item_ref, "proxy_verdict": verdict},
        headers=token(client, "analyst"),
    )
    assert response.status_code == 201, response.text
    return response.json()
