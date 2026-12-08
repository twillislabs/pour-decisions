"""The used-cup interlock: the machine pours as soon as it senses a cup, full or not, so after a
drink, a pump run or a stopped pour a new pour must wait until someone confirms a swap."""
import asyncio

import pytest

from barsys import protocol as p
from barsys.client import BarsysClient


def _client():
    c = BarsysClient()
    c._ready = True
    return c


def _replies(c, *texts):
    async def run():
        for t in texts:
            await c._handle_reply(t)
    asyncio.run(run())


def test_finished_drink_leaves_a_cup_until_it_is_lifted():
    c = _client()
    _replies(c, "217,401", "218,1,0", "221,402")
    assert c.cup_used == "drink"
    _replies(c, "221,401")
    assert c.cup_used is None


def test_finished_pump_run_leaves_a_cup():
    c = _client()
    _replies(c, "218,2,0", "227,2,401")
    assert c.cup_used == "pump"


def test_machine_asking_for_an_empty_glass_means_the_tray_is_clear():
    c = _client()
    c.cup_used = "pump"
    _replies(c, "217,402")
    assert c.cup_used is None


class _Sent(BarsysClient):
    @property
    def connected(self):
        return True

    async def send(self, command):
        self.sent = command


def test_stopping_a_pour_resets_pumps_and_flags_the_cup():
    c = _Sent()
    c.pumps.update(A="done", B="active")
    c.phase = p.Phase.POURING
    asyncio.run(c.cancel())
    assert set(c.pumps.values()) == {"idle"} and c.cup_used == "stopped"


def test_cancelling_before_anything_poured_leaves_no_cup():
    c = _Sent()
    c.phase = p.Phase.WAITING_GLASS
    asyncio.run(c.cancel())
    assert c.cup_used is None


@pytest.fixture
def live_machine(app_module, monkeypatch):
    """The app's machine, pretending to be connected and recording what it would send."""
    m = app_module.machine
    monkeypatch.setattr(type(m), "connected", property(lambda self: True))
    sent = []

    async def pour(portions, job):
        sent.append(portions)
        m.active_job, m.phase = job, p.Phase.WAITING_GLASS

    monkeypatch.setattr(m, "pour", pour)
    monkeypatch.setattr(m, "phase", p.Phase.IDLE)
    monkeypatch.setattr(m, "cup_used", None)
    m.sent = sent
    return m


def test_pour_waits_for_a_fresh_cup(client, live_machine):
    live_machine.cup_used = "drink"
    body = {"portions": [{"station": "A", "ml": 30}]}
    r = client.post("/api/pour/custom", json=body)
    assert r.status_code == 428 and "finished drink" in r.json()["detail"]
    assert live_machine.sent == []
    r = client.post("/api/pour/custom", json={**body, "cup_ready": True})
    assert r.status_code == 200 and live_machine.sent and live_machine.cup_used is None


def test_confirming_the_cup_clears_the_warning(client, live_machine):
    live_machine.cup_used = "stopped"
    assert client.post("/api/cup/ready").json()["cup_used"] is None


def test_stop_command_clears_running_pumps(admin, live_machine, monkeypatch):
    async def send(cmd):
        pass
    monkeypatch.setattr(live_machine, "send", send)
    live_machine.pumps = {s: "idle" for s in p.STATIONS} | {"C": "active"}
    live_machine.phase = p.Phase.POURING
    assert admin.post("/api/maint/command", json={"key": "stop"}).status_code == 200
    assert set(live_machine.pumps.values()) == {"idle"} and live_machine.cup_used == "stopped"
