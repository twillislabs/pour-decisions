"""Barsys house server: FastAPI + web UI, one shared BLE connection to the machine."""

from __future__ import annotations

import io
import logging
import os
import re
import shutil
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, Security, WebSocket, WebSocketDisconnect
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import segno
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from barsys import library as lib
from barsys import protocol as p
from barsys.auth import COOKIE, SESSION_DAYS, Auth
from barsys.client import BarsysClient
from barsys.db import Database, NotFound, norm

logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"),
                    format="%(asctime)s %(levelname)s %(name)s: %(message)s")

BASE = Path(__file__).parent
DATA_DIR = Path(os.getenv("BARSYS_DATA", BASE / "data"))
MAX_DRINK_ML = float(os.getenv("BARSYS_MAX_DRINK_ML", "350"))
MAX_STATION_ML = float(os.getenv("BARSYS_MAX_STATION_ML", "200"))
# Each Barsys 360 station holds about 750 ml; maintenance runs may drain a whole one.
STATION_CAPACITY_ML = float(os.getenv("BARSYS_STATION_CAPACITY_ML", "750"))
# BARSYS_MAINT_PIN is the old name; still honoured.
ADMIN_PIN = os.getenv("BARSYS_ADMIN_PIN") or os.getenv("BARSYS_MAINT_PIN", "")
SECURE_COOKIE = os.getenv("BARSYS_SECURE_COOKIE", "0") == "1"   # set to 1 when served over https

db = Database(DATA_DIR / "pour-decisions.db")
db.seed_builtins()                 # new built-in recipes/themes from library.py, once each
_imported = db.import_json(DATA_DIR)   # first run after the JSON-file versions
if _imported:
    logging.getLogger("barsys").info("Imported barsys.json/admin.json into the database")
auth = Auth(db, ADMIN_PIN)
if db.get("setup_done") is None:   # a bar that was already in use doesn't need the first-run guide
    db.set("setup_done", bool(_imported or db.get("auth.pin_hash") or db.menu()
                              or any(st["ingredient"] for st in db.stations().values())))


def _remember_machine(rec: dict | None) -> None:
    db.set("machine", rec)


BLE_MODE = os.getenv("BARSYS_BLE", "1").lower()   # 1 = real machine, 0 = none, mock = demo machine
if BLE_MODE == "mock":
    from barsys.mock import MockBarsysClient
    machine: BarsysClient = MockBarsysClient()
else:
    machine = BarsysClient(address=(os.getenv("BARSYS_ADDRESS") or "").upper() or None,
                           name_prefix=os.getenv("BARSYS_NAME_PREFIX", "BARSYS"),
                           remembered=db.get("machine"), on_remember=_remember_machine)
sockets: dict[WebSocket, bool] = {}   # websocket -> is admin


async def broadcast(evt: dict) -> None:
    admin_only = evt.get("type") == "log"
    for ws, is_admin in list(sockets.items()):
        if admin_only and not is_admin:
            continue
        try:
            await ws.send_json(evt)
        except Exception:
            sockets.pop(ws, None)


@asynccontextmanager
async def lifespan(_: FastAPI):
    machine.subscribe(broadcast)
    if BLE_MODE != "0":   # 0 = no Bluetooth (tests, CI, UI work without a machine)
        machine.start()
    async with mcp_server.session_manager.run():
        yield
    await machine.stop()


API_DESCRIPTION = """
Control a **Barsys 360** cocktail machine over the house network: see what's loaded, pour drinks,
manage recipes and stations, plan party themes and run maintenance.

### Authentication
* **Guest** endpoints (read state, pour a drink from the menu, mix your own, cancel) need no key,
  just like the touch screen.
* Everything else needs an **admin**: either the browser session cookie from the PIN pad, or an
  **API key** sent as `Authorization: Bearer bk_…`. Create keys in the web app under
  **Maintenance → Apps and AI agents**. Click **Authorize** above and paste one to try calls here.

### Pouring
Pour calls return straight away. The machine then waits until it senses a glass on the tray, pours,
and asks for the glass to be lifted. Follow progress with `GET /api/state` (field `machine.phase`:
`waiting_glass → pouring → remove_glass → done`) or the `/ws` WebSocket, which pushes the full state
on every change. Only one drink runs at a time; a second pour gets **409**.

### Units
All amounts are **millilitres**. Stations are letters **A–F**.

### AI agents (MCP)
An MCP server is built in at **`/mcp`** (streamable HTTP). It uses the same API keys as a Bearer token.
"""

OPENAPI_TAGS = [
    {"name": "guest", "description": "What anyone at the bar can do. No key needed."},
    {"name": "stations", "description": "What's loaded in stations A–F. Admin."},
    {"name": "recipes", "description": "What is on the drinks menu. Admin."},
    {"name": "library",
     "description": ("Every recipe (built-in and your own), party themes and the station planner. "
                     "Reading is open; changes need admin.")},
    {"name": "maintenance", "description": "Direct machine control: pumps, stop, calibrate, raw commands. Admin."},
    {"name": "admin", "description": "PIN sessions and API keys."},
    {"name": "system", "description": "Health check."},
]


app = FastAPI(title="Pour Decisions API", version="1.0", description=API_DESCRIPTION, openapi_tags=OPENAPI_TAGS,
              lifespan=lifespan, docs_url="/api/docs", redoc_url="/api/redoc", openapi_url="/api/openapi.json",
              swagger_ui_parameters={"persistAuthorization": True, "defaultModelsExpandDepth": 0})


# ---- auth helpers ------------------------------------------------------------
bearer = HTTPBearer(auto_error=False, scheme_name="API key",
                    description="An API key from Maintenance → Apps and AI agents (starts with bk_).")


def api_key(request: Request) -> dict | None:
    h = request.headers.get("authorization", "")
    return auth.check_key(h[7:].strip()) if h[:7].lower() == "bearer " else None


def is_admin(request: Request) -> bool:
    return auth.valid(request.cookies.get(COOKIE)) or api_key(request) is not None


def require_admin(request: Request, _: HTTPAuthorizationCredentials | None = Security(bearer)) -> None:
    if not is_admin(request):
        raise HTTPException(401, "Admin login or API key required", headers={"WWW-Authenticate": "Bearer"})


def require_session(request: Request) -> None:
    """PIN session only: an API key can't mint more keys or change the PIN."""
    if not auth.valid(request.cookies.get(COOKIE)):
        raise HTTPException(401, "Sign in with the admin PIN for this")


def client_ip(request: Request) -> str:
    fwd = request.headers.get("cf-connecting-ip") or request.headers.get("x-forwarded-for", "")
    return (fwd.split(",")[0].strip() if fwd else "") or (request.client.host if request.client else "?")


ADMIN = [Depends(require_admin)]
SESSION = [Depends(require_session)]


# ---- models ------------------------------------------------------------------
class Portion(BaseModel):
    station: str = Field(description="Station letter A–F", examples=["A"])
    ml: float = Field(ge=0, le=MAX_STATION_ML, description="Millilitres", examples=[45])


