NEW = {"name": "House Sour", "ingredients": [{"ingredient": "Gin", "ml": 50}, {"ingredient": "Lemon Juice", "ml": 25}],
       "hand": [{"item": "Ice", "note": "Fill the glass", "when": "before"}]}


def test_guest_can_read_state(client):
    s = client.get("/api/state").json()
    assert s["admin"] is False and s["drinks"] == [] and s["settings"]["unit"] == "oz"
    assert "log" not in s and set(s["stations"]) == set("ABCDEF")
    assert client.get("/healthz").json() == {"ok": True, "connected": False}


def test_changes_need_admin(client):
    assert client.post("/api/recipes", json=NEW).status_code == 401
    assert client.put("/api/stations/A", json={"ingredient": "Gin"}).status_code == 401
    assert client.post("/api/menu/clear").status_code == 401
    assert client.get("/api/keys").status_code == 401


def test_wrong_pin_is_refused_and_throttled(client):
    for _ in range(5):
        assert client.post("/api/admin/login", json={"pin": "0000"}).status_code == 401
    assert client.post("/api/admin/login", json={"pin": "2468"}).status_code == 429


def test_api_key_acts_as_admin_but_cannot_mint_keys(client, api_key):
    client.cookies.clear()
    h = {"authorization": f"Bearer {api_key}"}
    assert client.get("/api/state", headers=h).json()["admin"] is True
    assert client.put("/api/stations/A", json={"ingredient": "Gin"}, headers=h).status_code == 200
    assert client.post("/api/keys", json={"name": "x"}, headers=h).status_code == 401
    assert client.get("/api/backup", headers=h).status_code == 401


def test_recipe_lifecycle(admin):
    r = admin.post("/api/recipes", json=NEW)
    assert r.status_code == 201
    rid = r.json()["id"]
    assert [d["name"] for d in admin.get("/api/state").json()["drinks"]] == ["House Sour"]
    assert admin.post("/api/recipes", json={**NEW, "name": "house sour"}).status_code == 409

    upd = admin.put(f"/api/recipes/{rid}", json={**NEW, "description": "Tart"}).json()
    assert upd["description"] == "Tart"

    assert admin.delete(f"/api/menu/{rid}").json() == {"removed": "House Sour"}
    assert admin.get(f"/api/recipes/{rid}").json()["on_menu"] is False       # still in the library
    assert admin.delete(f"/api/recipes/{rid}").status_code == 200
    assert admin.get(f"/api/recipes/{rid}").status_code == 404


def test_menu_only_recipe(admin):
    rid = admin.post("/api/recipes", json={**NEW, "in_library": False}).json()["id"]
    assert rid not in [r["id"] for r in admin.get("/api/recipes").json()]
    admin.delete(f"/api/menu/{rid}")
    assert admin.get(f"/api/recipes/{rid}").status_code == 404
    assert admin.post("/api/recipes", json={**NEW, "on_menu": False, "in_library": False}).status_code == 400


def test_recipe_validation(admin):
    too_many = {**NEW, "ingredients": [{"ingredient": f"X{i}", "ml": 10} for i in range(7)]}
    assert admin.post("/api/recipes", json=too_many).status_code == 422
    assert admin.post("/api/recipes", json={**NEW, "color": "red"}).status_code == 422
    assert admin.post("/api/recipes", json={**NEW, "hand": [{"item": "Ice", "when": "during"}]}).status_code == 422


def test_builtin_edit_and_reset(admin):
    m = admin.get("/api/recipes/margarita").json()
    admin.put("/api/recipes/margarita", json={**{k: m[k] for k in ("name", "color", "ingredients", "hand")},
                                              "ingredients": [{"ingredient": "Tequila", "ml": 90}]})
    assert admin.get("/api/recipes/margarita").json()["edited"] is True
    assert admin.post("/api/recipes/margarita/reset").json()["ingredients"][0]["ml"] == 50
    assert admin.delete("/api/recipes/margarita").status_code == 200
    assert admin.post("/api/recipes/restore").json()["recipes"] == ["Margarita"]


