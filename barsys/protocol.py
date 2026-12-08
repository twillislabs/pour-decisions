"""Barsys BLE protocol, reverse engineered from the Android app com.barsys.barsysai v1.0.3.

Transport: Nordic UART Service (NUS) over BLE.
  - write  (app -> machine): 6e400002-b5a3-f393-e0a9-e50e24dcca9e  (write with response)
  - notify (machine -> app): 6e400003-b5a3-f393-e0a9-e50e24dcca9e
The app requests MTU 517 so a whole command fits in one write.

Commands are plain ASCII, comma separated, no terminator.
Replies are ASCII; the app strips \\r \\n \\t and any non-printable bytes.

Sources in the decompiled app:
  otamodule/OTACommands.java        command / reply constants
  otamodule/OtaExtensionsKt.java    sendMessage(), readMessage(), createPouringMachineInstruction()
  utils/app_extensions/StationExtensionsKt.java  station letter -> index (A=1 .. F=6)
  utils/app_extensions/DeviceExtensionsKt.java   device-type detection from the BLE name
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

NUS_SERVICE = "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
NUS_WRITE = "6e400002-b5a3-f393-e0a9-e50e24dcca9e"
NUS_NOTIFY = "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
PREFERRED_MTU = 517

STATIONS = ["A", "B", "C", "D", "E", "F"]
FRAME_FIELDS = 15  # pour frames are always padded to 15 comma-separated fields

# ---- outgoing commands -------------------------------------------------------
CMD_POUR = "200"
CMD_CANCEL_RESET = "202"        # cancel whatever is running and reset the machine
CMD_FLUSH = "227"               # "227,<station 1-6>,<ml>"  dispense from one station (clean / prime / flush)
CMD_PAUSE = "227,406"
CMD_STOP = "227,222"
CMD_CALIBRATE = "208100"        # R.string.calibrate_machine, sent from the ready-to-pour screen
CMD_RENAME = "241"              # model-specific final names; deliberately not exposed

# Named commands for the maintenance page. (key, label, command, device types or None = all)
MAINT_COMMANDS: list[tuple[str, str, str, tuple["DeviceType", ...] | None]] = []  # filled below

# Shaker-only (from OTACommands); listed so the maintenance page covers every model.
SHAKER_BLADE_SLOW = "204,100" + ",0" * 13
SHAKER_BLADE_MEDIUM = "205,100" + ",0" * 13
SHAKER_BLADE_FAST = "200,100" + ",0" * 13
SHAKER_BLADE_OFF = "206,100" + ",0" * 13


class DeviceType(str, Enum):
    BARSYS_360 = "Barsys 360"
    COASTER = "Barsys Coaster"
    SHAKER = "Barsys Shaker"
    UNKNOWN = "Unknown"


def device_type(name: str | None) -> DeviceType:
    """Mirror of DeviceExtensionsKt.barsysProduct()."""
    n = (name or "").upper()
    if not n.startswith(("BARSYS", "BASYS")):
        return DeviceType.UNKNOWN
    if n in ("BARSYS_BARTENDER", "BARSYS_360BNCOOK"):
        return DeviceType.COASTER
    if any(t in n for t in ("CST2B", "CST2S", "CH2B", "CH2S")):
        return DeviceType.COASTER
    if any(t in n for t in ("360B", "360W")):
        return DeviceType.BARSYS_360
    if "_SP" in n or n.startswith(("BARSYS_S", "BASYS_S")):
        return DeviceType.SHAKER
    if n.startswith(("BARSYS_C", "BASYS_C")):
        return DeviceType.COASTER
    if "360" in n:
        return DeviceType.BARSYS_360
    return DeviceType.UNKNOWN


def station_index(letter: str) -> int:
    """A -> 1 ... F -> 6 (StationExtensionsKt.getStationNameIndex)."""
    letter = letter.strip().upper()
    if letter not in STATIONS:
        raise ValueError(f"unknown station {letter!r}")
    return STATIONS.index(letter) + 1


def _fmt_ml(ml: float) -> str:
    # The app sends the quantity with String.valueOf(); keep whole numbers integral.
    return str(int(ml)) if float(ml).is_integer() else f"{ml:g}"


def build_pour(portions: list[tuple[str, float]]) -> str:
    """Pour command for a Barsys 360: 200,<station>,<ml>,<station>,<ml>,... padded to 15 fields.

    portions: [("A", 45), ("C", 30)] -- station letter and millilitres.
    """
    fields = [CMD_POUR]
    for letter, ml in portions:
        if ml <= 0:
            continue
        fields += [str(station_index(letter)), _fmt_ml(ml)]
    if len(fields) == 1:
        raise ValueError("nothing to pour")
    if len(fields) > FRAME_FIELDS:
        raise ValueError("too many ingredients for one pour frame")
    fields += ["0"] * (FRAME_FIELDS - len(fields))
    return ",".join(fields)


def build_flush(letter: str, ml: float) -> str:
    """Dispense a single station, used by the app for cleaning / flushing / priming."""
    return f"{CMD_FLUSH},{station_index(letter)},{_fmt_ml(ml)}"


# ---- incoming replies --------------------------------------------------------
class Phase(str, Enum):
    IDLE = "idle"
    WAITING_GLASS = "waiting_glass"
    POURING = "pouring"
    PAUSED = "paused"
    REMOVE_GLASS = "remove_glass"
    DONE = "done"
    CANCELLED = "cancelled"
    ERROR = "error"


@dataclass(frozen=True)
class Reply:
    raw: str
    phase: Phase | None   # None = informational, no state change
    text: str


_REPLIES: dict[str, tuple[Phase | None, str]] = {
    "217,401": (Phase.POURING, "Glass detected, pouring"),
    "217,402": (Phase.WAITING_GLASS, "Place an empty glass on the machine"),
    "217,405": (Phase.WAITING_GLASS, "Waiting for a glass"),
    "210,401": (Phase.WAITING_GLASS, "Waiting for a glass"),
    "219,401": (Phase.POURING, "Resuming drink"),
    "219,402": (Phase.POURING, "Glass placed again"),
    "219,405": (Phase.WAITING_GLASS, "Glass lifted, put it back"),
    "221,402": (Phase.REMOVE_GLASS, "Drink ready, remove your glass"),
    "221,405": (Phase.REMOVE_GLASS, "Remove your glass"),
    "221,401": (Phase.DONE, "Glass removed, enjoy!"),
    "227,406": (Phase.PAUSED, "Paused"),
    "227,496": (Phase.PAUSED, "Glass removed while dispensing"),
    "202,401": (Phase.CANCELLED, "Cancelled, machine reset"),
    "202,409": (Phase.CANCELLED, "Cancelled from the machine"),
    "DATA Flushed": (None, "Pour data flushed"),
    "200,401": (Phase.IDLE, "Ready"),
    "200,410": (None, "Device not on a flat surface"),
    "200,411": (None, "Device on a flat surface"),
    "200,405": (None, "Detection ambiguous"),
}


def clean_reply(data: bytes) -> str:
    """OtaExtensionsKt.convertByteArrayToString + whitespace strip."""
    return "".join(chr(b) for b in data if 32 <= b < 127).strip()


@dataclass(frozen=True)
class StationEvent:
    station: str          # "A".."F"
    state: str            # "active" | "done" | "info"


def station_event(text: str) -> StationEvent | None:
    """Per-station replies have the form <cmd>,<station 1-6>,<status>.

    218,<st>,* = now dispensing that station (Craft.pourWhat / clean flow start)
    <cmd>,<st>,401 = that station finished (Craft marks the ingredient poured)
    """
    parts = text.split(",")
    if len(parts) != 3 or not all(x.isdigit() for x in parts):
        return None
    cmd, st, status = parts
    if not 1 <= int(st) <= 6:
        return None
    letter = STATIONS[int(st) - 1]
    if cmd == "218":
        return StationEvent(letter, "active")
    if status == "401":
        return StationEvent(letter, "done")
    return StationEvent(letter, "info")


def parse_reply(text: str) -> Reply:
    if text.startswith("222,"):
        # End-of-pour report seen after a pour finishes or is cancelled:
        # "222,224,<12 per-slot values>,0,0,d". Exact meaning of the values is unconfirmed.
        return Reply(raw=text, phase=None, text="Pour report")
    if text.startswith("231,"):
        return Reply(raw=text, phase=None, text="Station amount report")
    if text in _REPLIES:
        phase, desc = _REPLIES[text]
        return Reply(raw=text, phase=phase, text=desc)
    ev = station_event(text)
    if ev:
        if ev.state == "active":
            return Reply(raw=text, phase=Phase.POURING, text=f"Dispensing station {ev.station}")
        if ev.state == "done":
            if text.startswith("227,"):
                return Reply(raw=text, phase=Phase.DONE, text=f"Station {ev.station} finished")
            return Reply(raw=text, phase=None, text=f"Station {ev.station} finished")
        if text.startswith("227,") and text.endswith(",405"):
            return Reply(raw=text, phase=Phase.WAITING_GLASS, text=f"Station {ev.station}: place a glass or container")
        return Reply(raw=text, phase=None, text=f"Station {ev.station} status {text.split(',')[2]}")
    return Reply(raw=text, phase=None, text=f"Machine says: {text}")


MAINT_HELP = {
    "pause": "Pauses a pour that is flowing. Cancel & reset ends it.",
    "stop": "Stops liquid that is flowing. Does not clear a job waiting for a glass.",
    "reset": "Cancels whatever the machine is doing and resets it to idle.",
    "calibrate": "Re-zeroes the tray sensor. Run it with nothing on the tray.",
    "blade_slow": "Shaker only: blades on slow.",
    "blade_medium": "Shaker only: blades on medium.",
    "blade_fast": "Shaker only: blades on fast.",
    "blade_off": "Shaker only: blades off.",
    "spin_start": "Shaker only: start a manual spin.",
    "spin_stop": "Shaker only: stop a manual spin.",
    "device_info": "Shaker only: ask for hardware and firmware details.",
    "config_backup": "Shaker only: read back the stored calibration.",
    "tare_check": "Shaker only: check the scale's zero point.",
    "zero_recal": "Shaker only: recalibrate the scale's zero point.",
}

MAINT_COMMANDS += [
    ("pause", "Pause dispensing", CMD_PAUSE, None),
    ("stop", "Stop dispensing", CMD_STOP, None),
    ("reset", "Cancel & reset", CMD_CANCEL_RESET, None),
    ("calibrate", "Calibrate machine", CMD_CALIBRATE, (DeviceType.BARSYS_360, DeviceType.COASTER)),
    ("blade_slow", "Blades slow", SHAKER_BLADE_SLOW, (DeviceType.SHAKER,)),
    ("blade_medium", "Blades medium", SHAKER_BLADE_MEDIUM, (DeviceType.SHAKER,)),
    ("blade_fast", "Blades fast", SHAKER_BLADE_FAST, (DeviceType.SHAKER,)),
    ("blade_off", "Blades off", SHAKER_BLADE_OFF, (DeviceType.SHAKER,)),
    ("spin_start", "Manual spin start", "215", (DeviceType.SHAKER,)),
    ("spin_stop", "Manual spin stop", "216", (DeviceType.SHAKER,)),
    ("device_info", "Device info", "251", (DeviceType.SHAKER,)),
    ("config_backup", "Read calibration config", "252", (DeviceType.SHAKER,)),
    ("tare_check", "Check tare point", "254", (DeviceType.SHAKER,)),
    ("zero_recal", "Recalibrate zero point", "255", (DeviceType.SHAKER,)),
]