CUP_READY = Field(False, description="Confirms an empty cup is on the tray. Needed after a drink, pump run "
                  "or stopped pour left a used cup there (the response is 428 until then).")


class CustomPour(BaseModel):
    portions: list[Portion]
    who: str = ""
    name: str = "Custom mix"
    cup_ready: bool = CUP_READY


class DrinkPour(BaseModel):
    scale: float = Field(1.0, ge=0.25, le=3.0, description="Size: 0.75 small, 1 regular, 1.5 large")
    who: str = Field("", description="Who it's for, shown on screen")
    cup_ready: bool = CUP_READY


class StationUpdate(BaseModel):
    ingredient: str = Field("", max_length=60)


class Ingredient(BaseModel):
    ingredient: str = Field(min_length=1, max_length=60)
    ml: float = Field(gt=0, le=MAX_STATION_ML)


class HandItem(BaseModel):
    item: str = Field(min_length=1, max_length=40, description="e.g. Ice, Soda water, Lime wedge", examples=["Ice"])
    note: str = Field("", max_length=100, description="How much or what to do", examples=["Fill the glass before pouring"])
    when: str = Field("after", pattern="^(before|after)$", description="'before' the machine pours, or 'after' to finish")


class RecipeIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    color: str = Field("#ff4f8b", pattern=r"^#[0-9a-fA-F]{6}$")
    description: str = Field("", max_length=140)
    ingredients: list[Ingredient] = Field(min_length=1, max_length=6, description="What the machine pours, for a regular size")
    hand: list[HandItem] = Field([], max_length=12, description="Ingredients and steps done by hand: ice, toppers, garnishes")
    extra: str = Field("", max_length=200, description="Any other note, e.g. 'Serve in a coupe.'")
    serve: str = Field("none", pattern="^(rocks|tall|shaken|stirred|none)$", description="How it's served")
    zero_proof: bool = False
    on_menu: bool = Field(True, description="Create only: put it on the menu now")
    in_library: bool = Field(True, description="Keep it in the library (otherwise it's deleted when it leaves the menu)")


class ThemeIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    tagline: str = Field("", max_length=80)
    color: str = Field("#ff4f8b", pattern=r"^#[0-9a-fA-F]{6}$")
    drinks: list[str] = Field([], max_length=40, description="Recipe ids, most important first")


class Flush(BaseModel):
    station: str
    ml: float = Field(gt=0, le=STATION_CAPACITY_ML)
    cup_ready: bool = CUP_READY


class Raw(BaseModel):
    command: str = Field(min_length=1, max_length=120)


class Pin(BaseModel):
    pin: str = Field(min_length=4, max_length=32, pattern=r"^\d+$")


class MaintCommand(BaseModel):
    key: str


# ---- helpers -----------------------------------------------------------------
_norm = norm


def station_map() -> dict[str, str]:
    """ingredient name (normalised) -> station letter"""
    return {norm(st["ingredient"]): letter for letter, st in db.stations().items() if st["ingredient"]}


def drink_missing(drink: dict, smap: dict[str, str]) -> list[str]:
    return [i["ingredient"] for i in drink["ingredients"] if _norm(i["ingredient"]) not in smap]


# Fresh ingredients go off in the lines; the official app blocks pouring after 24 h.
PERISHABLE = re.compile(r"juice|lime|lemon|orange|grapefruit|cranberr|pineapple|cream|milk|egg|pur[eé]e|coconut"
                        r"|fresh|smoothie|tomato", re.I)
STALE_AFTER = 24 * 3600


def station_info(st: dict) -> dict:
    ing = st.get("ingredient", "")
    loaded = st.get("loaded_at")
    perishable = bool(ing and PERISHABLE.search(ing))
    return {"ingredient": ing, "loaded_at": loaded, "perishable": perishable,
            "stale": bool(perishable and loaded and time.time() - loaded > STALE_AFTER)}


def require_connected() -> None:
    if not machine.connected:
        raise HTTPException(503, "The machine is not connected")


def require_ready() -> None:
    require_connected()
    if machine.phase in (p.Phase.WAITING_GLASS, p.Phase.POURING, p.Phase.PAUSED):
        who = (machine.active_job or {}).get("who") or "someone"
        raise HTTPException(409, f"Hang on, the machine is busy making a drink for {who}.")


CUP_MSG = {
    "drink": "There's a finished drink on the tray.",
    "pump": "There's a cup on the tray from the last pump run.",
    "stopped": "There's a cup on the tray from a pour that was stopped.",
}


async def require_empty_cup(cup_ready: bool) -> None:
    """The machine starts pouring as soon as it senses anything on the tray, so a used cup must be
    swapped first. 428 until someone confirms; confirming clears the flag."""
    if not machine.cup_used:
        return
    if not cup_ready:
        raise HTTPException(428, CUP_MSG.get(machine.cup_used, "There may be a used cup on the tray.")
                            + " Swap it for an empty one, then try again.")
    await machine.cup_swapped()


def full_state(admin: bool) -> dict:
    smap = station_map()
    drinks = [{**d, "missing": drink_missing(d, smap),
               "total_ml": sum(i["ml"] for i in d["ingredients"])} for d in db.menu()]
    stations = {k: station_info(v) for k, v in db.stations().items()}
    th = next((t for t in db.themes() if t["id"] == db.get("theme")), None)
    out = {"theme": {"id": th["id"], "name": th["name"], "color": th["color"]} if th else None,
           "machine": machine.state(), "stations": stations, "drinks": drinks,
           "settings": {"unit": db.get("unit", "oz"), "ask_who": db.get("ask_who", False),
                        "guests": db.get("guests", []), "setup_done": db.get("setup_done", False),
                        "guest_url": db.get("guest_url", ""), "wifi_name": db.get("wifi_name", "")},
           "limits": {"drink_ml": MAX_DRINK_ML, "station_ml": MAX_STATION_ML, "capacity_ml": STATION_CAPACITY_ML},
           "admin": admin, "admin_configured": auth.configured, "pin_from_env": auth.pin_from_env}
    if admin:
        out["log"] = list(machine.log)[-80:]
        out["maint_commands"] = [{"key": k, "label": lbl, "command": c, "help": p.MAINT_HELP.get(k, "")}
                                 for k, lbl, c, types in p.MAINT_COMMANDS
                                 if types is None or machine.device_type in types
                                 or machine.device_type is p.DeviceType.UNKNOWN]
    return out


async def push_state() -> None:
    for ws, admin in list(sockets.items()):
        try:
            await ws.send_json({"type": "state", **full_state(admin)})
        except Exception:
            sockets.pop(ws, None)


