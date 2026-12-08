"""Barsys house server: FastAPI + web UI, one shared BLE connection to the machine."""

from __future__ import annotations

import logging
import os
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response, Security, WebSocket, WebSocketDisconnect
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from barsys import library as lib
from barsys import protocol as p
from barsys.auth import COOKIE, SESSION_DAYS, Auth
from barsys.client import BarsysClient
from barsys.store import Store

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

store = Store(DATA_DIR / "barsys.json")


HAND_VERSION = 2   # 2: everything is mixed in the stirrer cup; ice goes in the serving glass


def _migrate(d: dict) -> None:
    by_name = {" ".join(x["name"].lower().split()): x for x in lib.DRINKS}
    redo = d.get("hand_version", 1) < HAND_VERSION
    d["hand_version"] = HAND_VERSION
    for x in d.get("drinks", []) + d.get("saved", []):
        if "hand" in x and not redo:
            continue
        if "hand" in x:   # own recipes: drop shaker/mixing-glass steps that the stirrer cup replaces
            x["hand"] = [h for h in x["hand"] if h["item"].lower() not in ("shaker tin", "mixing glass")]
        src = lib.BY_ID.get(x.get("source", "")) or by_name.get(" ".join(x["name"].lower().split()))
        if src and [i["ingredient"] for i in x["ingredients"]] == [i["ingredient"] for i in src["ingredients"]]:
            x["hand"], x["extra"] = src["hand"], ""
        else:
            x.setdefault("hand", [])


store.update(_migrate)
auth = Auth(DATA_DIR, ADMIN_PIN)
def _remember_machine(rec: dict | None) -> None:
    def fn(d):
        d["machine"] = rec
    store.update(fn)


machine = BarsysClient(address=(os.getenv("BARSYS_ADDRESS") or "").upper() or None,
                       name_prefix=os.getenv("BARSYS_NAME_PREFIX", "BARSYS"),
                       remembered=store.read().get("machine"), on_remember=_remember_machine)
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
    machine.start()
    async with mcp_server.session_manager.run():
        yield
    await machine.stop()


