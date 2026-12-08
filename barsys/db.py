"""SQLite storage: stations, recipes, themes, settings and API keys.

One file (``data/pour-decisions.db``), WAL mode, foreign keys on. The schema is
versioned with ``PRAGMA user_version``; each entry in ``MIGRATIONS`` moves the
database up one version, inside a transaction.

Recipes are one table for both the library and the menu: ``in_library`` and
``on_menu`` are flags. A recipe that is only on the menu (not kept in the
library) is deleted when it comes off the menu. Built-in recipes and themes from
``barsys/library.py`` are copied in once (tracked in ``settings.seeded``) and are
then the user's to edit or delete; a deleted built-in comes back only when asked.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import library as lib
from .protocol import STATIONS

MIGRATIONS: list[str] = [
    # 1: initial schema
    """
    CREATE TABLE settings (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL                 -- JSON
    );
    CREATE TABLE stations (
        letter     TEXT PRIMARY KEY CHECK (letter IN ('A','B','C','D','E','F')),
        ingredient TEXT NOT NULL DEFAULT '',
        loaded_at  REAL
    );
    CREATE TABLE recipes (
        id          TEXT PRIMARY KEY,
        name        TEXT NOT NULL,
        color       TEXT NOT NULL DEFAULT '#ff4f8b',
        description TEXT NOT NULL DEFAULT '',
        notes       TEXT NOT NULL DEFAULT '',
        serve       TEXT NOT NULL DEFAULT 'none',
        zero_proof  INTEGER NOT NULL DEFAULT 0,
        builtin     INTEGER NOT NULL DEFAULT 0,
        in_library  INTEGER NOT NULL DEFAULT 1,
        on_menu     INTEGER NOT NULL DEFAULT 0,
        menu_pos    REAL,
        created_at  REAL NOT NULL,
        updated_at  REAL NOT NULL
    );
    CREATE INDEX recipes_menu ON recipes (on_menu, menu_pos);
    CREATE TABLE recipe_ingredients (
        recipe_id  TEXT NOT NULL REFERENCES recipes (id) ON DELETE CASCADE,
        pos        INTEGER NOT NULL,
        ingredient TEXT NOT NULL,
        ml         REAL NOT NULL CHECK (ml > 0),
        PRIMARY KEY (recipe_id, pos)
    );
    CREATE TABLE recipe_hand (
        recipe_id TEXT NOT NULL REFERENCES recipes (id) ON DELETE CASCADE,
        pos       INTEGER NOT NULL,
        item      TEXT NOT NULL,
        note      TEXT NOT NULL DEFAULT '',
        timing    TEXT NOT NULL CHECK (timing IN ('before','after')),
        PRIMARY KEY (recipe_id, pos)
    );
    CREATE TABLE themes (
        id         TEXT PRIMARY KEY,
        name       TEXT NOT NULL,
        color      TEXT NOT NULL DEFAULT '#ff4f8b',
        tagline    TEXT NOT NULL DEFAULT '',
        builtin    INTEGER NOT NULL DEFAULT 0,
        pos        REAL NOT NULL DEFAULT 0,
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE theme_recipes (
        theme_id  TEXT NOT NULL REFERENCES themes (id) ON DELETE CASCADE,
        recipe_id TEXT NOT NULL REFERENCES recipes (id) ON DELETE CASCADE,
        pos       INTEGER NOT NULL,
        PRIMARY KEY (theme_id, recipe_id)
    );
    CREATE TABLE api_keys (
        id        TEXT PRIMARY KEY,
        name      TEXT NOT NULL,
        hash      TEXT NOT NULL UNIQUE,
        hint      TEXT NOT NULL,
        created   REAL NOT NULL,
        last_used REAL
    );
    """,
]


def new_id() -> str:
    return uuid.uuid4().hex[:8]


def norm(s: str) -> str:
    return " ".join(s.lower().split())


class NotFound(LookupError):
    pass


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA busy_timeout = 5000")
        self._migrate()

    # ---- plumbing --------------------------------------------------------------
    @contextmanager
    def tx(self):
        """One write transaction. Nested calls join the outer one."""
        with self._lock:
            if self.conn.in_transaction:
                yield self.conn
                return
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            self.conn.execute("COMMIT")

    def q(self, sql: str, args: tuple | list = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self.conn.execute(sql, args).fetchall()

    def _migrate(self) -> None:
        with self._lock:
            have = self.conn.execute("PRAGMA user_version").fetchone()[0]
            for n, sql in enumerate(MIGRATIONS[have:], start=have + 1):
                self.conn.execute("BEGIN IMMEDIATE")
                try:
                    for stmt in _split(sql):
                        self.conn.execute(stmt)
                    self.conn.execute(f"PRAGMA user_version = {n}")
                    self.conn.execute("COMMIT")
                except BaseException:
                    self.conn.execute("ROLLBACK")
                    raise
            with self.tx() as c:
                for s in STATIONS:
                    c.execute("INSERT OR IGNORE INTO stations (letter) VALUES (?)", (s,))

    def backup_to(self, dest: Path) -> None:
        with self._lock:
            out = sqlite3.connect(dest)
            try:
                self.conn.backup(out)
            finally:
                out.close()

    # ---- settings -----------------------------------------------------------------
    def get(self, key: str, default=None):
        row = self.q("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(row[0]["value"]) if row else default

    def set(self, key: str, value) -> None:
        with self.tx() as c:
            if value is None:
                c.execute("DELETE FROM settings WHERE key = ?", (key,))
            else:
                c.execute("INSERT INTO settings (key, value) VALUES (?, ?) "
                          "ON CONFLICT (key) DO UPDATE SET value = excluded.value", (key, json.dumps(value)))

    # ---- stations -----------------------------------------------------------------
    def stations(self) -> dict[str, dict]:
        return {r["letter"]: {"ingredient": r["ingredient"], "loaded_at": r["loaded_at"]}
                for r in self.q("SELECT * FROM stations ORDER BY letter")}

    def set_station(self, letter: str, ingredient: str, loaded_at: float | None) -> None:
        with self.tx() as c:
            c.execute("UPDATE stations SET ingredient = ?, loaded_at = ? WHERE letter = ?",
                      (ingredient, loaded_at, letter))

    # ---- recipes --------------------------------------------------------------------
    def _load(self, rows: list[sqlite3.Row]) -> list[dict]:
        if not rows:
            return []
        ids = [r["id"] for r in rows]
        ph = ",".join("?" * len(ids))
        ings: dict[str, list] = {i: [] for i in ids}
        hand: dict[str, list] = {i: [] for i in ids}
        themes: dict[str, list] = {i: [] for i in ids}
        for r in self.q(f"SELECT * FROM recipe_ingredients WHERE recipe_id IN ({ph}) ORDER BY pos", ids):
            ings[r["recipe_id"]].append({"ingredient": r["ingredient"], "ml": r["ml"]})
        for r in self.q(f"SELECT * FROM recipe_hand WHERE recipe_id IN ({ph}) ORDER BY pos", ids):
            hand[r["recipe_id"]].append({"item": r["item"], "note": r["note"], "when": r["timing"]})
        for r in self.q(f"SELECT * FROM theme_recipes WHERE recipe_id IN ({ph})", ids):
            themes[r["recipe_id"]].append(r["theme_id"])
        out = []
        for r in rows:
            out.append({
                "id": r["id"], "name": r["name"], "color": r["color"], "description": r["description"],
                "extra": r["notes"], "serve": r["serve"], "zero_proof": bool(r["zero_proof"]),
                "builtin": bool(r["builtin"]), "in_library": bool(r["in_library"]), "on_menu": bool(r["on_menu"]),
                "ingredients": ings[r["id"]], "hand": hand[r["id"]], "themes": themes[r["id"]],
                "updated_at": r["updated_at"],
            })
        return out

    def recipe(self, rid: str) -> dict:
        got = self._load(self.q("SELECT * FROM recipes WHERE id = ?", (rid,)))
        if not got:
            raise NotFound(rid)
        return got[0]

    def menu(self) -> list[dict]:
        return self._load(self.q("SELECT * FROM recipes WHERE on_menu = 1 ORDER BY menu_pos, name"))

    def library(self) -> list[dict]:
        return self._load(self.q("SELECT * FROM recipes WHERE in_library = 1 ORDER BY name COLLATE NOCASE"))

    def find_by_name(self, name: str) -> dict | None:
        for r in self.q("SELECT id, name FROM recipes"):
            if norm(r["name"]) == norm(name):
                return self.recipe(r["id"])
        return None

    def _write_parts(self, c, rid: str, ingredients: list[dict], hand: list[dict]) -> None:
        c.execute("DELETE FROM recipe_ingredients WHERE recipe_id = ?", (rid,))
        c.execute("DELETE FROM recipe_hand WHERE recipe_id = ?", (rid,))
        c.executemany("INSERT INTO recipe_ingredients (recipe_id, pos, ingredient, ml) VALUES (?, ?, ?, ?)",
                      [(rid, i, x["ingredient"].strip(), float(x["ml"])) for i, x in enumerate(ingredients)])
        c.executemany("INSERT INTO recipe_hand (recipe_id, pos, item, note, timing) VALUES (?, ?, ?, ?, ?)",
                      [(rid, i, h["item"].strip(), h.get("note", "").strip(), h.get("when", "after"))
                       for i, h in enumerate(hand)])

    def _next_menu_pos(self, c) -> float:
        return (c.execute("SELECT MAX(menu_pos) FROM recipes WHERE on_menu = 1").fetchone()[0] or 0) + 1

    def create_recipe(self, data: dict, *, rid: str | None = None, builtin: bool = False,
                      on_menu: bool = False, in_library: bool = True) -> str:
        rid = rid or new_id()
        now = time.time()
        with self.tx() as c:
            c.execute("""INSERT INTO recipes (id, name, color, description, notes, serve, zero_proof, builtin,
                                              in_library, on_menu, menu_pos, created_at, updated_at)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                      (rid, data["name"].strip(), data.get("color", "#ff4f8b"), data.get("description", ""),
                       data.get("extra", ""), data.get("serve", "none"), int(bool(data.get("zero_proof"))),
                       int(builtin), int(in_library or builtin), int(on_menu),
                       self._next_menu_pos(c) if on_menu else None, now, now))
            self._write_parts(c, rid, data["ingredients"], data.get("hand", []))
        return rid

    def update_recipe(self, rid: str, data: dict, *, in_library: bool | None = None) -> None:
        with self.tx() as c:
            n = c.execute("""UPDATE recipes SET name = ?, color = ?, description = ?, notes = ?, serve = ?,
                                                zero_proof = ?, updated_at = ?,
                                                in_library = COALESCE(?, in_library)
                             WHERE id = ?""",
                          (data["name"].strip(), data.get("color", "#ff4f8b"), data.get("description", ""),
                           data.get("extra", ""), data.get("serve", "none"), int(bool(data.get("zero_proof"))),
                           time.time(), None if in_library is None else int(in_library), rid)).rowcount
            if not n:
                raise NotFound(rid)
            self._write_parts(c, rid, data["ingredients"], data.get("hand", []))

    def delete_recipe(self, rid: str) -> None:
        with self.tx() as c:
            if not c.execute("DELETE FROM recipes WHERE id = ?", (rid,)).rowcount:
                raise NotFound(rid)

    def add_to_menu(self, ids: list[str]) -> list[str]:
        added = []
        with self.tx() as c:
            for rid in ids:
                row = c.execute("SELECT name, on_menu FROM recipes WHERE id = ?", (rid,)).fetchone()
                if row and not row["on_menu"]:
                    c.execute("UPDATE recipes SET on_menu = 1, menu_pos = ? WHERE id = ?", (self._next_menu_pos(c), rid))
                    added.append(row["name"])
        return added

    def remove_from_menu(self, ids: list[str]) -> list[str]:
        """Take recipes off the menu. Menu-only recipes (not kept in the library) are deleted."""
        removed = []
        with self.tx() as c:
            for rid in ids:
                row = c.execute("SELECT name, in_library FROM recipes WHERE id = ? AND on_menu = 1", (rid,)).fetchone()
                if not row:
                    continue
                if row["in_library"]:
                    c.execute("UPDATE recipes SET on_menu = 0, menu_pos = NULL WHERE id = ?", (rid,))
                else:
                    c.execute("DELETE FROM recipes WHERE id = ?", (rid,))
                removed.append(row["name"])
        return removed

    def clear_menu(self) -> int:
        with self.tx():
            ids = [r["id"] for r in self.q("SELECT id FROM recipes WHERE on_menu = 1")]
            self.remove_from_menu(ids)
            self.set("theme", None)
        return len(ids)

    # ---- themes ---------------------------------------------------------------------
    def themes(self) -> list[dict]:
        rows = self.q("SELECT * FROM themes ORDER BY pos, name COLLATE NOCASE")
        members: dict[str, list] = {r["id"]: [] for r in rows}
        for r in self.q("SELECT theme_id, recipe_id FROM theme_recipes ORDER BY pos"):
            members.setdefault(r["theme_id"], []).append(r["recipe_id"])
        return [{"id": r["id"], "name": r["name"], "color": r["color"], "tagline": r["tagline"],
                 "builtin": bool(r["builtin"]), "drinks": members[r["id"]]} for r in rows]

    def theme(self, tid: str) -> dict:
        t = next((x for x in self.themes() if x["id"] == tid), None)
        if not t:
            raise NotFound(tid)
        return t

    def save_theme(self, data: dict, *, tid: str | None = None, builtin: bool = False, create: bool = False) -> str:
        now = time.time()
        with self.tx() as c:
            if create:
                tid = tid or new_id()
                pos = (c.execute("SELECT MAX(pos) FROM themes").fetchone()[0] or 0) + 1
                c.execute("INSERT INTO themes (id, name, color, tagline, builtin, pos, created_at, updated_at) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                          (tid, data["name"].strip(), data.get("color", "#ff4f8b"), data.get("tagline", ""),
                           int(builtin), pos, now, now))
            elif not c.execute("UPDATE themes SET name = ?, color = ?, tagline = ?, updated_at = ? WHERE id = ?",
                               (data["name"].strip(), data.get("color", "#ff4f8b"), data.get("tagline", ""),
                                now, tid)).rowcount:
                raise NotFound(tid)
            c.execute("DELETE FROM theme_recipes WHERE theme_id = ?", (tid,))
            known = {r["id"] for r in c.execute("SELECT id FROM recipes").fetchall()}
            seen: set[str] = set()
            ids = [i for i in data.get("drinks", []) if i in known and not (i in seen or seen.add(i))]
            c.executemany("INSERT INTO theme_recipes (theme_id, recipe_id, pos) VALUES (?, ?, ?)",
                          [(tid, rid, n) for n, rid in enumerate(ids)])
        return tid

    def delete_theme(self, tid: str) -> None:
        with self.tx() as c:
            if not c.execute("DELETE FROM themes WHERE id = ?", (tid,)).rowcount:
                raise NotFound(tid)
            if self.get("theme") == tid:
                self.set("theme", None)

    # ---- built-ins --------------------------------------------------------------------
    def seed_builtins(self, *, restore: bool = False) -> dict:
        """Copy in built-in recipes and themes that haven't been seeded before.
        With restore, also bring back built-ins the user deleted. Never overwrites edits."""
        seeded = set(self.get("seeded_recipes", []))
        seeded_t = set(self.get("seeded_themes", []))
        have = {r["id"] for r in self.q("SELECT id FROM recipes")}
        have_t = {r["id"] for r in self.q("SELECT id FROM themes")}
        added, added_t = [], []
        with self.tx():
            for x in lib.DRINKS:
                if x["id"] in have or (x["id"] in seeded and not restore):
                    continue
                self.create_recipe(x, rid=x["id"], builtin=True)
                added.append(x["name"])
            for t in lib.THEMES:
                if t["id"] in have_t or (t["id"] in seeded_t and not restore):
                    continue
                self.save_theme(t, tid=t["id"], builtin=True, create=True)
                added_t.append(t["name"])
            self.set("seeded_recipes", sorted(seeded | set(lib.BY_ID)))
            self.set("seeded_themes", sorted(seeded_t | set(lib.THEME_BY_ID)))
        return {"recipes": added, "themes": added_t}

    def reset_recipe(self, rid: str) -> None:
        src = lib.BY_ID.get(rid)
        if not src:
            raise NotFound(rid)
        self.update_recipe(rid, src)

    def recipe_edited(self, r: dict) -> bool:
        src = lib.BY_ID.get(r["id"])
        if not (r["builtin"] and src):
            return False
        strip = lambda x: ([(norm(i["ingredient"]), float(i["ml"])) for i in x["ingredients"]],
                           [(h["item"], h["note"], h["when"]) for h in x["hand"]], x["name"], x["description"])
        return strip(r) != strip(src)

    # ---- API keys ---------------------------------------------------------------------
    def api_keys(self) -> list[dict]:
        return [dict(r) for r in self.q("SELECT * FROM api_keys ORDER BY created")]

    def add_api_key(self, rec: dict) -> None:
        with self.tx() as c:
            c.execute("INSERT INTO api_keys (id, name, hash, hint, created, last_used) VALUES (?, ?, ?, ?, ?, ?)",
                      (rec["id"], rec["name"], rec["hash"], rec["hint"], rec["created"], rec.get("last_used")))

    def delete_api_key(self, kid: str) -> bool:
        with self.tx() as c:
            return bool(c.execute("DELETE FROM api_keys WHERE id = ?", (kid,)).rowcount)

    def touch_api_key(self, kid: str, when: float) -> None:
        with self.tx() as c:
            c.execute("UPDATE api_keys SET last_used = ? WHERE id = ?", (when, kid))

    # ---- one-time import of the old JSON files ---------------------------------------
    def import_json(self, data_dir: Path) -> bool:
        """Move barsys.json / admin.json (versions before the database) into SQLite.
        The files are kept, renamed to *.json.imported, as a backup."""
        bar, adm = data_dir / "barsys.json", data_dir / "admin.json"
        if not bar.exists() and not adm.exists():
            return False
        with self.tx():
            if adm.exists():
                a = json.loads(adm.read_text())
                for k in ("secret", "gen", "pin_hash"):
                    if k in a:
                        self.set("auth." + k, a[k])
                for k in a.get("api_keys", []):
                    self.add_api_key(k)
            if bar.exists():
                d = json.loads(bar.read_text())
                for s, st in d.get("stations", {}).items():
                    if s in STATIONS:
                        self.set_station(s, st.get("ingredient", ""), st.get("loaded_at"))
                self._import_drinks(d.get("drinks", []), on_menu=True)
                self._import_drinks(d.get("saved", []), on_menu=False)
                self.set("theme", d.get("theme") if d.get("theme") in lib.THEME_BY_ID else None)
                if d.get("machine"):
                    self.set("machine", d["machine"])
        for f in (bar, adm):
            if f.exists():
                f.rename(f.with_name(f.name + ".imported"))
        return True

    def _import_drinks(self, drinks: list[dict], *, on_menu: bool) -> None:
        for x in drinks:
            x = {**x, "hand": x.get("hand", []), "extra": x.get("extra", "")}
            src = lib.BY_ID.get(x.get("source", "")) or next(
                (b for b in lib.DRINKS if norm(b["name"]) == norm(x["name"])), None)
            if src and self.q("SELECT 1 FROM recipes WHERE id = ?", (src["id"],)):
                same = [(norm(i["ingredient"]), float(i["ml"])) for i in x["ingredients"]] == \
                    [(norm(i["ingredient"]), float(i["ml"])) for i in src["ingredients"]]
                if not same:   # their own take on a built-in: keep their version
                    mine = {k: x[k] for k in ("name", "color", "description", "ingredients", "hand", "extra") if k in x}
                    self.update_recipe(src["id"], {**src, **mine})
                if on_menu:
                    self.add_to_menu([src["id"]])
                continue
            existing = self.find_by_name(x["name"])
            if existing:
                if on_menu:
                    self.add_to_menu([existing["id"]])
                continue
            self.create_recipe(x, on_menu=on_menu, in_library=True)

def _split(sql: str) -> list[str]:
    return [s.strip() for s in sql.split(";") if s.strip()]