async def do_pour(portions: list[tuple[str, float]], job: dict, cup_ready: bool = False) -> dict:
    require_ready()
    total = sum(ml for _, ml in portions)
    if total <= 0:
        raise HTTPException(400, "Nothing to pour")
    if total > MAX_DRINK_ML:
        raise HTTPException(400, f"That's {total:.0f} ml, over the {MAX_DRINK_ML:.0f} ml limit")
    merged: dict[str, float] = {}
    for st, ml in portions:
        merged[st] = merged.get(st, 0) + ml
    await require_empty_cup(cup_ready)
    try:
        await machine.pour([(s, round(ml)) for s, ml in merged.items()], job)
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    except ConnectionError as e:
        raise HTTPException(503, str(e)) from None
    return machine.state()


# ---- admin session -------------------------------------------------------------
def _set_session(resp: Response) -> None:
    resp.set_cookie(COOKIE, auth.make_token(), max_age=SESSION_DAYS * 86400, httponly=True,
                    samesite="strict", secure=SECURE_COOKIE, path="/")


@app.post("/api/admin/setup", tags=["admin"], summary="Set the admin PIN (first run only)")
async def admin_setup(body: Pin, resp: Response):
    """First run only: choose the admin PIN."""
    if auth.configured:
        raise HTTPException(409, "An admin PIN is already set")
    auth.set_pin(body.pin)
    _set_session(resp)
    return {"ok": True}


@app.post("/api/admin/login", tags=["admin"], summary="Sign in with the PIN (sets a session cookie)")
async def admin_login(body: Pin, request: Request, resp: Response):
    ip = client_ip(request)
    wait = auth.throttled(ip)
    if wait:
        raise HTTPException(429, f"Too many tries. Wait {-(-wait // 60)} min.")
    if not auth.check_pin(body.pin):
        auth.record_fail(ip)
        raise HTTPException(401, "That PIN didn't work")
    auth.clear_fails(ip)
    _set_session(resp)
    return {"ok": True}


@app.post("/api/admin/logout", tags=["admin"], summary="Sign out")
async def admin_logout(resp: Response):
    resp.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@app.post("/api/admin/pin", dependencies=SESSION, tags=["admin"], summary="Change the admin PIN")
async def admin_change_pin(body: Pin, resp: Response):
    if auth.pin_from_env:
        raise HTTPException(409, "The PIN is set by BARSYS_ADMIN_PIN on the server")
    auth.set_pin(body.pin)          # signs everyone else out
    _set_session(resp)
    return {"ok": True}


class KeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=40, description="What uses this key, e.g. 'Claude' or 'Home Assistant'")


@app.get("/api/keys", dependencies=SESSION, tags=["admin"], summary="List API keys")
async def list_keys():
    return auth.list_keys()


@app.post("/api/keys", dependencies=SESSION, tags=["admin"], summary="Create an API key")
async def create_key(body: KeyCreate):
    """Returns the key once, in `token`. Only a hash is kept on the server."""
    rec, token = auth.create_key(body.name.strip())
    return {**rec, "token": token}


@app.delete("/api/keys/{key_id}", dependencies=SESSION, tags=["admin"], summary="Revoke an API key")
async def revoke_key(key_id: str):
    if not auth.revoke_key(key_id):
        raise HTTPException(404, "No such key")
    return {"ok": True}


# ---- guest API -------------------------------------------------------------------
@app.get("/api/state", tags=["guest"], summary="Everything: machine, stations, menu, limits")
async def get_state(request: Request):
    return full_state(is_admin(request))


@app.post("/api/pour/drink/{drink_id}", tags=["guest"], summary="Pour a drink from the menu")
async def pour_drink_api(drink_id: str, body: DrinkPour):
    drink = next((d for d in db.menu() if d["id"] == drink_id), None)
    if not drink:
        raise HTTPException(404, "Drink not found")
    smap = station_map()
    missing = drink_missing(drink, smap)
    if missing:
        raise HTTPException(400, "Not loaded on the machine: " + ", ".join(missing))
    portions = [(smap[_norm(i["ingredient"])], i["ml"] * body.scale) for i in drink["ingredients"]]
    return await do_pour(portions, {"name": drink["name"], "who": body.who.strip()[:30],
                                    "drink_id": drink_id, "scale": body.scale}, body.cup_ready)


@app.post("/api/pour/custom", tags=["guest"], summary="Pour your own mix by station")
async def pour_custom_api(body: CustomPour):
    portions = [(x.station.upper(), x.ml) for x in body.portions if x.ml > 0]
    return await do_pour(portions, {"name": body.name[:40] or "Custom mix", "who": body.who.strip()[:30],
                                    "portions": [{"station": s, "ml": m} for s, m in portions]}, body.cup_ready)


@app.post("/api/cup/ready", tags=["guest"], summary="Confirm an empty cup is on the tray")
async def cup_ready_api():
    """Clears the used-cup warning after a drink, pump run or stopped pour."""
    await machine.cup_swapped()
    return machine.state()


@app.post("/api/cancel", tags=["guest"], summary="Cancel the current drink")
async def cancel_api():
    require_connected()
    await machine.cancel()
    return machine.state()


@app.post("/api/dismiss", tags=["guest"], summary="Clear a finished or cancelled status")
async def dismiss():
    """Clear a finished/cancelled status without talking to the machine."""
    if machine.phase in (p.Phase.WAITING_GLASS, p.Phase.POURING, p.Phase.PAUSED):
        raise HTTPException(409, "A drink is in progress")
    await machine.reset_idle()
    return machine.state()


# ---- admin: bar setup ------------------------------------------------------------------
@app.put("/api/stations/{letter}", dependencies=ADMIN, tags=["stations"], summary="Set what's in a station")
async def set_station_api(letter: str, body: StationUpdate):
    letter = letter.upper()
    if letter not in p.STATIONS:
        raise HTTPException(404, "Unknown station")
    new = body.ingredient.strip()
    with db.tx():
        old = db.stations()[letter]
        same = old["ingredient"].lower() == new.lower()
        db.set_station(letter, new, old["loaded_at"] if same else (time.time() if new else None))
    await push_state()
    return {"ok": True}


class Unload(BaseModel):
    clear_menu: bool = Field(True, description="Also take every drink off the menu (recipes stay in the library)")
    clear_guests: bool = Field(True, description="Also clear tonight's guest names")


@app.post("/api/unload", dependencies=ADMIN, tags=["stations"], summary="End the party: clear the stations, menu and names")
async def unload_all(body: Unload = Unload()):
    """Marks all six stations empty, ends the theme, and (by default) clears the menu and guest
    names. Returns what was in each station so someone can drain them at the machine."""
    out = {"was": {}, "menu_cleared": False, "guests_cleared": 0}
    with db.tx():
        for s, st in db.stations().items():
            if st["ingredient"]:
                out["was"][s] = st["ingredient"]
            db.set_station(s, "", None)
        db.set("theme", None)
        if body.clear_menu:
            db.clear_menu()
            out["menu_cleared"] = True
        if body.clear_guests:
            out["guests_cleared"] = len(db.get("guests", []))
            db.set("guests", None)
    await push_state()
    return out