def test_missing_ingredients_follow_the_stations(admin):
    admin.post("/api/menu", json={"ids": ["screwdriver"]})
    d = admin.get("/api/state").json()["drinks"][0]
    assert d["missing"] == ["Vodka", "Orange Juice"]
    admin.put("/api/stations/A", json={"ingredient": "vodka"})
    admin.put("/api/stations/B", json={"ingredient": "Orange Juice"})
    st = admin.get("/api/state").json()
    assert st["drinks"][0]["missing"] == []
    assert st["stations"]["B"]["perishable"] is True and st["stations"]["A"]["perishable"] is False


def test_pouring_needs_the_machine(admin):
    admin.post("/api/menu", json={"ids": ["screwdriver"]})
    admin.put("/api/stations/A", json={"ingredient": "Vodka"})
    admin.put("/api/stations/B", json={"ingredient": "Orange Juice"})
    assert admin.post("/api/pour/drink/screwdriver", json={}).status_code == 503
    assert admin.post("/api/pour/drink/nope", json={}).status_code == 404


def test_themes_crud(admin):
    t = admin.post("/api/themes", json={"name": "Test night", "drinks": ["margarita", "paloma", "nope"]})
    assert t.status_code == 201 and t.json()["drinks"] == ["margarita", "paloma"]
    tid = t.json()["id"]
    assert admin.put(f"/api/themes/{tid}", json={"name": "Renamed", "drinks": ["paloma"]}).json()["name"] == "Renamed"
    names = [x["name"] for x in admin.get("/api/themes").json()]
    assert "Renamed" in names
    assert admin.delete(f"/api/themes/{tid}").status_code == 200
    assert admin.delete(f"/api/themes/{tid}").status_code == 404


def test_plan_and_apply_theme(admin):
    preview = admin.post("/api/plan", json={"theme": "margarita"}).json()
    assert preview["covered"] == preview["total"] == 7
    assert admin.get("/api/state").json()["drinks"] == []          # preview changes nothing

    admin.post("/api/menu", json={"ids": ["cuba-libre"]})
    r = admin.post("/api/plan/apply", json={"theme": "margarita", "replace_menu": True}).json()
    assert len(r["added"]) == 7 and r["removed"] == ["(whole menu)"]
    s = admin.get("/api/state").json()
    assert s["theme"]["id"] == "margarita"
    assert all(not d["missing"] for d in s["drinks"])
    assert "Cuba Libre" not in [d["name"] for d in s["drinks"]]


def test_end_the_party(admin):
    admin.post("/api/plan/apply", json={"theme": "margarita", "replace_menu": True})
    admin.put("/api/settings", json={"ask_who": True})
    admin.post("/api/guests", json={"name": "Sam"})
    r = admin.post("/api/unload", json={}).json()
    assert len(r["was"]) >= 5 and r["menu_cleared"] and r["guests_cleared"] == 1
    s = admin.get("/api/state").json()
    assert s["drinks"] == [] and s["theme"] is None and s["settings"]["guests"] == []
    assert all(not x["ingredient"] for x in s["stations"].values())


def test_unload_can_keep_menu_and_names(admin):
    admin.post("/api/plan/apply", json={"theme": "margarita", "replace_menu": True})
    admin.put("/api/settings", json={"ask_who": True})
    admin.post("/api/guests", json={"name": "Sam"})
    r = admin.post("/api/unload", json={"clear_menu": False, "clear_guests": False}).json()
    assert not r["menu_cleared"] and r["guests_cleared"] == 0
    s = admin.get("/api/state").json()
    assert s["drinks"] and s["settings"]["guests"] == ["Sam"]


def test_bar_settings(admin):
    assert admin.put("/api/settings", json={"unit": "ml"}).status_code == 200
    assert admin.get("/api/state").json()["settings"]["unit"] == "ml"
    assert admin.put("/api/settings", json={"unit": "cups"}).status_code == 422


def test_backup_download(admin):
    r = admin.get("/api/backup")
    assert r.status_code == 200 and r.content[:16] == b"SQLite format 3\x00"


def test_openapi_documents_the_api(client):
    paths = client.get("/api/openapi.json").json()["paths"]
    for p in ("/api/recipes", "/api/themes", "/api/menu", "/api/plan/apply", "/api/backup"):
        assert p in paths


def _mcp(client, key, method, params=None):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
                       headers={"authorization": f"Bearer {key}", "accept": "application/json, text/event-stream"})


def test_mcp_needs_a_key(client):
    assert client.post("/mcp", json={}).status_code == 401


