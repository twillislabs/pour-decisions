import json
import sqlite3

import pytest

from barsys import library as lib
from barsys.db import MIGRATIONS, Database, NotFound

RECIPE = {"name": "House Sour", "ingredients": [{"ingredient": "Gin", "ml": 50}, {"ingredient": "Lemon Juice", "ml": 25}],
          "hand": [{"item": "Ice", "note": "", "when": "before"}]}


def test_schema_version_and_seed(db, tmp_path):
    assert db.q("PRAGMA user_version")[0][0] == len(MIGRATIONS)
    assert len(db.library()) == len(lib.DRINKS)
    assert len(db.themes()) == len(lib.THEMES)
    assert set(db.stations()) == set("ABCDEF")
    # opening again changes nothing
    again = Database(db.path)
    again.seed_builtins()
    assert len(again.library()) == len(lib.DRINKS)


def test_seeding_does_not_resurrect_deleted_builtins(db):
    db.delete_recipe("margarita")
    assert db.seed_builtins() == {"recipes": [], "themes": []}
    assert db.seed_builtins(restore=True)["recipes"] == ["Margarita"]


def test_recipe_round_trip(db):
    rid = db.create_recipe(RECIPE, on_menu=True)
    r = db.recipe(rid)
    assert r["name"] == "House Sour" and r["on_menu"] and r["in_library"] and not r["builtin"]
    assert [i["ingredient"] for i in r["ingredients"]] == ["Gin", "Lemon Juice"]
    assert r["hand"] == [{"item": "Ice", "note": "", "when": "before"}]
    db.update_recipe(rid, {**RECIPE, "name": "House Sour 2", "ingredients": [{"ingredient": "Gin", "ml": 60}]})
    assert db.recipe(rid)["ingredients"] == [{"ingredient": "Gin", "ml": 60.0}]


def test_menu_only_recipe_is_deleted_when_it_leaves_the_menu(db):
    rid = db.create_recipe(RECIPE, on_menu=True, in_library=False)
    assert rid not in [r["id"] for r in db.library()]
    db.remove_from_menu([rid])
    with pytest.raises(NotFound):
        db.recipe(rid)


def test_library_recipe_survives_clearing_the_menu(db):
    db.add_to_menu(["margarita", "paloma"])
    db.set("theme", "margarita")
    assert db.clear_menu() == 2
    assert db.menu() == [] and db.get("theme") is None
    assert db.recipe("margarita")["in_library"]


def test_menu_keeps_insertion_order(db):
    db.add_to_menu(["paloma", "margarita", "cuba-libre"])
    assert [r["id"] for r in db.menu()] == ["paloma", "margarita", "cuba-libre"]


def test_themes_drop_unknown_and_duplicate_ids(db):
    tid = db.save_theme({"name": "Test", "drinks": ["margarita", "nope", "margarita", "paloma"]}, create=True)
    assert db.theme(tid)["drinks"] == ["margarita", "paloma"]


def test_deleting_a_recipe_removes_it_from_themes(db):
    tid = db.save_theme({"name": "Test", "drinks": ["margarita", "paloma"]}, create=True)
    db.delete_recipe("paloma")
    assert db.theme(tid)["drinks"] == ["margarita"]


def test_deleting_the_loaded_theme_clears_it(db):
    db.set("theme", "tiki")
    db.delete_theme("tiki")
    assert db.get("theme") is None


def test_reset_undoes_edits_to_a_builtin(db):
    r = db.recipe("margarita")
    db.update_recipe("margarita", {**r, "ingredients": [{"ingredient": "Tequila", "ml": 90}]})
    assert db.recipe_edited(db.recipe("margarita"))
    db.reset_recipe("margarita")
    assert not db.recipe_edited(db.recipe("margarita"))


def test_foreign_keys_cascade(db):
    db.delete_recipe("margarita")
    left = db.q("SELECT COUNT(*) FROM recipe_ingredients WHERE recipe_id = 'margarita'")[0][0]
    assert left == 0


def test_settings_round_trip(db):
    db.set("unit", "ml")
    assert db.get("unit") == "ml"
    db.set("unit", None)
    assert db.get("unit", "oz") == "oz"


def test_failed_transaction_rolls_back(db):
    with pytest.raises(RuntimeError):
        with db.tx():
            db.set("unit", "ml")
            raise RuntimeError
    assert db.get("unit") is None


def test_import_from_json_files(tmp_path):
    (tmp_path / "barsys.json").write_text(json.dumps({
        "stations": {"A": {"ingredient": "Vodka", "loaded_at": 5}},
        "drinks": [
            {"name": "Cosmopolitan", "source": "cosmopolitan", "color": "#f06292",
             "ingredients": lib.BY_ID["cosmopolitan"]["ingredients"]},
            {"name": "Kamikaze", "color": "#fff", "ingredients": [{"ingredient": "Vodka", "ml": 60}]},
            {"name": "Grandma's Punch", "color": "#fff", "ingredients": [{"ingredient": "Vodka", "ml": 30}], "extra": "Secret"},
        ],
        "saved": [{"name": "Shelf Drink", "color": "#fff", "ingredients": [{"ingredient": "Gin", "ml": 40}]}],
        "theme": "vodka", "machine": {"address": "AA:BB:CC:DD:EE:FF", "name": "BARSYS_360"},
    }))
    (tmp_path / "admin.json").write_text(json.dumps({
        "secret": "ab" * 32, "gen": 3, "pin_hash": "x:y",
        "api_keys": [{"id": "k1", "name": "old", "hash": "h", "hint": "bk_…", "created": 1.0, "last_used": None}],
    }))
    d = Database(tmp_path / "pour-decisions.db")
    d.seed_builtins()
    assert d.import_json(tmp_path)

    menu = {r["name"]: r for r in d.menu()}
    assert set(menu) == {"Cosmopolitan", "Kamikaze", "Grandma's Punch"}
    assert menu["Cosmopolitan"]["id"] == "cosmopolitan" and not d.recipe_edited(menu["Cosmopolitan"])
    assert d.recipe_edited(menu["Kamikaze"])                 # their own take on a built-in is kept
    assert menu["Grandma's Punch"]["extra"] == "Secret"
    shelf = d.find_by_name("Shelf Drink")
    assert shelf and shelf["in_library"] and not shelf["on_menu"]
    assert d.stations()["A"] == {"ingredient": "Vodka", "loaded_at": 5}
    assert d.get("theme") == "vodka" and d.get("machine")["name"] == "BARSYS_360"
    assert d.get("auth.gen") == 3 and [k["id"] for k in d.api_keys()] == ["k1"]
    # files are kept as a backup, and importing twice does nothing
    assert (tmp_path / "barsys.json.imported").exists() and not (tmp_path / "barsys.json").exists()
    assert not d.import_json(tmp_path)


def test_database_file_is_valid_sqlite(db, tmp_path):
    out = tmp_path / "backup.db"
    db.backup_to(out)
    with sqlite3.connect(out) as c:
        assert c.execute("SELECT COUNT(*) FROM recipes").fetchone()[0] == len(lib.DRINKS)