@app.post("/api/stations/{letter}/refilled", dependencies=ADMIN, tags=["stations"], summary="Mark a station cleaned and refilled")
async def station_refilled(letter: str):
    """Fresh batch poured in after cleaning: restart the 24 h clock."""
    letter = letter.upper()
    if letter not in p.STATIONS:
        raise HTTPException(404, "Unknown station")
    db.set_station(letter, db.stations()[letter]["ingredient"], time.time())
    await push_state()
    return {"ok": True}


# ---- recipes (one table: the library and the menu are flags on each recipe) ------------
def _recipe_view(r: dict, smap: dict[str, str]) -> dict:
    return {**r, "missing": drink_missing(r, smap), "total_ml": sum(i["ml"] for i in r["ingredients"]),
            "edited": db.recipe_edited(r)}


def _get_recipe(rid: str) -> dict:
    try:
        return db.recipe(rid)
    except NotFound:
        raise HTTPException(404, "No such recipe") from None


def _check_name(name: str, rid: str | None = None) -> None:
    other = db.find_by_name(name)
    if other and other["id"] != rid:
        raise HTTPException(409, f"There's already a recipe called {other['name']}")


@app.get("/api/recipes", tags=["library"], summary="Every recipe in the library")
async def list_recipes(q: str = "", menu: bool | None = None):
    """Recipes kept in the library, with what the current stations are missing for each.
    `q` searches names and ingredients; `menu=true` lists only what's on the menu."""
    smap = station_map()
    rows = db.menu() if menu else db.library()
    if menu is False:
        rows = [r for r in rows if not r["on_menu"]]
    n = norm(q)
    if n:
        rows = [r for r in rows if n in norm(r["name"]) or any(n in norm(i["ingredient"]) for i in r["ingredients"])]
    return [_recipe_view(r, smap) for r in rows]


@app.get("/api/recipes/{rid}", tags=["library"], summary="One recipe")
async def get_recipe(rid: str):
    return _recipe_view(_get_recipe(rid), station_map())


@app.post("/api/recipes", dependencies=ADMIN, tags=["library"], summary="Create a recipe", status_code=201)
async def create_recipe_api(body: RecipeIn):
    """Creates a recipe. `on_menu` puts it on the menu now; `in_library` keeps it in the
    library (a menu-only recipe is deleted when it comes off the menu)."""
    _check_name(body.name)
    if not (body.on_menu or body.in_library):
        raise HTTPException(400, "Put it on the menu, keep it in the library, or both")
    rid = db.create_recipe(body.model_dump(), on_menu=body.on_menu, in_library=body.in_library)
    await push_state()
    return db.recipe(rid)


@app.put("/api/recipes/{rid}", dependencies=ADMIN, tags=["library"], summary="Edit a recipe")
async def update_recipe_api(rid: str, body: RecipeIn):
    """Changes the recipe everywhere: on the menu, in the library and in themes.
    `on_menu` is ignored here (use the menu endpoints); `in_library` is applied."""
    old = _get_recipe(rid)
    _check_name(body.name, rid)
    keep = body.in_library or old["builtin"] or not old["on_menu"]
    db.update_recipe(rid, body.model_dump(), in_library=keep)
    await push_state()
    return db.recipe(rid)


@app.delete("/api/recipes/{rid}", dependencies=ADMIN, tags=["library"], summary="Delete a recipe everywhere")
async def delete_recipe_api(rid: str):
    """Deletes the recipe from the library, the menu and every theme. Built-in recipes can be
    brought back with POST /api/recipes/restore."""
    r = _get_recipe(rid)
    db.delete_recipe(rid)
    await push_state()
    return {"deleted": r["name"]}


@app.post("/api/recipes/{rid}/reset", dependencies=ADMIN, tags=["library"], summary="Undo edits to a built-in recipe")
async def reset_recipe_api(rid: str):
    if not _get_recipe(rid)["builtin"]:
        raise HTTPException(400, "Only built-in recipes can be reset")
    db.reset_recipe(rid)
    await push_state()
    return db.recipe(rid)


@app.post("/api/recipes/restore", dependencies=ADMIN, tags=["library"], summary="Bring back deleted built-in recipes and themes")
async def restore_builtins():
    out = db.seed_builtins(restore=True)
    await push_state()
    return out


# ---- "what can I make with…" ------------------------------------------------------------------
def _covers(have: list[str], ingredient: str) -> str | None:
    """Which of `have` supplies this ingredient: an exact name, or a word match such as
    "rum" for "White Rum" or "lime" for "Lime Juice". Returns the matching entry or None."""
    ing = norm(ingredient)
    words = ing.split()
    for h in have:
        hn = norm(h)
        if hn == ing:
            return h
    for h in have:
        hw = norm(h).split()
        if hw and any(words[i:i + len(hw)] == hw for i in range(len(words) - len(hw) + 1)):
            return h
    return None


def suggest_drinks(have: list[str], allow_missing: int = 1) -> dict:
    have = [h.strip() for h in have if h.strip()]
    ready, almost = [], []
    used: set[str] = set()
    for r in db.library():
        missing = [i["ingredient"] for i in r["ingredients"] if not _covers(have, i["ingredient"])]
        row = {"id": r["id"], "name": r["name"], "color": r["color"], "description": r["description"],
               "ingredients": r["ingredients"], "hand": r["hand"], "on_menu": r["on_menu"],
               "builtin": r["builtin"], "zero_proof": r["zero_proof"], "missing": missing}
        if not missing:
            ready.append(row)
            used |= {_covers(have, i["ingredient"]) for i in r["ingredients"]}
        elif len(missing) <= allow_missing:
            almost.append(row)
    ready.sort(key=lambda x: (x["on_menu"], -len(x["ingredients"]), x["name"]))
    almost.sort(key=lambda x: (len(x["missing"]), x["on_menu"], x["name"]))
    # what one more ingredient would unlock the most
    unlock: dict[str, int] = {}
    for x in almost:
        if len(x["missing"]) == 1:
            unlock[x["missing"][0]] = unlock.get(x["missing"][0], 0) + 1
    best = sorted(unlock.items(), key=lambda kv: -kv[1])[:5]
    return {"have": have, "ready": ready, "almost": almost,
            "unused": [h for h in have if h not in used],
            "best_additions": [{"ingredient": k, "unlocks": n} for k, n in best]}


@app.get("/api/suggest", tags=["library"], summary="Suggest drinks you can make from a list of ingredients")
async def suggest_api(have: list[str] = Query([], description="Ingredients you have. Leave empty to use the stations."),
                      allow_missing: int = Query(1, ge=0, le=2, description="Also list drinks this many ingredients short")):
    """Matches every library recipe against the ingredients. Names match exactly or by whole words,
    so "rum" covers White Rum and Dark Rum. Only what the machine pours counts; by-hand items like ice
    and soda are assumed. `best_additions` says which one extra ingredient would unlock the most."""
    if not have:
        have = [st["ingredient"] for st in db.stations().values() if st["ingredient"]]
    return suggest_drinks(have[:30], allow_missing)


