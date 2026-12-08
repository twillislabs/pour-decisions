from barsys import library as lib
from barsys.protocol import STATIONS


def test_recipes_fit_the_machine():
    ids = set()
    for d in lib.DRINKS:
        assert d["id"] not in ids, f"duplicate id {d['id']}"
        ids.add(d["id"])
        assert 1 <= len(d["ingredients"]) <= 6, d["id"]
        assert all(i["ml"] > 0 for i in d["ingredients"]), d["id"]
        assert d["serve"] in ("rocks", "tall", "shaken", "stirred", "none"), d["id"]


def test_ice_never_goes_in_the_mixer_cup():
    """Everything is mixed in the stirrer cup, so ice is only ever a 'before' step for the glass."""
    for d in lib.DRINKS:
        for h in d["hand"]:
            assert h["when"] in ("before", "after")
            if h["item"] == "Ice":
                assert h["when"] == "before", d["id"]


def test_themes_reference_real_recipes():
    for t in lib.THEMES:
        assert t["drinks"], t["id"]
        missing = [i for i in t["drinks"] if i not in lib.BY_ID]
        assert not missing, (t["id"], missing)


def _plan(theme_id, current=None):
    t = lib.THEME_BY_ID[theme_id]
    drinks = [lib.BY_ID[i] for i in t["drinks"]]
    current = current or {s: "" for s in STATIONS}
    return lib.plan(drinks, lib.theme_weights(len(drinks)), current, list(STATIONS))


def test_plan_covers_most_of_every_theme():
    for t in lib.THEMES:
        r = _plan(t["id"])
        assert r["covered"] >= 0.7 * r["total"], (t["id"], r["covered"], r["total"])


def test_plan_uses_at_most_six_stations():
    r = _plan("party")
    used = [s for s, x in r["stations"].items() if x["ingredient"]]
    assert len(used) <= 6


def test_plan_keeps_what_is_already_loaded():
    first = _plan("margarita")
    current = {s: x["ingredient"] for s, x in first["stations"].items()}
    again = _plan("margarita", current)
    assert all(x["status"] != "new" for x in again["stations"].values())
