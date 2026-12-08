# Pour Decisions

A party-friendly home bar app for the Barsys 360 cocktail machine.

A FastAPI server and touch-friendly web app so anyone on the home network can order drinks from
a phone, tablet or a kiosk screen by the bar. The server holds the one Bluetooth (BLE)
connection to the machine and pushes live status to every open browser. It also offers a
documented REST API and an MCP server, so scripts and AI agents can run the bar too.

Not affiliated with or endorsed by Barsys.

## Run

```bash
cp .env.example .env              # optional settings
docker compose up -d --build      # http://<host>:8420
```

The host must have a Bluetooth adapter within about 10 m of the machine. The container uses
the host's BlueZ through `/run/dbus`. Docker's default AppArmor profile blocks those D-Bus
calls, so `compose.yaml` sets `security_opt: [apparmor=unconfined]` for this container.

Without Docker:

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
BARSYS_ADDRESS=AA:BB:CC:DD:EE:FF .venv/bin/uvicorn app:app --host 0.0.0.0 --port 8420
```

Only one thing can be connected to the machine at a time. While the server is connected, the
phone app can't connect, and the other way round.

| env | default | |
|---|---|---|
| `BARSYS_ADDRESS` | auto | BLE MAC; blank = first device named `BARSYS*`. Once found, the machine is remembered; admins can search for and pick another under **Maintenance → Machine connection** (a machine picked there overrides this) |
| `BARSYS_MAX_DRINK_ML` | 350 | refuse pours larger than this |
| `BARSYS_MAX_STATION_ML` | 200 | per-station cap |
| `BARSYS_ADMIN_PIN` | blank | admin PIN; blank = choose it from the web page on first use (stored hashed in `data/admin.json`) |
| `BARSYS_SECURE_COOKIE` | 0 | `1` when served over https, so the admin cookie is https-only |
| `BARSYS_STATION_CAPACITY_ML` | 750 | largest single maintenance pump run (a full station) |
| `BARSYS_PORT` | 8420 | host port in `compose.yaml` |

Guests see **Drinks** and **Mix your own**. Tapping **Admin** asks for a PIN. On first use it
asks you to choose one. Admin unlocks **Stations** (what's loaded where), recipe editing,
**Maintenance** and the **Log**. The server enforces this: admin calls need a signed HttpOnly
cookie (30 days), wrong PINs are limited to 5 per 5 minutes per client, and changing the PIN
signs every other session out.

Everything the page needs is served locally, including the Fredoka and Nunito fonts in
`static/fonts/` (SIL Open Font License, licences included), so it works with no internet.

Tablets and touchscreens: open `http://<host>:8420/?kiosk=1` once. That turns on kiosk mode
for that device: screen stays on, no long-press menus, and it goes back to the drink menu after
90 s idle (`?kiosk=0` turns it off). "Add to Home Screen" installs it as an app. For a Pi-style
SBC, run Chromium with `--kiosk --noerrdialogs http://localhost:8420/?kiosk=1`.

The Maintenance tab runs any pump by hand, runs several at once, and sends pause / stop /
reset / calibrate, or any raw command. It skips the busy check so it works when things are
stuck. The Shaker-only controls (blades, spin, scale tools) only show up for a Shaker.

Stations and drinks are stored in `data/barsys.json`. Drinks match station ingredients by name
(case-insensitive).

## Protocol (worked out from the official app and the machine's replies)

BLE Nordic UART Service. The machine name starts with `BARSYS_`, and a name containing `360B`/`360W` means a Barsys 360.

- service `6e400001-b5a3-f393-e0a9-e50e24dcca9e`
- write `6e400002-…` (write with response): ASCII command, no terminator
- notify `6e400003-…`: ASCII replies
- Request a large MTU (the app asks for 517). Pour frames are ~31+ bytes.

### Commands

| command | meaning |
|---|---|
| `200,<st>,<ml>,<st>,<ml>,…` padded with `,0` to 15 fields | pour; station A=1 … F=6, quantity in ml |
| `202` | cancel and reset |
| `227,<st>,<ml>` | run one station (clean / flush / prime) |
| `227,406` | pause |
| `227,222` | stop dispensing |
| `208100` | calibrate machine (ready-to-pour screen) |
| `241,<name>` | rename device (model-specific final names; not exposed) |
| `204/205/200/206,100,0…` | Shaker blade speed slow/med/fast/off (Shaker only) |

### Replies

| reply | meaning |
|---|---|
| `217,402` | waiting for an empty glass (repeats every ~2 s) |
| `217,405`, `210,401` | no glass, or glass lifted |
| `217,401` | glass detected, pouring |
| `219,401` / `219,402` / `219,405` | resumed / glass placed again / glass lifted |
| `221,402` / `221,405` | drink done, remove glass |
| `221,401` | glass removed |
| `227,406` / `227,496` | paused / glass removed while dispensing |
| `202,401` / `202,409` | cancelled by app / cancelled on the machine |
| `218,<st>,<status>` | now dispensing station st |
| `<cmd>,<st>,401` | station st finished (`227,<st>,401` ends a single-pump run) |
| `231,…` | station amount report (app updates station levels from it) |
| `222,224,<12 values>,0,0,d` | end-of-pour report (values unconfirmed, maybe ml dispensed per slot) |
| `DATA Flushed` | pour data cleared |
| `200,401` | back to idle |

Observed after a `202` cancel: `202,401`, `221,405`, `221,401`, `222,224,…`, `DATA Flushed`, `200,401`.

Still to confirm with a real pour (liquid and a glass): the sequence during dispensing and the
meaning of the `222` report. Capture with Android's Bluetooth HCI snoop log while using the
official app.

## Party themes and the drink library

`barsys/library.py` holds ~70 recipes and 10 themes. Fizzy toppers, bitters and garnishes are
in each recipe's `extra` (done by hand), so the six stations go to things the machine pours well.
The planner (`library.plan`) tries every 6-ingredient set (top 18 candidates) and picks the one
that makes the most drinks in the theme; ties keep what's already loaded, so fewer stations need
swapping. Admin UI: **Stations → Plan a party**, and **Drinks → Browse the drink library**.

## API, Swagger and MCP

* Swagger UI: `/api/docs` (ReDoc: `/api/redoc`, schema: `/api/openapi.json`).
* API keys: **Maintenance → Apps and AI agents**. Send `Authorization: Bearer bk_…`.
  Keys act as admin but can't create keys or change the PIN (PIN session only).
  Only a SHA-256 of each key is stored, in `data/admin.json`.
* MCP server (streamable HTTP, stateless JSON): `POST /mcp`, same Bearer key.
  `claude mcp add --transport http pour-decisions http://<host>:8420/mcp --header "Authorization: Bearer bk_…"`
  Tools: get_bar_status, list_menu, pour_drink, pour_custom, cancel_pour, set_station,
  search_drink_library, add_drinks_to_menu, create_recipe, delete_recipe, list_themes,
  plan_theme, apply_theme, run_pump.
* Settings: `BARSYS_STATION_CAPACITY_ML` (default 750) caps single maintenance pump runs.

## License

MIT, see [LICENSE](LICENSE). The bundled Fredoka and Nunito fonts are under the SIL Open Font
License (`static/fonts/OFL-*.txt`). Barsys is a trademark of its owner; this project is not
affiliated with or endorsed by Barsys.