# ---- the menu ------------------------------------------------------------------------------
class MenuIds(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=200, description="Recipe ids")


@app.post("/api/menu", dependencies=ADMIN, tags=["recipes"], summary="Put library recipes on the menu")
async def menu_add(body: MenuIds):
    added = db.add_to_menu(body.ids)
    await push_state()
    return {"added": added}


@app.delete("/api/menu/{rid}", dependencies=ADMIN, tags=["recipes"], summary="Take a recipe off the menu")
async def menu_remove(rid: str):
    """The recipe stays in the library. A menu-only recipe (not kept in the library) is deleted."""
    removed = db.remove_from_menu([rid])
    if not removed:
        raise HTTPException(404, "That recipe isn't on the menu")
    await push_state()
    return {"removed": removed[0]}


@app.post("/api/menu/clear", dependencies=ADMIN, tags=["recipes"], summary="Clear the whole menu")
async def clear_menu():
    """Takes every drink off the menu and ends the theme. Recipes stay in the library."""
    n = db.clear_menu()
    await push_state()
    return {"removed": n}


# ---- themes ----------------------------------------------------------------------------------
def _theme_view(t: dict, smap: dict[str, str], names: dict[str, str]) -> dict:
    return {**t, "drink_names": [names[i] for i in t["drinks"] if i in names]}


@app.get("/api/themes", tags=["library"], summary="Party themes")
async def list_themes_api():
    names = {r["id"]: r["name"] for r in db.q("SELECT id, name FROM recipes")}
    smap = station_map()
    return [_theme_view(t, smap, names) for t in db.themes()]


@app.post("/api/themes", dependencies=ADMIN, tags=["library"], summary="Create a theme", status_code=201)
async def create_theme_api(body: ThemeIn):
    tid = db.save_theme(body.model_dump(), create=True)
    await push_state()
    return db.theme(tid)


@app.put("/api/themes/{tid}", dependencies=ADMIN, tags=["library"], summary="Edit a theme")
async def update_theme_api(tid: str, body: ThemeIn):
    try:
        db.save_theme(body.model_dump(), tid=tid)
    except NotFound:
        raise HTTPException(404, "No such theme") from None
    await push_state()
    return db.theme(tid)


@app.delete("/api/themes/{tid}", dependencies=ADMIN, tags=["library"], summary="Delete a theme")
async def delete_theme_api(tid: str):
    """Deletes the theme only; its recipes stay in the library."""
    try:
        db.delete_theme(tid)
    except NotFound:
        raise HTTPException(404, "No such theme") from None
    await push_state()
    return {"ok": True}


# ---- library overview + station planner -----------------------------------------------------------
class PlanRequest(BaseModel):
    theme: str | None = Field(None, description="Theme id from GET /api/themes")
    drink_ids: list[str] | None = Field(None, max_length=120, description="Recipe ids; overrides the theme's list")
    tidy: bool = Field(True, description="On apply: take drinks the new stations can't make off the menu")
    replace_menu: bool = Field(False, description="On apply: clear the whole menu first, then add the theme's drinks")


def _make_plan(body: PlanRequest) -> tuple[dict, list[dict], dict | None]:
    theme = None
    if body.theme:
        try:
            theme = db.theme(body.theme)
        except NotFound:
            raise HTTPException(404, "Unknown theme") from None
    ids = body.drink_ids if body.drink_ids is not None else (theme["drinks"] if theme else [])
    drinks = []
    for i in ids:
        try:
            drinks.append(db.recipe(i))
        except NotFound:
            pass
    if not drinks:
        raise HTTPException(400, "Pick a theme or at least one drink")
    weights = lib.theme_weights(len(drinks)) if theme and body.drink_ids is None else [1.0] * len(drinks)
    current = {s: st["ingredient"] for s, st in db.stations().items()}
    return lib.plan(drinks, weights, current, list(p.STATIONS)), drinks, theme


@app.get("/api/library", tags=["library"], summary="Everything for the library screens: recipes and themes")
async def library():
    smap = station_map()
    return {"drinks": [_recipe_view(r, smap) for r in db.library()], "themes": await list_themes_api()}


@app.post("/api/plan", dependencies=ADMIN, tags=["library"], summary="Preview the best six stations for a theme")
async def plan_preview(body: PlanRequest):
    """Chooses up to six ingredients that make the most drinks in the theme,
    keeping what's already loaded where it can. Changes nothing."""
    result, _, theme = _make_plan(body)
    return {**result, "theme": theme["id"] if theme else None}


@app.post("/api/plan/apply", dependencies=ADMIN, tags=["library"], summary="Load a theme: set stations and the menu")
async def plan_apply(body: PlanRequest):
    """Sets the station names to the plan, puts the drinks it can make on the menu, and
    (with tidy) takes off drinks the new stations can't make. Someone still has to empty,
    clean and refill the stations marked new at the machine."""
    result, drinks, theme = _make_plan(body)
    covered = {x["id"] for x in result["drinks"] if not x["missing"]}
    removed: list[str] = []
    with db.tx():
        now = time.time()
        for s, st in result["stations"].items():
            if st["status"] == "new":
                db.set_station(s, st["ingredient"], now)
        if body.replace_menu:
            if db.clear_menu():
                removed.append("(whole menu)")
        elif body.tidy:
            smap = station_map()
            removed += db.remove_from_menu([r["id"] for r in db.menu() if r["in_library"] and drink_missing(r, smap)])
        added = db.add_to_menu([x["id"] for x in drinks if x["id"] in covered])
        db.set("theme", theme["id"] if theme else None)
    await push_state()
    return {**result, "added": added, "removed": removed}


# ---- bar-wide settings and backup ----------------------------------------------------------------
class BarSettings(BaseModel):
    unit: str | None = Field(None, pattern="^(ml|oz)$", description="Default units for screens that haven't picked their own")
    ask_who: bool | None = Field(None, description="Show 'Pouring for' so each drink can carry a guest's name")
    setup_done: bool | None = Field(None, description="False shows the first-run setup guide to admins again")
    guest_url: str | None = Field(None, max_length=200, pattern=r"^(https?://\S+)?$",
                                  description="The address guests open, used for the printable QR code")
    wifi_name: str | None = Field(None, max_length=60, description="Wi-Fi name printed under the QR code")


def _settings() -> dict:
    return {"unit": db.get("unit", "oz"), "ask_who": db.get("ask_who", False), "setup_done": db.get("setup_done", False),
            "guest_url": db.get("guest_url", ""), "wifi_name": db.get("wifi_name", "")}


@app.get("/api/qr.svg", tags=["guest"], summary="A QR code for a link, as SVG",
         response_class=Response, responses={200: {"content": {"image/svg+xml": {}}}})