def test_mcp_tools(client, api_key):
    tools = [t["name"] for t in _mcp(client, api_key, "tools/list").json()["result"]["tools"]]
    for name in ("get_bar_status", "pour_drink", "create_recipe", "save_theme", "apply_theme"):
        assert name in tools
    r = _mcp(client, api_key, "tools/call", {"name": "search_drink_library", "arguments": {"query": "paloma"}}).json()
    assert "Paloma" in r["result"]["content"][0]["text"]


def test_suggest_from_ingredients(client):
    r = client.get("/api/suggest", params={"have": ["Tequila", "Triple Sec", "Lime Juice"]}).json()
    assert "Margarita" in [x["name"] for x in r["ready"]]
    assert all(not x["missing"] for x in r["ready"])
    assert all(len(x["missing"]) == 1 for x in r["almost"])
    assert r["best_additions"] and r["best_additions"][0]["unlocks"] >= 1


def test_suggest_matches_whole_words(app_module):
    covers = app_module._covers
    assert covers(["rum"], "White Rum") == "rum"
    assert covers(["lime"], "Lime Juice") == "lime"
    assert covers(["gin"], "Ginger Beer") is None           # not a word match
    assert covers(["Vodka"], "vodka") == "Vodka"


def test_suggest_defaults_to_the_stations(admin):
    admin.put("/api/stations/A", json={"ingredient": "Vodka"})
    admin.put("/api/stations/B", json={"ingredient": "Orange Juice"})
    r = admin.get("/api/suggest").json()
    assert r["have"] == ["Vodka", "Orange Juice"]
    assert "Screwdriver" in [x["name"] for x in r["ready"]]


def test_suggest_strict(client):
    r = client.get("/api/suggest", params={"have": ["Vodka"], "allow_missing": 0}).json()
    assert r["almost"] == []
    assert client.get("/api/suggest", params={"have": ["Vodka"], "allow_missing": 5}).status_code == 422


def test_names_are_off_by_default(client):
    assert client.get("/api/state").json()["settings"]["ask_who"] is False
    assert client.post("/api/guests", json={"name": "Sam"}).status_code == 409


def test_guest_names_are_shared_and_reset_by_admin(admin):
    assert admin.put("/api/settings", json={"ask_who": True}).json()["ask_who"] is True
    admin.cookies.clear()                                         # guests can add names
    admin.post("/api/guests", json={"name": "Sam"})
    admin.post("/api/guests", json={"name": "  Alex  "})
    assert admin.post("/api/guests", json={"name": "sam"}).json()["guests"] == ["sam", "Alex"]
    assert admin.delete("/api/guests").status_code == 401        # only an admin starts a new party
    admin.post("/api/admin/login", json={"pin": "2468"})
    assert admin.delete("/api/guests/alex").json()["guests"] == ["sam"]
    assert admin.delete("/api/guests").json() == {"cleared": 1}
    assert admin.get("/api/state").json()["settings"]["guests"] == []


def test_settings_change_only_what_is_sent(admin):
    admin.put("/api/settings", json={"unit": "ml"})
    admin.put("/api/settings", json={"ask_who": True})
    assert admin.get("/api/state").json()["settings"]["unit"] == "ml"


def test_fresh_install_needs_setup(client):
    assert client.get("/api/state").json()["settings"]["setup_done"] is False


def test_setup_can_be_finished_and_reopened(admin):
    assert admin.put("/api/settings", json={"setup_done": True}).json()["setup_done"] is True
    assert admin.get("/api/state").json()["settings"]["setup_done"] is True
    admin.put("/api/settings", json={"setup_done": False})
    assert admin.get("/api/state").json()["settings"]["setup_done"] is False


def test_qr_code_for_a_link(client):
    r = client.get("/api/qr.svg", params={"url": "http://192.168.1.20:8420/"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("image/svg+xml")
    assert b"<svg" in r.content


def test_qr_code_only_makes_links(client):
    assert client.get("/api/qr.svg", params={"url": "WIFI:S:home;P:secret;;"}).status_code == 422


def test_guest_link_settings(admin):
    r = admin.put("/api/settings", json={"guest_url": "http://bar.local:8420", "wifi_name": "Home"}).json()
    assert r["guest_url"] == "http://bar.local:8420" and r["wifi_name"] == "Home"
    assert admin.put("/api/settings", json={"guest_url": "javascript:alert(1)"}).status_code == 422
