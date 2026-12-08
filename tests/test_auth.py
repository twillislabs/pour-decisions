from barsys.auth import Auth


def test_pin_set_and_check(db):
    a = Auth(db)
    assert not a.configured
    a.set_pin("1357")
    assert a.configured and a.check_pin("1357") and not a.check_pin("0000")
    assert ":" in db.get("auth.pin_hash") and "1357" not in db.get("auth.pin_hash")


def test_env_pin_wins(db):
    a = Auth(db, env_pin="2468")
    assert a.pin_from_env and a.check_pin("2468") and not a.check_pin("1357")


def test_sessions_survive_restart_but_not_a_pin_change(db):
    a = Auth(db)
    a.set_pin("1357")
    tok = a.make_token()
    assert a.valid(tok)
    assert Auth(db).valid(tok)            # same secret after a restart
    a.set_pin("2468")
    assert not a.valid(tok)
    assert not a.valid("garbage") and not a.valid(None)


def test_tampered_session_is_rejected(db):
    a = Auth(db)
    exp, gen, sig = a.make_token().split(".")
    assert not a.valid(f"{int(exp) + 999}.{gen}.{sig}")


def test_api_keys(db):
    a = Auth(db)
    rec, token = a.create_key("Home Assistant")
    assert token.startswith("bk_") and "hash" not in rec
    assert a.check_key(token)["name"] == "Home Assistant"
    assert a.list_keys()[0]["last_used"] is not None
    assert a.check_key("bk_wrong") is None and a.check_key(None) is None
    assert token not in str(db.api_keys())           # only the hash is stored
    assert a.revoke_key(rec["id"]) and a.check_key(token) is None