def qr_svg(url: str = Query(min_length=8, max_length=200, pattern=r"^https?://\S+$")):
    """Used for the printable sign that takes guests to the menu. Links only, so it can't be
    used to make codes for arbitrary text."""
    buf = io.BytesIO()
    segno.make(url, error="m").save(buf, kind="svg", scale=10, border=4, dark="#1d0f2e", xmldecl=False,
                                    svgns=True, title="Scan for the drinks menu")
    return Response(buf.getvalue(), media_type="image/svg+xml", headers={"Cache-Control": "max-age=3600"})


@app.put("/api/settings", dependencies=ADMIN, tags=["admin"], summary="Change bar-wide settings")
async def put_settings(body: BarSettings):
    """Only the fields you send change."""
    with db.tx():
        for k, v in body.model_dump(exclude_none=True).items():
            db.set(k, v)
    await push_state()
    return _settings()


# ---- guest names ("Pouring for") ---------------------------------------------------------------
MAX_GUESTS = 40


class Guest(BaseModel):
    name: str = Field(min_length=1, max_length=30)


@app.post("/api/guests", tags=["guest"], summary="Add a name to tonight's guest list")
async def add_guest(body: Guest):
    """Names are shared by every screen, newest first. Only while 'Pouring for' is turned on."""
    if not db.get("ask_who", False):
        raise HTTPException(409, "Names are turned off. An admin can turn them on in Maintenance.")
    name = " ".join(body.name.split())
    with db.tx():
        guests = [g for g in db.get("guests", []) if g.lower() != name.lower()]
        db.set("guests", [name, *guests][:MAX_GUESTS])
    await push_state()
    return {"guests": db.get("guests", [])}


@app.delete("/api/guests/{name}", dependencies=ADMIN, tags=["guest"], summary="Remove one name")
async def remove_guest(name: str):
    with db.tx():
        db.set("guests", [g for g in db.get("guests", []) if g.lower() != name.lower()])
    await push_state()
    return {"guests": db.get("guests", [])}


@app.delete("/api/guests", dependencies=ADMIN, tags=["guest"], summary="Start a new party: clear every name")
async def clear_guests():
    n = len(db.get("guests", []))
    db.set("guests", None)
    await push_state()
    return {"cleared": n}


@app.get("/api/backup", dependencies=SESSION, tags=["admin"], summary="Download a backup of the database")
async def backup():
    """A consistent copy of the SQLite database (recipes, themes, stations, settings, API key hashes)."""
    tmp = Path(tempfile.mkdtemp()) / f"pour-decisions-{time.strftime('%Y%m%d-%H%M')}.db"
    db.backup_to(tmp)
    return FileResponse(tmp, filename=tmp.name, media_type="application/vnd.sqlite3",
                        background=BackgroundTask(shutil.rmtree, tmp.parent, ignore_errors=True))


# ---- admin: maintenance (manual control, works even mid-drink) -------------------------
@app.post("/api/maint/pump", dependencies=ADMIN, tags=["maintenance"], summary="Run one station's pump")
async def maint_pump(body: Flush):
    require_connected()
    await require_empty_cup(body.cup_ready)
    try:
        await machine.flush(body.station.upper(), body.ml,
                            {"name": f"Pump {body.station.upper()} · {body.ml:g} ml", "who": "maintenance"})
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return machine.state()


@app.post("/api/maint/pour", dependencies=ADMIN, tags=["maintenance"], summary="Run several pumps at once")
async def maint_pour(body: CustomPour):
    """Run several pumps in one frame (same as a drink, but skips the busy check)."""
    require_connected()
    await require_empty_cup(body.cup_ready)
    portions = [(x.station.upper(), x.ml) for x in body.portions if x.ml > 0]
    try:
        await machine.pour(portions, {"name": "Several pumps", "who": "maintenance"})
    except ValueError as e:
        raise HTTPException(400, str(e)) from None
    return machine.state()


@app.post("/api/maint/command", dependencies=ADMIN, tags=["maintenance"], summary="Send a named machine command")
async def maint_command(body: MaintCommand):
    require_connected()
    cmd = next((c for k, _, c, _t in p.MAINT_COMMANDS if k == body.key), None)
    if cmd is None:
        raise HTTPException(404, "Unknown command")
    if body.key == "reset":
        await machine.cancel()
    else:
        if body.key == "stop" and machine._poured_anything():
            machine.cup_used = "stopped"
        await machine.send(cmd)
        if body.key == "stop":   # flow stopped: nothing is running any more
            machine.pumps = {s: "idle" for s in p.STATIONS}
            await machine._status()
    return {"ok": True, "sent": cmd}


@app.post("/api/maint/raw", dependencies=ADMIN, tags=["maintenance"], summary="Send a raw command string")
async def maint_raw(body: Raw):
    require_connected()
    await machine.send(body.command.strip())
    return {"ok": True}


class UseMachine(BaseModel):
    address: str = Field(pattern=r"^[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}$", examples=["AA:BB:CC:DD:EE:FF"])
    name: str | None = Field(None, max_length=60)


@app.post("/api/machine/scan", dependencies=ADMIN, tags=["maintenance"], summary="Search for nearby Barsys machines")
async def machine_scan():
    """Listens for about 6 seconds and returns every machine that advertises as a Barsys,
    strongest signal first. `rssi` is signal strength in dBm (closer to 0 is nearer)."""
    try:
        return {"machines": await machine.scan()}
    except Exception as e:
        raise HTTPException(503, f"Bluetooth search failed: {e}") from None


@app.post("/api/machine/use", dependencies=ADMIN, tags=["maintenance"], summary="Connect to a specific machine and remember it")
async def machine_use(body: UseMachine):
    await machine.use(body.address, body.name)
    return {"ok": True}


@app.post("/api/machine/forget", dependencies=ADMIN, tags=["maintenance"], summary="Forget the remembered machine")
async def machine_forget():
    """Goes back to `BARSYS_ADDRESS` if it is set, otherwise to the first machine named Barsys."""
    await machine.forget()
    return {"ok": True}


@app.post("/api/maint/reconnect", dependencies=ADMIN, tags=["maintenance"], summary="Drop and re-open the Bluetooth link")
async def maint_reconnect():
    await machine.reconnect()
    return {"ok": True}


# ---- live updates --------------------------------------------------------------
@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    admin = auth.valid(websocket.cookies.get(COOKIE))
    sockets[websocket] = admin
    try:
        await websocket.send_json({"type": "state", **full_state(admin)})
        while True:
            await websocket.receive_text()  # keepalive pings from the browser
    except WebSocketDisconnect:
        pass
    finally:
        sockets.pop(websocket, None)


@app.get("/healthz", tags=["system"], summary="Health check")
async def healthz():
    return {"ok": True, "connected": machine.connected}


app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")


@app.get("/manifest.webmanifest", include_in_schema=False)
async def manifest():
    return FileResponse(BASE / "static" / "manifest.webmanifest", media_type="application/manifest+json")


