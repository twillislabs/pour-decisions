"""Async BLE client for a Barsys machine, with auto-discovery and auto-reconnect."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Awaitable, Callable

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

from . import protocol as p

log = logging.getLogger("barsys.client")

Listener = Callable[[dict], Awaitable[None]]


class BarsysClient:
    def __init__(self, address: str | None = None, name_prefix: str = "BARSYS"):
        self.address = address
        self.name_prefix = name_prefix.upper()
        self.name: str | None = None
        self.device_type = p.DeviceType.UNKNOWN
        self._client: BleakClient | None = None
        self._ready = False
        self._write_lock = asyncio.Lock()
        self._listeners: list[Listener] = []
        self._runner: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.phase = p.Phase.IDLE
        self.status_text = "Not connected"
        self.active_job: dict | None = None
        self.pumps: dict[str, str] = {s: "idle" for s in p.STATIONS}   # idle | active | done
        self.log: deque[dict] = deque(maxlen=200)

    # ---- events --------------------------------------------------------------
    def subscribe(self, fn: Listener) -> None:
        self._listeners.append(fn)

    def unsubscribe(self, fn: Listener) -> None:
        if fn in self._listeners:
            self._listeners.remove(fn)

    async def _emit(self, kind: str, **data) -> None:
        evt = {"type": kind, "ts": time.time(), **data}
        if kind == "log":
            self.log.append(evt)
        for fn in list(self._listeners):
            try:
                await fn(evt)
            except Exception:  # a dead websocket must not break the BLE loop
                log.exception("listener failed")

    async def _status(self) -> None:
        await self._emit("status", **self.state())

    def state(self) -> dict:
        return {
            "connected": self.connected,
            "name": self.name,
            "address": self.address,
            "device_type": self.device_type.value,
            "phase": self.phase.value,
            "status_text": self.status_text,
            "job": self.active_job,
            "pumps": self.pumps,
        }

    @property
    def connected(self) -> bool:
        return bool(self._ready and self._client and self._client.is_connected)

    # ---- lifecycle -----------------------------------------------------------
    def start(self) -> None:
        self._runner = asyncio.create_task(self._run_forever())

    async def stop(self) -> None:
        self._stop.set()
        if self._runner:
            self._runner.cancel()
        if self._client:
            await self._client.disconnect()

    async def reconnect(self) -> None:
        """Drop the BLE link; the run loop reconnects on its own."""
        await self._emit("log", dir="sys", text="Manual reconnect requested")
        if self._client and self._client.is_connected:
            await self._client.disconnect()

    async def _find(self) -> BLEDevice | None:
        if self.address:
            return await BleakScanner.find_device_by_address(self.address, timeout=10)
        return await BleakScanner.find_device_by_filter(
            lambda d, adv: (adv.local_name or d.name or "").upper().startswith(self.name_prefix)
            or p.NUS_SERVICE in [u.lower() for u in adv.service_uuids],
            timeout=10,
        )

    async def _run_forever(self) -> None:
        backoff = 2
        while not self._stop.is_set():
            try:
                self.status_text = "Searching for machine..."
                await self._status()
                dev = await self._find()
                if not dev:
                    raise RuntimeError("machine not found")
                await self._connect(dev)
                backoff = 2
                while self.connected and not self._stop.is_set():
                    await asyncio.sleep(1)
            except asyncio.CancelledError:
                return
            except Exception as e:
                log.warning("BLE: %s", e)
                await self._emit("log", dir="sys", text=f"Connection problem: {e}")
            self.status_text = "Disconnected, retrying..."
            await self._status()
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30)

    async def _connect(self, dev: BLEDevice) -> None:
        self._ready = False
        self._client = BleakClient(dev, timeout=20, disconnected_callback=lambda _: None)
        await self._client.connect()
        # BlueZ negotiates MTU on connect but bleak reports 23 until asked; NUS notify
        # supports AcquireNotify, which reveals the real value. Commands are ~35 bytes.
        try:
            await self._client._backend._acquire_mtu()  # type: ignore[attr-defined]
        except Exception as e:
            log.info("MTU acquire failed: %s", e)
        await self._client.start_notify(p.NUS_NOTIFY, self._on_notify)
        self.address = dev.address
        self.name = dev.name
        self.device_type = p.device_type(dev.name)
        self._ready = True
        self.phase = p.Phase.IDLE
        self.status_text = "Ready"
        await self._emit("log", dir="sys",
                         text=f"Connected to {dev.name} ({self.device_type.value}), MTU {self._client.mtu_size}")
        await self._status()

    # ---- I/O -----------------------------------------------------------------
    def _on_notify(self, _char, data: bytearray) -> None:
        text = p.clean_reply(bytes(data))
        if text:
            asyncio.get_running_loop().create_task(self._handle_reply(text))

    async def _handle_reply(self, text: str) -> None:
        reply = p.parse_reply(text)
        await self._emit("log", dir="rx", text=text, meaning=reply.text)
        ev = p.station_event(text)
        if ev and ev.state in ("active", "done") and not self._cancelling:
            if ev.state == "active":
                for k, v in self.pumps.items():
                    if v == "active":
                        self.pumps[k] = "done"
            self.pumps[ev.station] = ev.state
            await self._status()
        if text in ("DATA Flushed", "202,401", "202,409"):
            self.pumps = {s: "idle" for s in p.STATIONS}
            await self._status()
        if self._cancelling:
            # After 202 the machine replays glass/remove/flush messages; keep showing "cancelled".
            if text in ("DATA Flushed", "200,401"):
                self._cancelling = False
            return
        if reply.phase is p.Phase.IDLE and self.phase in (p.Phase.DONE, p.Phase.CANCELLED):
            return  # keep the "enjoy!" / "cancelled" message until someone dismisses it
        if reply.phase is not None:
            self.phase = reply.phase
            self.status_text = reply.text
            if reply.phase in (p.Phase.DONE, p.Phase.CANCELLED):
                self.active_job = None
            await self._status()

    async def send(self, command: str) -> None:
        if not self.connected:
            raise ConnectionError("machine is not connected")
        payload = command.encode("ascii")
        max_len = self._client.mtu_size - 3
        if len(payload) > max_len:
            # Mirrors the app sending each command as one write; BlueZ falls back to a
            # long write if the MTU is small, which the firmware should accept.
            log.info("command %d bytes > MTU payload %d, using long write", len(payload), max_len)
        async with self._write_lock:
            await self._client.write_gatt_char(p.NUS_WRITE, payload, response=True)
        await self._emit("log", dir="tx", text=command)

    # ---- high level ----------------------------------------------------------
    async def pour(self, portions: list[tuple[str, float]], job: dict) -> None:
        cmd = p.build_pour(portions)
        self.pumps = {s: "idle" for s in p.STATIONS}
        self.active_job = job
        self.phase = p.Phase.WAITING_GLASS
        self.status_text = "Sent to machine, place your glass"
        await self.send(cmd)
        await self._status()

    async def flush(self, station: str, ml: float, job: dict) -> None:
        self.pumps = {s: "idle" for s in p.STATIONS}
        self.active_job = job
        self.phase = p.Phase.WAITING_GLASS
        self.status_text = f"Pump {station} sent, place a glass or container"
        await self.send(p.build_flush(station, ml))
        await self._status()

    async def cancel(self) -> None:
        self._cancelling = True
        await self.send(p.CMD_CANCEL_RESET)
        asyncio.get_running_loop().call_later(10, self._end_cancel)
        self.active_job = None
        self.phase = p.Phase.CANCELLED
        self.status_text = "Cancelled"
        await self._status()

    def _end_cancel(self) -> None:
        self._cancelling = False

    async def pause(self) -> None:
        await self.send(p.CMD_PAUSE)

    async def reset_idle(self) -> None:
        self.active_job = None
        self.phase = p.Phase.IDLE
        self.status_text = "Ready" if self.connected else "Not connected"
        await self._status()
