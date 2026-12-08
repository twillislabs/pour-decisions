"""A pretend Barsys 360 for demos, screenshots and UI work without a machine.

Start the server with ``BARSYS_BLE=mock``. It shows as connected, and pours play out
on a timer the way the real machine reports them: wait for a glass, run each pump in
turn, ask for the glass to be taken away, then done. Nothing touches Bluetooth.
"""
from __future__ import annotations

import asyncio

from . import protocol as p
from .client import BarsysClient

DEMO_ADDRESS = "00:00:00:00:00:00"
DEMO_NAME = "BARSYS_360_DEMO"
ML_PER_SECOND = 25   # quicker than the real pumps, so demos don't drag


class MockBarsysClient(BarsysClient):
    def __init__(self) -> None:
        super().__init__(address=DEMO_ADDRESS)
        self._job_task: asyncio.Task | None = None
        self._job_kind = "drink"
        self._up = False

    @property
    def connected(self) -> bool:
        return self._up

    def start(self) -> None:
        self._runner = asyncio.create_task(self._come_up())

    async def _come_up(self) -> None:
        self.name, self.source = DEMO_NAME, "configured"
        self.device_type = p.DeviceType.BARSYS_360
        self._up, self.phase, self.status_text = True, p.Phase.IDLE, "Ready"
        await self._emit("log", dir="sys", text="Connected to the demo machine (no Bluetooth)")
        await self._status()

    async def stop(self) -> None:
        if self._job_task:
            self._job_task.cancel()

    async def reconnect(self) -> None:
        await self._status()

    async def scan(self, seconds: float = 6) -> list[dict]:
        return [{"address": DEMO_ADDRESS, "name": DEMO_NAME, "rssi": -42, "connected": True}]

    async def use(self, address: str, name: str | None = None) -> None:
        await self._status()

    async def forget(self) -> None:
        await self._status()

    async def send(self, command: str) -> None:
        await self._emit("log", dir="tx", text=command)

    def _play(self, portions: list[tuple[str, float]]) -> None:
        if self._job_task:
            self._job_task.cancel()
        self._job_task = asyncio.create_task(self._run_job(portions))

    async def _step(self, phase: p.Phase, text: str, wait: float) -> None:
        self.phase, self.status_text = phase, text
        await self._status()
        await asyncio.sleep(wait)

    async def _run_job(self, portions: list[tuple[str, float]]) -> None:
        await self._step(p.Phase.WAITING_GLASS, "Place your glass", 1.5)
        self.phase, self.status_text = p.Phase.POURING, "Pouring"
        for station, ml in portions:
            self.pumps[station] = "active"
            await self._status()
            await asyncio.sleep(max(ml / ML_PER_SECOND, 0.6))
            self.pumps[station] = "done"
        self.cup_used = "drink" if self._job_kind == "drink" else "pump"
        if self._job_kind == "drink":   # the real machine waits for the glass to be lifted
            await self._step(p.Phase.REMOVE_GLASS, "Take your glass", 1.5)
            self.cup_used = None
        self.active_job = None
        self.phase, self.status_text = p.Phase.DONE, "Enjoy!"
        await self._status()

    async def pour(self, portions: list[tuple[str, float]], job: dict) -> None:
        await self.send(p.build_pour(portions))
        self.pumps = {s: "idle" for s in p.STATIONS}
        self.active_job = job
        self._job_kind = "drink"
        self._play([(s.upper(), ml) for s, ml in portions])

    async def flush(self, station: str, ml: float, job: dict) -> None:
        await self.send(p.build_flush(station, ml))
        self.pumps = {s: "idle" for s in p.STATIONS}
        self.active_job = job
        self._job_kind = "pump"
        self._play([(station.upper(), ml)])

    async def cancel(self) -> None:
        if self._poured_anything():
            self.cup_used = "stopped"
        if self._job_task:
            self._job_task.cancel()
        self.pumps = {s: "idle" for s in p.STATIONS}
        self.active_job = None
        self.phase, self.status_text = p.Phase.CANCELLED, "Cancelled"
        await self._status()