# ---- MCP server for AI agents (streamable HTTP at /mcp, same API keys) -----------------
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402
from mcp.types import ToolAnnotations  # noqa: E402

mcp_server = MCPServer(
    name="pour-decisions", title="Pour Decisions", version="1.0",
    instructions=(
        "Controls a Barsys 360 cocktail machine with six stations (A–F). All amounts are millilitres. "
        "Call get_bar_status first. A pour returns straight away; the machine then waits for someone to put the "
        "mixer cup (it stirs the drink itself) on the tray. Ice never goes in the cup: the person fills their serving "
        "glass with ice while it mixes, then pours the mix in and adds any toppers or garnish. Only one drink pours at a time. "
        "Drinks can only be poured when every ingredient is loaded in a station; use list_menu to see what's ready. "
        "To change what's loaded for a party, use list_themes then plan_theme to preview and apply_theme to load it; "
        "a person must then empty, clean and refill the changed stations by hand."))
RO = ToolAnnotations(readOnlyHint=True, openWorldHint=False)
ACT = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
DESTRUCT = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)
SIZES = {"small": 0.75, "regular": 1.0, "large": 1.5}


async def _call(coro):
    try:
        return await coro
    except HTTPException as e:
        raise ToolError(str(e.detail)) from None


def _find_drink(drink: str) -> dict:
    ds = db.menu()
    q = _norm(drink)
    hit = (next((d for d in ds if d["id"] == drink), None) or next((d for d in ds if _norm(d["name"]) == q), None)
           or next((d for d in ds if q and q in _norm(d["name"])), None))
    if not hit:
        raise ToolError(f"No drink called '{drink}' on the menu. Use list_menu, or add one from the library.")
    return hit


def _brief_machine() -> dict:
    m = machine.state()
    return {k: m.get(k) for k in ("connected", "phase", "status_text", "job", "cup_used")}


@mcp_server.tool(annotations=RO)
def get_bar_status() -> dict:
    """Machine status (connected, phase, current drink), what's in each station, tonight's theme and which drinks are ready."""
    st = full_state(True)
    return {"machine": _brief_machine(), "stations": st["stations"], "theme": st["theme"],
            "ready_drinks": [d["name"] for d in st["drinks"] if not d["missing"]],
            "limits_ml": st["limits"]}


@mcp_server.tool(annotations=RO)
def list_menu(ready_only: bool = False) -> list[dict]:
    """The drinks menu with ingredients (ml), by-hand finishing steps and what's missing from the stations."""
    out = []
    for d in full_state(True)["drinks"]:
        if ready_only and d["missing"]:
            continue
        out.append({"id": d["id"], "name": d["name"], "description": d.get("description", ""),
                    "ingredients": d["ingredients"], "by_hand": d.get("hand", []), "note": d.get("extra", ""),
                    "ready": not d["missing"], "missing": d["missing"], "total_ml": d["total_ml"]})
    return out


@mcp_server.tool(annotations=ACT)
async def pour_drink(drink: str, size: str = "regular", for_whom: str = "", cup_ready: bool = False) -> dict:
    """Pour a drink from the menu by name or id. size is small, regular or large.
    The machine then waits for a glass on the tray: tell the person to place one.
    If it says a used cup is on the tray, ask the person to swap it for an empty one,
    then call again with cup_ready=true."""
    d = _find_drink(drink)
    scale = SIZES.get(size.lower())
    if scale is None:
        raise ToolError("size must be small, regular or large")
    await _call(pour_drink_api(d["id"], DrinkPour(scale=scale, who=for_whom, cup_ready=cup_ready)))
    hand = d.get("hand", [])
    before = [f"{h['item']}: {h['note']}" if h.get("note") else h["item"] for h in hand if h["when"] == "before"]
    after = [f"{h['item']}: {h['note']}" if h.get("note") else h["item"] for h in hand if h["when"] == "after"]
    return {"pouring": d["name"], "size": size,
            "next": "Put the mixer cup on the tray; it starts by itself and stirs the drink. Meanwhile get the glass ready. "
                    "When it's done, pour the mix into the glass and finish it.",
            "before_pouring": before, "to_finish": after, "machine": _brief_machine()}


@mcp_server.tool(annotations=ACT)
async def pour_custom(portions: list[Portion], name: str = "Custom mix", for_whom: str = "",
                      cup_ready: bool = False) -> dict:
    """Pour a custom mix: a list of {station: 'A'-'F', ml}. Check get_bar_status for what each station holds.
    If it says a used cup is on the tray, ask the person to swap it for an empty one,
    then call again with cup_ready=true."""
    await _call(pour_custom_api(CustomPour(portions=portions, name=name, who=for_whom, cup_ready=cup_ready)))
    return {"pouring": name, "next": "Put the mixer cup on the tray. It starts by itself.", "machine": _brief_machine()}


@mcp_server.tool(annotations=ACT)
async def cancel_pour() -> dict:
    """Stop and cancel the current drink."""
    await _call(cancel_api())
    return _brief_machine()


@mcp_server.tool(annotations=ACT)
async def set_station(station: str, ingredient: str) -> dict:
    """Record what's in a station (A–F). Use an empty string for empty. Use the same names recipes use."""
    await _call(set_station_api(station, StationUpdate(ingredient=ingredient)))
    return {"station": station.upper(), "ingredient": ingredient}


@mcp_server.tool(annotations=RO)
def search_drink_library(query: str = "", theme: str = "", ready_only: bool = False, limit: int = 20) -> list[dict]:
    """Search every recipe in the library (built-in and the bar's own) by name or ingredient.
    theme filters to a theme id (see list_themes). ready_only keeps drinks the current stations can make."""
    smap = station_map()
    view = db.library()
    if theme:
        try:
            ids = db.theme(theme)["drinks"]
        except NotFound:
            raise ToolError("Unknown theme. Use list_themes.") from None
        view = [x for x in view if x["id"] in ids]
    q = _norm(query)
    if q:
        view = [x for x in view if q in _norm(x["name"]) or any(q in _norm(i["ingredient"]) for i in x["ingredients"])]
    out = []
    for x in view:
        missing = drink_missing(x, smap)
        if ready_only and missing:
            continue
        out.append({"id": x["id"], "name": x["name"], "ingredients": x["ingredients"], "by_hand": x["hand"],
                    "serve": x["serve"], "zero_proof": x["zero_proof"], "builtin": x["builtin"],
                    "missing": missing, "on_menu": x["on_menu"]})
    return out[:max(1, limit)]


