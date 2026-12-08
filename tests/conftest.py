"""Shared fixtures. The app module is imported once, with Bluetooth off and its data in a
temporary folder; each API test then gets a fresh database swapped in."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

os.environ["BARSYS_BLE"] = "0"
os.environ["BARSYS_DATA"] = tempfile.mkdtemp(prefix="pd-test-")
os.environ["BARSYS_ADMIN_PIN"] = "2468"
os.environ.pop("BARSYS_ADDRESS", None)

from barsys.auth import Auth  # noqa: E402
from barsys.db import Database  # noqa: E402

PIN = "2468"


@pytest.fixture
def db(tmp_path) -> Database:
    d = Database(tmp_path / "test.db")
    d.seed_builtins()
    return d


@pytest.fixture
def app_module(tmp_path, monkeypatch):
    import app as app_mod

    fresh = Database(tmp_path / "api.db")
    fresh.seed_builtins()
    monkeypatch.setattr(app_mod, "db", fresh)
    monkeypatch.setattr(app_mod, "auth", Auth(fresh, PIN))
    return app_mod


@pytest.fixture(scope="session")
def _client():
    # One client for the whole run: the MCP session manager can only be started once.
    import app as app_mod
    from fastapi.testclient import TestClient

    with TestClient(app_mod.app) as c:
        yield c


@pytest.fixture
def client(_client, app_module):
    _client.cookies.clear()
    return _client


@pytest.fixture
def admin(client):
    """A client signed in with the admin PIN (session cookie)."""
    r = client.post("/api/admin/login", json={"pin": PIN})
    assert r.status_code == 200, r.text
    return client


@pytest.fixture
def api_key(admin):
    return admin.post("/api/keys", json={"name": "tests"}).json()["token"]
