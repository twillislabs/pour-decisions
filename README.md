<p align="center">
  <img src="static/icon.svg" alt="Pour Decisions logo" width="128">
</p>

<h1 align="center">Pour Decisions</h1>

<p align="center">
  <b>Your Barsys 360, run by the whole party.</b><br>
  A self-hosted web app, REST API and MCP server for the Barsys 360 cocktail machine.
</p>

<p align="center">
  <a href="https://github.com/twillislabs/pour-decisions/actions/workflows/ci.yml"><img src="https://github.com/twillislabs/pour-decisions/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776ab" alt="Python 3.12+">
  <img src="https://img.shields.io/badge/FastAPI-SQLite-009688" alt="FastAPI and SQLite">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-ff4f8b" alt="MIT license"></a>
</p>

<p align="center">
  <img src="docs/screenshots/menu.png" alt="The drinks menu on a tablet in kiosk mode" width="820">
</p>

The Barsys 360 is a lovely machine with one small catch: it talks to one phone at a time, over
Bluetooth, and that phone belongs to whoever set it up. Pour Decisions moves that job to a little
server in your house. It holds the Bluetooth connection, and anyone on your Wi-Fi gets the bar on
their phone, a tablet on the wall, or a touchscreen next to the machine. Guests tap a drink, put the
mixer cup on the tray, and the machine does the rest.

## What it does

- **A menu anyone can use.** Big, bright cards, a live pour screen, and Small / Regular / Large.
  Everything is mixed in the Barsys stirrer cup, so each drink tells you what to do with the glass
  while it mixes (ice, a salted rim) and how to finish it (top with soda, garnish).
- **Mix your own.** Six sliders, one per station, with a glass that fills as you go.
- **Party themes that do the maths.** Pick "Tiki & tropical" and the planner tries every combination
  of six ingredients to find the set that makes the most of the theme's drinks. It keeps what's
  already loaded where it can, so you swap as few stations as possible.
- **A drink library you can make your own.** About 70 built-in recipes and 10 themes, all editable,
  plus your own. Edited a built-in? One tap puts the original back.
- **"What can I make with…"** List what's in the cupboard and it shows every drink those make, the
  ones you're one bottle short of, and which single extra ingredient would unlock the most.
- **Dark by default.** Easy on the eyes in a dim room. Any screen can flip to light with the sun/moon
  button, or follow the device.
- **Set up in five minutes.** On first run a guide asks for an admin PIN, finds the machine,
  and fills the stations from a party theme. Run it again any time from Maintenance.
- **A QR code for guests.** Print a sign from Maintenance; anyone on the same Wi-Fi scans it and
  lands on the menu.
- **Kiosk mode.** No scrolling, swipe between pages, the screen stays awake, and it wanders back to
  the menu when nobody's touching it. Made for a wall tablet or a Raspberry Pi with a touchscreen.
- **Admin behind a PIN.** Stations, recipes, maintenance (run pumps, drain, calibrate, raw
  commands) and a live log of everything the machine says.
- **Built for robots too.** A documented REST API with Swagger, API keys, and an MCP server, so you
  can say "make me a margarita" to Claude and mean it.

<table>
  <tr>
    <td><img src="docs/screenshots/drink.png" alt="A drink with its by-hand steps"></td>
    <td><img src="docs/screenshots/party-planner.png" alt="The party planner choosing six stations"></td>
  </tr>
  <tr>
    <td align="center">Every drink knows its by-hand steps</td>
    <td align="center">The planner picks six stations for a theme</td>
  </tr>
  <tr>
    <td><img src="docs/screenshots/pouring.png" alt="A drink being poured"></td>
    <td><img src="docs/screenshots/setup.png" alt="The setup guide connecting the machine"></td>
  </tr>
  <tr>
    <td align="center">The glass fills as each pump runs</td>
    <td align="center">A setup guide walks you through the first run</td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/screenshots/library.png" alt="The library page"></td>
  </tr>
  <tr>
    <td colspan="2" align="center">The library: every recipe and theme, editable</td>
  </tr>
</table>

## Quick start

You need a Linux machine with Bluetooth within about 10 m of the Barsys (a Raspberry Pi is
plenty) and Docker.

```bash
git clone https://github.com/twillislabs/pour-decisions.git
cd pour-decisions
cp .env.example .env            # optional: every setting has a sensible default
docker compose up -d --build
```