@mcp_server.tool(annotations=RO)
def suggest_drinks_for(ingredients: list[str] | None = None, allow_missing: int = 1) -> dict:
    """Which library drinks can be made from these ingredients (default: what's in the stations now),
    which are one ingredient short, and which single extra ingredient would unlock the most.
    "rum" matches White Rum and Dark Rum. Follow with add_drinks_to_menu or plan_theme(library_ids=...)."""
    have = ingredients or [st["ingredient"] for st in db.stations().values() if st["ingredient"]]
    r = suggest_drinks(have[:30], max(0, min(2, allow_missing)))
    brief = lambda x: {"id": x["id"], "name": x["name"], "on_menu": x["on_menu"], "missing": x["missing"]}
    return {"have": r["have"], "can_make": [brief(x) for x in r["ready"]], "almost": [brief(x) for x in r["almost"]],
            "best_additions": r["best_additions"], "unused": r["unused"]}


@mcp_server.tool(annotations=ACT)
async def add_drinks_to_menu(library_ids: list[str]) -> dict:
    """Put library recipes on the menu by id (from search_drink_library)."""
    return await _call(menu_add(MenuIds(ids=library_ids)))


@mcp_server.tool(annotations=ACT)
async def create_recipe(name: str, ingredients: list[Ingredient], by_hand: list[HandItem] | None = None,
                        description: str = "", color: str = "#ff4f8b", serve: str = "none",
                        on_menu: bool = True, keep_in_library: bool = True) -> dict:
    """Create a recipe. ingredients: what the machine pours, list of {ingredient, ml} for a regular size, max 6.
    by_hand: ice, soda toppers, bitters, garnishes as {item, note, when: before|after}. Everything is mixed in the
    stirrer cup, so ice goes in the serving glass (when=before). serve: rocks, tall, shaken, stirred or none.
    keep_in_library=false makes a menu-only recipe that is deleted when it leaves the menu."""
    d = await _call(create_recipe_api(RecipeIn(name=name, ingredients=ingredients, hand=by_hand or [], description=description,
                                               color=color, serve=serve, on_menu=on_menu, in_library=keep_in_library)))
    return {"id": d["id"], "name": d["name"], "on_menu": d["on_menu"], "in_library": d["in_library"]}


@mcp_server.tool(annotations=ACT)
async def remove_from_menu(drink: str) -> dict:
    """Take a drink off the menu by name or id. It stays in the library unless it was menu-only."""
    d = _find_drink(drink)
    return await _call(menu_remove(d["id"]))


@mcp_server.tool(annotations=DESTRUCT)
async def delete_recipe(recipe_id: str) -> dict:
    """Delete a recipe everywhere (library, menu and themes) by id. Built-ins can be restored later."""
    return await _call(delete_recipe_api(recipe_id))


@mcp_server.tool(name="clear_menu", annotations=DESTRUCT)
async def clear_menu_tool() -> dict:
    """Take every drink off the menu. Recipes stay in the library and can be put back."""
    return await _call(clear_menu())


@mcp_server.tool(name="unload_all", annotations=DESTRUCT)
async def unload_all_tool(clear_menu: bool = True, clear_guests: bool = True) -> dict:
    """End the party: mark all six stations empty, end the theme and (by default) clear the menu and
    guest names. A person must then drain each station that had something in it (run_pump with up to
    750 ml into a jug)."""
    r = await _call(unload_all(Unload(clear_menu=clear_menu, clear_guests=clear_guests)))
    todo = [f"Station {s}: drain the {ing} into a jug, then clean it" for s, ing in r["was"].items()]
    return {**r, "to_do_at_the_machine": todo}


@mcp_server.tool(annotations=RO)
def list_themes() -> list[dict]:
    """Party themes. Each picks six ingredients that make most of its drinks."""
    names = {r["id"]: r["name"] for r in db.q("SELECT id, name FROM recipes")}
    return [{"id": t["id"], "name": t["name"], "tagline": t["tagline"],
             "drinks": [names[i] for i in t["drinks"] if i in names]} for t in db.themes()]


@mcp_server.tool(annotations=ACT)
async def save_theme(name: str, recipe_ids: list[str], tagline: str = "", color: str = "#ff4f8b",
                     theme_id: str = "") -> dict:
    """Create a theme, or replace one when theme_id is given. recipe_ids: library recipe ids, most important first."""
    body = ThemeIn(name=name, tagline=tagline, color=color, drinks=recipe_ids)
    t = await _call(update_theme_api(theme_id, body) if theme_id else create_theme_api(body))
    return {"id": t["id"], "name": t["name"], "drinks": len(t["drinks"])}


@mcp_server.tool(annotations=RO)
async def plan_theme(theme: str, library_ids: list[str] | None = None) -> dict:
    """Preview the best station layout for a theme (or for a custom list of library drink ids). Changes nothing."""
    return await _call(plan_preview(PlanRequest(theme=theme or None, drink_ids=library_ids)))


@mcp_server.tool(annotations=DESTRUCT)
async def apply_theme(theme: str, library_ids: list[str] | None = None, replace_menu: bool = True, tidy: bool = True) -> dict:
    """Load a theme: renames stations and updates the menu. replace_menu clears the menu first so only the
    theme's drinks show (own recipes are kept on a shelf). A person must then empty, clean and refill
    every station marked 'new' at the machine."""
    r = await _call(plan_apply(PlanRequest(theme=theme or None, drink_ids=library_ids, tidy=tidy, replace_menu=replace_menu)))
    todo = [f"Station {s}: " + (f"empty and clean out {x['was']}, then " if x.get("was") else "") + f"fill with {x['ingredient']}"
            for s, x in r["stations"].items() if x["status"] == "new"]
    return {"covered": f"{r['covered']} of {r['total']} drinks", "added": r["added"], "removed": r["removed"],
            "to_do_at_the_machine": todo}


@mcp_server.tool(annotations=ACT)
async def run_pump(station: str, ml: float, cup_ready: bool = False) -> dict:
    """Maintenance: run one station's pump for ml (for priming, draining or cleaning). Waits for a glass or jug on the tray.
    If it says a used cup is on the tray, ask the person to swap it for an empty one,
    then call again with cup_ready=true."""
    await _call(maint_pump(Flush(station=station, ml=ml, cup_ready=cup_ready)))
    return {"running": station.upper(), "ml": ml, "next": "Put a jug or the mixer cup on the tray."}


_mcp_asgi = mcp_server.streamable_http_app(
    streamable_http_path="/mcp", json_response=True, stateless_http=True,
    # Bearer keys protect this endpoint, and a browser being tricked into calling it has no key.
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))


class McpGate:
    """Sends /mcp to the MCP server after checking the API key; everything else goes to FastAPI."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].rstrip("/") == "/mcp":
            hdrs = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
            h = hdrs.get("authorization", "")
            if not (h[:7].lower() == "bearer " and auth.check_key(h[7:].strip())):
                body = b'{"error":"API key required: Authorization: Bearer bk_..."}'
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"), (b"www-authenticate", b"Bearer")]})
                await send({"type": "http.response.body", "body": body})
                return
            scope = {**scope, "path": "/mcp"}
            return await _mcp_asgi(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(McpGate)


@app.get("/", include_in_schema=False)
async def index():
    return FileResponse(BASE / "static" / "index.html",
                        headers={"Cache-Control": "no-cache, no-transform"})
