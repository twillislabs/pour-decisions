import asyncio

from barsys import protocol as p
from barsys.mock import MockBarsysClient


def test_demo_machine_connects_and_plays_a_pour(monkeypatch):
    monkeypatch.setattr("barsys.mock.ML_PER_SECOND", 10_000)

    async def run():
        m = MockBarsysClient()
        seen = []

        async def listen(evt):
            if evt["type"] == "status":
                seen.append(evt["phase"])
        m.subscribe(listen)
        m.start()
        await asyncio.sleep(0)
        assert m.connected and m.state()["device_type"] == "Barsys 360"
        monkeypatch.setattr(asyncio, "sleep", _fast_sleep)
        await m.pour([("A", 30), ("C", 15)], {"name": "Test"})
        await m._job_task
        return m, seen

    m, seen = asyncio.run(run())
    assert m.phase is p.Phase.DONE and m.active_job is None
    assert m.pumps["A"] == m.pumps["C"] == "done"
    assert seen.index("waiting_glass") < seen.index("pouring") < seen.index("remove_glass") < seen.index("done")


_real_sleep = asyncio.sleep


async def _fast_sleep(_s):
    await _real_sleep(0)


def test_demo_machine_cancels(monkeypatch):
    async def run():
        m = MockBarsysClient()
        m.start()
        await asyncio.sleep(0)
        await m.pour([("B", 60)], {"name": "Test"})
        await m.cancel()
        return m

    m = asyncio.run(run())
    assert m.phase is p.Phase.CANCELLED and m.active_job is None