Open `http://<that-machine>:8420`. Tap **Admin** to choose a PIN, then **Stations** to tell the bar
what's in each station, or **Plan a party** to let it decide. Switch the Barsys on and the server
finds it by itself and remembers it.

Close the official Barsys app first: the machine accepts one connection at a time.

<details>
<summary>Building for a small Raspberry Pi</summary>

The image builds on amd64, arm64 and 32-bit ARM (`armv7l`). On 32-bit Raspberry Pi OS a few
dependencies have no prebuilt wheels, so the build compiles them. A Pi with 1 GB of RAM or more
manages that. A Pi Zero 2 W (512 MB) can run out of memory and reset partway through the build.
On a Pi that small, build the image on another machine and copy it over:

```bash
# on a Linux or WSL machine with Docker, in the repository folder
docker run --privileged --rm tonistiigi/binfmt --install arm   # once: ARM emulation
docker buildx build --platform linux/arm/v7 -t pour-decisions-barsys --load .
docker save pour-decisions-barsys | gzip | ssh pi@<pi> 'gunzip | docker load'

# on the Pi, in the repository folder: starts the copied image without building
docker compose up -d
```

</details>

<details>
<summary>Running without Docker</summary>

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app:app --host 0.0.0.0 --port 8420
```

The process needs access to BlueZ on the system D-Bus. In Docker, `compose.yaml` mounts
`/run/dbus` and sets `apparmor=unconfined` on this one container, because Docker's default AppArmor
profile blocks the D-Bus calls BlueZ needs.
</details>

## Configuration

All optional. Put them in `.env` (see `.env.example`).

| Variable | Default | What it does |
|---|---|---|
| `BARSYS_ADDRESS` | *(auto)* | Bluetooth address of the machine. Blank finds the first device named `BARSYS*` and remembers it. Admins can also search and pick one under **Maintenance → Machine connection**. |
| `BARSYS_ADMIN_PIN` | *(blank)* | Fixed admin PIN. Blank lets you choose one in the app (stored as a scrypt hash). |
| `BARSYS_PORT` | `8420` | Port on the host. |
| `BARSYS_MAX_DRINK_ML` | `350` | Refuse any drink bigger than this. |
| `BARSYS_MAX_STATION_ML` | `200` | Most any one station may pour into a drink. |
| `BARSYS_STATION_CAPACITY_ML` | `750` | A full station; the largest single maintenance run (used by **Drain**). |
| `BARSYS_SECURE_COOKIE` | `0` | Set to `1` when served over HTTPS. |
| `BARSYS_BLE` | `1` | `0` runs without Bluetooth, for development and CI. `mock` adds a pretend machine that shows as connected and plays pours out on a timer, for demos and screenshots. |

For a kiosk, open `http://<host>:8420/?kiosk=1` once on that device. On a Pi:
`chromium --kiosk --noerrdialogs http://localhost:8420/?kiosk=1`.

## How it works

```mermaid
flowchart LR
  subgraph net [House network]
    P[Phones and tablets] -- HTTP + WebSocket --> S
    A[Scripts / Home Assistant] -- REST + API key --> S
    C[AI agents] -- MCP + API key --> S
  end
  S[FastAPI server] -- one BLE link --> B[(Barsys 360)]
  S --- D[(SQLite)]
```

