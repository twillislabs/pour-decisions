"""Async BLE client for a Barsys machine, with auto-discovery and auto-reconnect."""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from collections.abc import Awaitable, Callable

from bleak import BleakClient, BleakScanner
from bleak.backends.device import BLEDevice

from . import protocol as p

log = logging.getLogger("barsys.client")

Listener = Callable[[dict], Awaitable[None]]


class BarsysClient:
    def __init__(self, address: str | None = None, name_prefix: str = "BARSYS",
                 remembered: dict | None = None, on_remember: Callable[[dict | None], None] | None = None):
        # Which machine to use, in order: one picked or remembered in the app, the
        # BARSYS_ADDRESS setting, or else the first machine that advertises as a Barsys.
        self.configured = address
        self.remembered = remembered or None
        self.on_remember = on_remember
        self.address = (self.remembered or {}).get("address") or address
        self.source = "remembered" if self.remembered else "configured" if address else "auto"
        self._scan_lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self.last_seen: float | None = None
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
        # Why a used cup may be on the tray ("drink" | "pump" | "stopped"), or None if it's clear.
        # The machine pours as soon as it senses anything on the tray, full or not, so a new pour
        # must wait until someone confirms the cup was swapped (or the machine reports it lifted).
        self.cup_used: str | None = None
        self._cancelling = False   # after a reset the machine replays old messages; ignore them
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
            "source": self.source,
            "configured": self.configured,
            "device_type": self.device_type.value,
            "phase": self.phase.value,
            "status_text": self.status_text,
            "job": self.active_job,
            "pumps": self.pumps,
            "cup_used": self.cup_used,
        }

    def _poured_anything(self) -> bool:
        return any(v != "idle" for v in self.pumps.values()) or self.phase in (p.Phase.POURING, p.Phase.PAUSED)

    async def cup_swapped(self) -> None:
        """Someone confirmed an empty cup is on the tray."""
        if self.cup_used:
            self.cup_used = None
            await self._status()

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

    def _is_barsys(self, d, adv) -> bool:
        return ((adv.local_name or d.name or "").upper().startswith(self.name_prefix)
                or p.NUS_SERVICE in [u.lower() for u in adv.service_uuids])

    async def _find(self) -> BLEDevice | None:
        async with self._scan_lock:
            if self.address:
                return await BleakScanner.find_device_by_address(self.address, timeout=8)
            return await BleakScanner.find_device_by_filter(self._is_barsys, timeout=8)

    # ---- choosing a machine ----------------------------------------------------
    async def scan(self, seconds: float = 6) -> list[dict]:
        """Look for nearby Barsys machines. The connected one is listed even if it has
        stopped advertising (machines usually go quiet while connected)."""
        async with self._scan_lock:
            found = await BleakScanner.discover(timeout=seconds, return_adv=True)
        out = []
        for dev, adv in found.values():
            if self._is_barsys(dev, adv):
                out.append({"address": dev.address, "name": adv.local_name or dev.name or "Barsys",
                            "rssi": adv.rssi, "connected": self.connected and dev.address == self.address})
        if self.connected and not any(x["address"] == self.address for x in out):
            out.append({"address": self.address, "name": self.name or "Barsys", "rssi": None, "connected": True})
        out.sort(key=lambda x: (not x["connected"], -(x["rssi"] if x["rssi"] is not None else -999)))
        return out

    async def use(self, address: str, name: str | None = None) -> None:
        """Switch to a specific machine and remember it."""
        address = address.upper()
        changed = address != self.address
        self.address, self.source = address, "chosen"
        self.remembered = {"address": address, "name": name}
        if self.on_remember:
            self.on_remember(self.remembered)
        await self._emit("log", dir="sys", text=f"Machine chosen: {name or address}")
        if changed and self._client and self._client.is_connected:
            await self._client.disconnect()
        self._wake.set()
        await self._status()

    async def forget(self) -> None:
        """Forget the remembered machine and go back to the setting, or to searching by name."""
        self.remembered = None
        if self.on_remember:
            self.on_remember(None)
        self.address = self.configured
        self.source = "configured" if self.configured else "auto"
        await self._emit("log", dir="sys", text="Forgot the machine; " + (
            "using BARSYS_ADDRESS" if self.configured else "searching for any Barsys"))
        if self._client and self._client.is_connected:
            await self._client.disconnect()
        self._wake.set()
        await self._status()

    async def _run_forever(self) -> None:
        backoff = 2
        while not self._stop.is_set():
            try:
                self.status_text = "Searching for machine..."
                await self._status()
                dev = await self._find()
                if not dev:
                    raise RuntimeError("machine not found" + (f" at {self.address}" if self.address else ""))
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
            # Retry quickly at first, then every 10 s, so a machine that was switched off or
            # restarted is picked up again soon after it comes back. use()/forget() wake us early.
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), backoff)
                backoff = 2
            except TimeoutError:
                backoff = min(backoff * 2, 10)

    async def _connect(self, dev: BLEDevice) -> None:
        self._ready = False
        self._client = BleakClient(dev, timeout=20, disconnected_callback=self._on_disconnect)
        await self._client.connect()
        self._connected_at = time.monotonic()
        await self._acquire_mtu()
        await self._client.start_notify(p.NUS_NOTIFY, self._on_notify)
        self.address = dev.address
        self.name = dev.name
        self.last_seen = time.time()
        if self.source == "auto":   # found by name: remember it so start-up goes straight to it
            self.source = "remembered"
            self.remembered = {"address": dev.address, "name": dev.name}
            if self.on_remember:
                self.on_remember(self.remembered)
        self.device_type = p.device_type(dev.name)
        self._ready = True
        self.phase = p.Phase.IDLE
        self.status_text = "Ready"
        log.info("BLE: connected to %s (%s), MTU %s", dev.name, dev.address, self._client.mtu_size)
        await self._emit("log", dir="sys",
                         text=f"Connected to {dev.name} ({self.device_type.value}), MTU {self._client.mtu_size}")
        await self._status()

    async def _acquire_mtu(self) -> None:
        """BlueZ negotiates the MTU on connect but bleak reports 23 until asked; the NUS notify
        characteristic supports AcquireNotify, which reveals the real value. Pour commands are
        ~35 bytes, so a small MTU means long writes. Right after connecting BlueZ is often still
        busy ("In Progress"), so wait and try again a few times."""
        for attempt in range(1, 6):
            try:
                await self._client._backend._acquire_mtu()  # type: ignore[attr-defined]
                if attempt > 1:
                    log.info("BLE: MTU %s on attempt %d", self._client.mtu_size, attempt)
                return
            except Exception as e:
                if "InProgress" not in str(e) and "In Progress" not in str(e):
                    log.info("BLE: MTU acquire failed: %s", e)
                    return
                await asyncio.sleep(0.4 * attempt)
        log.warning("BLE: MTU still in progress after 5 tries; long pour commands will use long writes")

    def _on_disconnect(self, _client) -> None:
        """Log every drop with how long the link lasted, so flaky range shows up in the logs."""
        up = time.monotonic() - getattr(self, "_connected_at", time.monotonic())
        job = (self.active_job or {}).get("name")
        log.warning("BLE: disconnected after %.0f s%s", up, f" during '{job}' ({self.phase.value})" if job else "")
        try:
            asyncio.get_running_loop().create_task(
                self._emit("log", dir="sys", text=f"Disconnected after {up:.0f} s" + (f", during {job}" if job else "")))
        except RuntimeError:
            pass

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
        # What the machine tells us about the tray.
        if text in ("221,402", "221,405"):          # drink ready, lift the glass
            self.cup_used = "drink"
        elif text in ("221,401", "217,402"):        # glass lifted / asks for an empty one: tray is clear
            self.cup_used = None
        elif text.startswith("227,") and text.endswith(",401") and p.station_event(text):
            self.cup_used = "pump"                  # a maintenance pump run finished into the cup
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
        if self._poured_anything():
            self.cup_used = "stopped"
        self.pumps = {s: "idle" for s in p.STATIONS}   # the machine's replay after a reset is ignored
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
        self.pumps = {s: "idle" for s in p.STATIONS}
        self.phase = p.Phase.IDLE
        self.status_text = "Ready" if self.connected else "Not connected"
        await self._status()