app = FastAPI(title="Pour Decisions API", version="1.0", description="\nControl a **Barsys 360** cocktail machine over the house network: see what's loaded, pour drinks,\nmanage recipes and stations, plan party themes and run maintenance.\n\n### Authentication\n* **Guest** endpoints (read state, pour a drink from the menu, mix your own, cancel) need no key,\n  just like the touch screen.\n* Everything else needs an **admin**: either the browser session cookie from the PIN pad, or an\n  **API key** sent as `Authorization: Bearer bk_…`. Create keys in the web app under\n  **Maintenance → Apps and AI agents**. Click **Authorize** above and paste one to try calls here.\n\n### Pouring\nPour calls return straight away. The machine then waits until it senses a glass on the tray, pours,\nand asks for the glass to be lifted. Follow progress with `GET /api/state` (field `machine.phase`:\n`waiting_glass → pouring → remove_glass → done`) or the `/ws` WebSocket, which pushes the full state\non every change. Only one drink runs at a time; a second pour gets **409**.\n\n### Units\nAll amounts are **millilitres**. Stations are letters **A–F**.\n\n### AI agents (MCP)\nAn MCP server is built in at **`/mcp`** (streamable HTTP). It uses the same API keys as a Bearer token.\n", openapi_tags=[{'name': 'guest', 'description': 'What anyone at the bar can do. No key needed.'}, {'name': 'stations', 'description': "What's loaded in stations A–F. Admin."}, {'name': 'recipes', 'description': 'The drinks menu. Admin.'}, {'name': 'library', 'description': 'Built-in recipes, party themes and the station planner.'}, {'name': 'maintenance', 'description': 'Direct machine control: pumps, stop, calibrate, raw commands. Admin.'}, {'name': 'admin', 'description': 'PIN sessions and API keys.'}, {'name': 'system', 'description': 'Health check.'}],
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


class CustomPour(BaseModel):
    portions: list[Portion]
    who: str = ""
    name: str = "Custom mix"


class DrinkPour(BaseModel):
    scale: float = Field(1.0, ge=0.25, le=3.0, description="Size: 0.75 small, 1 regular, 1.5 large")
    who: str = Field("", description="Who it's for, shown on screen")


class StationUpdate(BaseModel):
    ingredient: str = Field("", max_length=60)


class Ingredient(BaseModel):
    ingredient: str = Field(min_length=1, max_length=60)
    ml: float = Field(gt=0, le=MAX_STATION_ML)


class HandItem(BaseModel):
    item: str = Field(min_length=1, max_length=40, description="e.g. Ice, Soda water, Lime wedge", examples=["Ice"])
    note: str = Field("", max_length=100, description="How much or what to do", examples=["Fill the glass before pouring"])
    when: str = Field("after", pattern="^(before|after)$", description="'before' the machine pours, or 'after' to finish")


class Drink(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    color: str = Field("#ff4f8b", pattern=r"^#[0-9a-fA-F]{6}$")
    description: str = Field("", max_length=140)
    hand: list["HandItem"] = Field([], max_length=12, description="Ingredients and steps done by hand: ice, toppers, garnishes")
    extra: str = Field("", max_length=200, description="Any other note, e.g. 'Serve in a coupe.'")
    source: str = Field("", max_length=60, description="Library id this drink came from, if any")
    ingredients: list[Ingredient] = Field(min_length=1, max_length=6)


class Flush(BaseModel):
    station: str
    ml: float = Field(gt=0, le=STATION_CAPACITY_ML)


class Raw(BaseModel):
    command: str = Field(min_length=1, max_length=120)


class Pin(BaseModel):
    pin: str = Field(min_length=4, max_length=32, pattern=r"^\d+$")


class MaintCommand(BaseModel):
    key: str


# ---- helpers -----------------------------------------------------------------
def _norm(s: str) -> str:
    return " ".join(s.lower().split())


def station_map() -> dict[str, str]:
    """ingredient name (normalised) -> station letter"""
    return {_norm(st["ingredient"]): letter
            for letter, st in store.read()["stations"].items() if st.get("ingredient")}


def drink_missing(drink: dict, smap: dict[str, str]) -> list[str]:
    return [i["ingredient"] for i in drink["ingredients"] if _norm(i["ingredient"]) not in smap]


# Fresh ingredients go off in the lines; the official app blocks pouring after 24 h.
PERISHABLE = re.compile(r"juice|lime|lemon|orange|grapefruit|cranberr|pineapple|cream|milk|egg|pur[eé]e|coconut|fresh|smoothie|tomato", re.I)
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


def full_state(admin: bool) -> dict:
    data = store.read()
    smap = station_map()
    drinks = [{**d, "missing": drink_missing(d, smap),
               "total_ml": sum(i["ml"] for i in d["ingredients"])} for d in data["drinks"]]
    stations = {k: station_info(v) for k, v in data["stations"].items()}
    th = lib.THEME_BY_ID.get(data.get("theme") or "")
    out = {"theme": {"id": th["id"], "name": th["name"], "color": th["color"]} if th else None,"machine": machine.state(), "stations": stations, "drinks": drinks,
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


async def do_pour(portions: list[tuple[str, float]], job: dict) -> dict:
    require_ready()
    total = sum(ml for _, ml in portions)
    if total <= 0:
        raise HTTPException(400, "Nothing to pour")
    if total > MAX_DRINK_ML:
        raise HTTPException(400, f"That's {total:.0f} ml, over the {MAX_DRINK_ML:.0f} ml limit")
    merged: dict[str, float] = {}
    for st, ml in portions:
        merged[st] = merged.get(st, 0) + ml
    try:
        await machine.pour([(s, round(ml)) for s, ml in merged.items()], job)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except ConnectionError as e:
        raise HTTPException(503, str(e))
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
    drink = next((d for d in store.read()["drinks"] if d["id"] == drink_id), None)
    if not drink:
        raise HTTPException(404, "Drink not found")
    smap = station_map()
    missing = drink_missing(drink, smap)
    if missing:
        raise HTTPException(400, "Not loaded on the machine: " + ", ".join(missing))
    portions = [(smap[_norm(i["ingredient"])], i["ml"] * body.scale) for i in drink["ingredients"]]
    return await do_pour(portions, {"name": drink["name"], "who": body.who.strip()[:30],
                                    "drink_id": drink_id, "scale": body.scale})


@app.post("/api/pour/custom", tags=["guest"], summary="Pour your own mix by station")
async def pour_custom_api(body: CustomPour):
    portions = [(x.station.upper(), x.ml) for x in body.portions if x.ml > 0]
    return await do_pour(portions, {"name": body.name[:40] or "Custom mix", "who": body.who.strip()[:30],
                                    "portions": [{"station": s, "ml": m} for s, m in portions]})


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


# ---- admin: bar setup + recipes ------------------------------------------------------
@app.put("/api/stations/{letter}", dependencies=ADMIN, tags=["stations"], summary="Set what's in a station")
async def set_station_api(letter: str, body: StationUpdate):
    letter = letter.upper()
    if letter not in p.STATIONS:
        raise HTTPException(404, "Unknown station")
    new = body.ingredient.strip()

    def fn(d):
        old = d["stations"].get(letter, {})
        same = old.get("ingredient", "").lower() == new.lower()
        d["stations"][letter] = {"ingredient": new,
                                 "loaded_at": old.get("loaded_at") if same else (time.time() if new else None)}
    store.update(fn)
    await push_state()
    return {"ok": True}


class Unload(BaseModel):
    clear_menu: bool = Field(True, description="Also take every drink off the menu (own recipes are kept on the shelf)")


@app.post("/api/unload", dependencies=ADMIN, tags=["stations"], summary="Unload everything: clear all stations")
async def unload_all(body: Unload = Unload()):
    """Marks all six stations empty, ends the theme, and (by default) clears the menu.
    Returns what was in each station so someone can drain them at the machine."""
    out = {"was": {}, "menu_cleared": False}

    def fn(d):
        for s in p.STATIONS:
            ing = d["stations"].get(s, {}).get("ingredient", "")
            if ing:
                out["was"][s] = ing
            d["stations"][s] = {"ingredient": "", "loaded_at": None}
        d["theme"] = None
        if body.clear_menu:
            _clear_menu(d)
            out["menu_cleared"] = True
    store.update(fn)
    await push_state()
    return out


@app.post("/api/stations/{letter}/refilled", dependencies=ADMIN, tags=["stations"], summary="Mark a station cleaned and refilled")
async def station_refilled(letter: str):
    """Fresh batch poured in after cleaning: restart the 24 h clock."""
    letter = letter.upper()
    if letter not in p.STATIONS:
        raise HTTPException(404, "Unknown station")
    store.update(lambda d: d["stations"].setdefault(letter, {}).__setitem__("loaded_at", time.time()))
    await push_state()
    return {"ok": True}


@app.post("/api/drinks", dependencies=ADMIN, tags=["recipes"], summary="Add a recipe")
async def add_drink(body: Drink):
    drink = {"id": Store.new_id(), **body.model_dump()}
    store.update(lambda d: d["drinks"].append(drink))
    await push_state()
    return drink


@app.put("/api/drinks/{drink_id}", dependencies=ADMIN, tags=["recipes"], summary="Replace a recipe")
async def edit_drink(drink_id: str, body: Drink):
    def fn(d):
        for i, dr in enumerate(d["drinks"]):
            if dr["id"] == drink_id:
                d["drinks"][i] = {"id": drink_id, **body.model_dump()}
                return
        raise HTTPException(404, "Drink not found")
    store.update(fn)
    await push_state()
    return {"ok": True}


@app.delete("/api/drinks/{drink_id}", dependencies=ADMIN, tags=["recipes"], summary="Delete a recipe")
async def delete_drink(drink_id: str):
    store.update(lambda d: d.__setitem__("drinks", [x for x in d["drinks"] if x["id"] != drink_id]))
    await push_state()
    return {"ok": True}


# ---- drink library + themes --------------------------------------------------------
class LibraryAdd(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=80, description="Library drink ids to add to the menu")


class PlanRequest(BaseModel):
    theme: str | None = Field(None, description="Theme id from GET /api/library")
    drink_ids: list[str] | None = Field(None, max_length=80, description="Library drink ids; overrides the theme's list")
    tidy: bool = Field(True, description="On apply: remove library drinks from the menu that the new stations can't make")
    replace_menu: bool = Field(False, description="On apply: clear the whole menu first (see POST /api/menu/clear), then add the theme's drinks")


def _clear_menu(d: dict) -> tuple[int, int]:
    """Empty the menu. Built-in library drinks just go (they can be re-added); your own recipes
    move to d['saved'] so nothing you wrote is lost. Returns (removed, saved)."""
    lib_names = {_norm(x["name"]) for x in lib.DRINKS}
    saved = d.setdefault("saved", [])
    have = {_norm(x["name"]) for x in saved}
    n_saved = 0
    for x in d["drinks"]:
        if x.get("source") or _norm(x["name"]) in lib_names:
            continue
        if _norm(x["name"]) not in have:
            saved.append(x)
            have.add(_norm(x["name"]))
            n_saved += 1
    removed = len(d["drinks"])
    d["drinks"] = []
    d["theme"] = None
    return removed, n_saved


def _on_menu(drinks: list[dict]) -> set[str]:
    return {x.get("source") or "" for x in drinks} | {_norm(x["name"]) for x in drinks}


def _library_view(data: dict) -> list[dict]:
    smap = {_norm(st.get("ingredient", "")) for st in data["stations"].values() if st.get("ingredient")}
    menu = _on_menu(data["drinks"])
    return [{**x, "missing": [i["ingredient"] for i in x["ingredients"] if _norm(i["ingredient"]) not in smap],
             "total_ml": sum(i["ml"] for i in x["ingredients"]),
             "on_menu": x["id"] in menu or _norm(x["name"]) in menu} for x in lib.DRINKS]


def _make_plan(body: PlanRequest, data: dict) -> tuple[dict, list[dict], dict | None]:
    theme = lib.THEME_BY_ID.get(body.theme or "")
    if body.theme and not theme:
        raise HTTPException(404, "Unknown theme")
    ids = body.drink_ids if body.drink_ids is not None else (theme["drinks"] if theme else [])
    drinks = [lib.BY_ID[i] for i in ids if i in lib.BY_ID]
    if not drinks:
        raise HTTPException(400, "Pick a theme or at least one drink")
    weights = lib.theme_weights(len(drinks)) if theme and body.drink_ids is None else [1.0] * len(drinks)
    current = {s: data["stations"].get(s, {}).get("ingredient", "") for s in p.STATIONS}
    return lib.plan(drinks, weights, current, list(p.STATIONS)), drinks, theme


@app.get("/api/library", tags=["library"], summary="Built-in drinks and party themes")
async def library():
    """Every built-in recipe (with what's missing from the current stations and
    whether it's already on the menu) plus the party themes."""
    data = store.read()
    smap = {_norm(st.get("ingredient", "")) for st in data["stations"].values() if st.get("ingredient")}
    menu = {_norm(x["name"]) for x in data["drinks"]}
    saved = [{"id": "saved:" + x["id"], "name": x["name"], "color": x.get("color", "#ff4f8b"),
              "description": x.get("description", ""), "ingredients": x["ingredients"], "extra": x.get("extra", ""), "hand": x.get("hand", []),
              "zero_proof": False, "saved": True, "on_menu": _norm(x["name"]) in menu,
              "missing": [i["ingredient"] for i in x["ingredients"] if _norm(i["ingredient"]) not in smap],
              "total_ml": sum(i["ml"] for i in x["ingredients"])} for x in data.get("saved", [])]
    return {"themes": lib.THEMES, "drinks": _library_view(data), "saved": saved}


@app.post("/api/library/add", dependencies=ADMIN, tags=["library"], summary="Add library drinks to the menu")
async def library_add(body: LibraryAdd):
    added = []

    def fn(d):
        menu = _on_menu(d["drinks"])
        for i in body.ids:
            if i.startswith("saved:"):   # one of your own recipes, back from the shelf
                x = next((r for r in d.get("saved", []) if r["id"] == i[6:]), None)
                if x and _norm(x["name"]) not in menu:
                    d["drinks"].append(x)
                    d["saved"] = [r for r in d["saved"] if r["id"] != x["id"]]
                    added.append(x["name"])
                continue
            x = lib.BY_ID.get(i)
            if x and i not in menu and _norm(x["name"]) not in menu:
                d["drinks"].append({"id": Store.new_id(), "name": x["name"], "color": x["color"],
                                    "description": x["description"], "ingredients": x["ingredients"],
                                    "extra": x["extra"], "hand": x["hand"], "source": x["id"]})
                added.append(x["name"])
    store.update(fn)
    await push_state()
    return {"added": added}


@app.post("/api/menu/clear", dependencies=ADMIN, tags=["recipes"], summary="Clear the whole menu")
async def clear_menu():
    """Takes every drink off the menu. Built-in drinks can be re-added from the library;
    your own recipes are kept under `saved` in GET /api/library and can be added back."""
    out = {}

    def fn(d):
        out["removed"], out["saved"] = _clear_menu(d)
    store.update(fn)
    await push_state()
    return out


@app.post("/api/plan", dependencies=ADMIN, tags=["library"], summary="Preview the best six stations for a theme")
async def plan_preview(body: PlanRequest):
    """Chooses up to six ingredients that make the most drinks in the theme,
    keeping what's already loaded where it can. Changes nothing."""
    result, _, theme = _make_plan(body, store.read())
    return {**result, "theme": theme["id"] if theme else None}


@app.post("/api/plan/apply", dependencies=ADMIN, tags=["library"], summary="Load a theme: set stations and the menu")
async def plan_apply(body: PlanRequest):
    """Sets the station names to the plan, adds the drinks it can make to the
    menu, and (with tidy) removes library drinks the new stations can't make.
    You still have to empty, clean and refill the stations marked new by hand."""
    result, drinks, theme = _make_plan(body, store.read())
    covered = {x["id"] for x in result["drinks"] if not x["missing"]}
    added, removed = [], []

    def fn(d):
        now = time.time()
        for s, st in result["stations"].items():
            if st["status"] == "new":
                d["stations"][s] = {"ingredient": st["ingredient"], "loaded_at": now}
        have = {_norm(v.get("ingredient", "")) for v in d["stations"].values() if v.get("ingredient")}
        if body.replace_menu:
            n, _ = _clear_menu(d)
            removed.extend(["(whole menu)"] if n else [])
        elif body.tidy:
            keep = []
            for x in d["drinks"]:
                if x.get("source") and any(_norm(i["ingredient"]) not in have for i in x["ingredients"]):
                    removed.append(x["name"])
                else:
                    keep.append(x)
            d["drinks"] = keep
        menu = _on_menu(d["drinks"])
        for x in drinks:
            if x["id"] in covered and x["id"] not in menu and _norm(x["name"]) not in menu:
                d["drinks"].append({"id": Store.new_id(), "name": x["name"], "color": x["color"],
                                    "description": x["description"], "ingredients": x["ingredients"],
                                    "extra": x["extra"], "hand": x["hand"], "source": x["id"]})
                added.append(x["name"])
        d["theme"] = theme["id"] if theme else None
    store.update(fn)
    await push_state()
    return {**result, "added": added, "removed": removed}


# ---- admin: maintenance (manual control, works even mid-drink) -------------------------
@app.post("/api/maint/pump", dependencies=ADMIN, tags=["maintenance"], summary="Run one station's pump")
async def maint_pump(body: Flush):
    require_connected()
    try:
        await machine.flush(body.station.upper(), body.ml,
                            {"name": f"Pump {body.station.upper()} · {body.ml:g} ml", "who": "maintenance"})
    except ValueError as e:
        raise HTTPException(400, str(e))
    return machine.state()


@app.post("/api/maint/pour", dependencies=ADMIN, tags=["maintenance"], summary="Run several pumps at once")
async def maint_pour(body: CustomPour):
    """Run several pumps in one frame (same as a drink, but skips the busy check)."""
    require_connected()
    portions = [(x.station.upper(), x.ml) for x in body.portions if x.ml > 0]
    try:
        await machine.pour(portions, {"name": "Several pumps", "who": "maintenance"})
    except ValueError as e:
        raise HTTPException(400, str(e))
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
        await machine.send(cmd)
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
        raise HTTPException(503, f"Bluetooth search failed: {e}")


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
    ds = store.read()["drinks"]
    q = _norm(drink)
    hit = (next((d for d in ds if d["id"] == drink), None) or next((d for d in ds if _norm(d["name"]) == q), None)
           or next((d for d in ds if q and q in _norm(d["name"])), None))
    if not hit:
        raise ToolError(f"No drink called '{drink}' on the menu. Use list_menu, or add one from the library.")
    return hit


def _brief_machine() -> dict:
    m = machine.state()
    return {k: m.get(k) for k in ("connected", "phase", "status_text", "active_job")}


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
async def pour_drink(drink: str, size: str = "regular", for_whom: str = "") -> dict:
    """Pour a drink from the menu by name or id. size is small, regular or large.
    The machine then waits for a glass on the tray: tell the person to place one."""
    d = _find_drink(drink)
    scale = SIZES.get(size.lower())
    if scale is None:
        raise ToolError("size must be small, regular or large")
    await _call(pour_drink_api(d["id"], DrinkPour(scale=scale, who=for_whom)))
    hand = d.get("hand", [])
    before = [f"{h['item']}: {h['note']}" if h.get("note") else h["item"] for h in hand if h["when"] == "before"]
    after = [f"{h['item']}: {h['note']}" if h.get("note") else h["item"] for h in hand if h["when"] == "after"]
    return {"pouring": d["name"], "size": size,
            "next": "Put the mixer cup on the tray; it starts by itself and stirs the drink. Meanwhile get the glass ready. "
                    "When it's done, pour the mix into the glass and finish it.",
            "before_pouring": before, "to_finish": after, "machine": _brief_machine()}


@mcp_server.tool(annotations=ACT)
async def pour_custom(portions: list[Portion], name: str = "Custom mix", for_whom: str = "") -> dict:
    """Pour a custom mix: a list of {station: 'A'-'F', ml}. Check get_bar_status for what each station holds."""
    await _call(pour_custom_api(CustomPour(portions=portions, name=name, who=for_whom)))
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
    """Search the ~70 built-in recipes by name or ingredient. theme filters to a theme id (see list_themes).
    ready_only keeps drinks the current stations can make."""
    data = store.read()
    view = _library_view(data)
    if theme:
        t = lib.THEME_BY_ID.get(theme)
        if not t:
            raise ToolError("Unknown theme. Use list_themes.")
        view = [x for x in view if x["id"] in t["drinks"]]
    q = _norm(query)
    if q:
        view = [x for x in view if q in _norm(x["name"]) or any(q in _norm(i["ingredient"]) for i in x["ingredients"])]
    if ready_only:
        view = [x for x in view if not x["missing"]]
    return [{"id": x["id"], "name": x["name"], "ingredients": x["ingredients"], "by_hand": x["hand"], "serve": x["serve"],
             "zero_proof": x["zero_proof"], "missing": x["missing"], "on_menu": x["on_menu"]} for x in view[:max(1, limit)]]


@mcp_server.tool(annotations=ACT)
async def add_drinks_to_menu(library_ids: list[str]) -> dict:
    """Add built-in library drinks to the menu by id (from search_drink_library)."""
    return await _call(library_add(LibraryAdd(ids=library_ids)))


@mcp_server.tool(annotations=ACT)
async def create_recipe(name: str, ingredients: list[Ingredient], by_hand: list[HandItem] | None = None,
                        description: str = "", color: str = "#ff4f8b") -> dict:
    """Add a new recipe to the menu. ingredients: what the machine pours, list of {ingredient, ml} for a regular
    size, max 6. by_hand: ice, soda toppers, bitters, garnishes as {item, note, when: before|after}.
    Include Ice when the drink is served over ice (when=before) or shaken/stirred with ice (when=after)."""
    d = await _call(add_drink(Drink(name=name, ingredients=ingredients, hand=by_hand or [], description=description, color=color)))
    return {"id": d["id"], "name": d["name"]}


@mcp_server.tool(annotations=DESTRUCT)
async def delete_recipe(drink: str) -> dict:
    """Remove a drink from the menu by name or id."""
    d = _find_drink(drink)
    await _call(delete_drink(d["id"]))
    return {"deleted": d["name"]}


@mcp_server.tool(name="clear_menu", annotations=DESTRUCT)
async def clear_menu_tool() -> dict:
    """Take every drink off the menu. Your own recipes are kept and can be re-added from the library (ids start with saved:)."""
    return await _call(clear_menu())


@mcp_server.tool(name="unload_all", annotations=DESTRUCT)
async def unload_all_tool(clear_menu: bool = True) -> dict:
    """Unload everything: mark all six stations empty, end the theme and (by default) clear the menu.
    A person must then drain each station that had something in it (run_pump with up to 750 ml into a jug)."""
    r = await _call(unload_all(Unload(clear_menu=clear_menu)))
    return {**r, "to_do_at_the_machine": [f"Station {s}: drain the {ing} into a jug, then clean it" for s, ing in r["was"].items()]}


@mcp_server.tool(annotations=RO)
def list_themes() -> list[dict]:
    """Party themes. Each picks six ingredients that make most of its drinks."""
    return [{"id": t["id"], "name": t["name"], "tagline": t["tagline"],
             "drinks": [lib.BY_ID[i]["name"] for i in t["drinks"]]} for t in lib.THEMES]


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
async def run_pump(station: str, ml: float) -> dict:
    """Maintenance: run one station's pump for ml (for priming, draining or cleaning). Waits for a glass or jug on the tray."""
    await _call(maint_pump(Flush(station=station, ml=ml)))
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