- **One connection, many screens.** `barsys/client.py` owns the BLE link (via
  [bleak](https://github.com/hbldh/bleak)), reconnects on its own when the machine restarts, and
  turns the machine's replies into events. The server pushes the full state to every browser over a
  WebSocket, so every screen shows the same pour in real time.
- **One drink at a time.** The machine pours one drink at a time; a second request gets a friendly
  409 naming whose drink is in progress.
- **Storage.** Everything lives in one SQLite file, `data/pour-decisions.db` (WAL mode, foreign keys
  on, schema versioned with `PRAGMA user_version`). Recipes are a single table: "on the menu" and
  "in the library" are flags, so editing a recipe changes it everywhere at once. Built-in recipes and
  themes are copied in once and are then yours to edit or delete. Admins can download a consistent
  backup from **Maintenance**.
- **The planner.** `barsys/library.py` scores every 6-ingredient set drawn from the 18 most useful
  ingredients in a theme (bitmasks, so it's quick enough for a Pi), weighted towards the theme's
  headline drinks, and breaks ties in favour of what's already loaded.
- **Security.** Guests can read the menu and pour. Everything else needs an admin: a signed,
  HttpOnly session cookie from the PIN pad (five wrong tries per five minutes), or an API key. Only
  a SHA-256 of each key is stored, and a key can't create more keys.

## API and MCP

Interactive docs live at **`/api/docs`** (Swagger UI), with ReDoc at `/api/redoc` and the schema at
`/api/openapi.json`. Create a key under **Maintenance → Apps and AI agents** and send it as
`Authorization: Bearer bk_…`.

```bash
# What can the bar make right now?
curl -s http://bar.local:8420/api/state | jq '[.drinks[] | select(.missing == []) | .name]'

# Pour a large margarita for Sam
curl -s -X POST http://bar.local:8420/api/pour/drink/margarita \
  -H 'content-type: application/json' -d '{"scale": 1.5, "who": "Sam"}'
```

The MCP server is at **`/mcp`** (streamable HTTP, stateless) and uses the same keys:

```bash
claude mcp add --transport http pour-decisions http://bar.local:8420/mcp \
  --header "Authorization: Bearer bk_…"
```

It offers 19 tools, from `get_bar_status` and `pour_drink` to `suggest_drinks_for` and `apply_theme`. An
agent can plan a whole party and then tell you which stations to refill.

## The Bluetooth protocol

The Barsys 360 speaks plain ASCII over the Nordic UART Service. This was worked out from the
official Android app and by watching what the machine sends back. It's documented here because it's
handy to have.

| | UUID |
|---|---|
| Service | `6e400001-b5a3-f393-e0a9-e50e24dcca9e` |
| Write (with response) | `6e400002-b5a3-f393-e0a9-e50e24dcca9e` |
| Notify | `6e400003-b5a3-f393-e0a9-e50e24dcca9e` |

Ask for a large MTU (the app asks for 517); a pour frame is over 30 bytes.

| Command | Meaning |
|---|---|
| `200,<st>,<ml>,…` padded with `,0` to 15 fields | Pour. Stations A–F are 1–6, amounts in ml. |
| `227,<st>,<ml>` | Run one station (prime, flush, drain). |
| `227,406` / `227,222` | Pause / stop dispensing. |
| `202` | Cancel and reset. |
| `208100` | Calibrate the tray. |

| Reply | Meaning |
|---|---|
| `217,402` | Waiting for a cup (repeats every ~2 s). |
| `217,401` | Cup detected, pouring. |
| `218,<st>,…` | Now pouring station `st`. |
| `<cmd>,<st>,401` | Station `st` finished. |
| `221,402` → `221,401` | Done, lift the cup → cup lifted. |
| `227,406` / `227,496` | Paused / cup lifted mid-pour. |
| `202,401` / `202,409` | Cancelled by the app / on the machine. |
| `222,224,…` | End-of-pour report (fields not fully decoded). |
| `200,401` | Idle. |

`barsys/protocol.py` has the full list, including the Barsys Shaker commands.

## Development

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
BARSYS_BLE=0 .venv/bin/uvicorn app:app --reload --port 8420   # no machine needed
BARSYS_BLE=mock .venv/bin/uvicorn app:app --reload --port 8420  # a pretend machine you can "pour" from
.venv/bin/ruff check .
.venv/bin/pytest
```

The tests cover the protocol encoder, the planner, the database (including the one-time import
from the older JSON files), PIN sessions and API keys, the REST API and the MCP server. CI runs them
on Python 3.12 and 3.13, checks the web app, and builds and boots the Docker image for amd64,
arm64 and 32-bit ARM.

```
app.py               FastAPI app: REST API, WebSocket, MCP server
barsys/client.py     BLE connection, discovery, reconnects
barsys/protocol.py   Command encoder and reply parser
barsys/db.py         SQLite schema, migrations and queries
barsys/library.py    Built-in recipes, themes and the station planner
barsys/auth.py       PIN, sessions and API keys
static/              The web app (plain HTML, CSS and JavaScript, no build step)
tests/               pytest suite
```

## License

MIT, see [LICENSE](LICENSE). The bundled Fredoka and Nunito fonts are under the SIL Open Font
License (`static/fonts/OFL-*.txt`).

Barsys is a trademark of its owner. This project is not affiliated with or endorsed by Barsys.
Drink responsibly, and pour decisions responsibly too.
