"""Connection housekeeping: retrying the MTU query while BlueZ is busy, and logging drops."""
import asyncio
import logging

from barsys import protocol as p
from barsys.client import BarsysClient


class _Backend:
    def __init__(self, fails, error="[org.bluez.Error.InProgress] In Progress"):
        self.fails, self.error, self.calls = fails, error, 0

    async def _acquire_mtu(self):
        self.calls += 1
        if self.calls <= self.fails:
            raise RuntimeError(self.error)


class _Bleak:
    def __init__(self, backend):
        self._backend, self.mtu_size = backend, 247


def _client(backend, monkeypatch):
    async def no_wait(_s):
        pass
    monkeypatch.setattr("barsys.client.asyncio.sleep", no_wait)
    c = BarsysClient()
    c._client = _Bleak(backend)
    return c


def test_mtu_retries_while_bluez_is_busy(monkeypatch, caplog):
    b = _Backend(fails=2)
    with caplog.at_level(logging.INFO, "barsys.client"):
        asyncio.run(_client(b, monkeypatch)._acquire_mtu())
    assert b.calls == 3 and "MTU 247 on attempt 3" in caplog.text


def test_mtu_gives_up_after_five_tries(monkeypatch, caplog):
    b = _Backend(fails=99)
    asyncio.run(_client(b, monkeypatch)._acquire_mtu())
    assert b.calls == 5 and "still in progress" in caplog.text


def test_other_mtu_errors_are_not_retried(monkeypatch):
    b = _Backend(fails=99, error="NotSupported")
    asyncio.run(_client(b, monkeypatch)._acquire_mtu())
    assert b.calls == 1


def test_disconnects_are_logged_with_the_job(caplog):
    c = BarsysClient()
    c.active_job, c.phase = {"name": "Margarita"}, p.Phase.POURING
    c._on_disconnect(None)
    assert "disconnected after" in caplog.text and "Margarita" in caplog.text
