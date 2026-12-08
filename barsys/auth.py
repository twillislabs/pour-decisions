"""Admin PIN + signed session cookie. No extra dependencies.

The PIN comes from BARSYS_ADMIN_PIN, or is set once from the UI on first run (stored as a
scrypt hash in data/admin.json). Sessions are HMAC-signed cookies; changing the PIN bumps a
generation counter so old sessions stop working.

API keys (for scripts and AI agents) are random bearer tokens; only their SHA-256 is stored.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from pathlib import Path

COOKIE = "barsys_admin"
SESSION_DAYS = 30
MAX_FAILS = 5
FAIL_WINDOW = 300  # seconds


class Auth:
    def __init__(self, data_dir: Path, env_pin: str = ""):
        self.path = data_dir / "admin.json"
        self.env_pin = env_pin.strip()
        self._lock = threading.Lock()
        self._fails: dict[str, list[float]] = {}
        data_dir.mkdir(parents=True, exist_ok=True)
        self.data = json.loads(self.path.read_text()) if self.path.exists() else {}
        if "secret" not in self.data:
            self.data["secret"] = secrets.token_hex(32)
            self.data.setdefault("gen", 1)
            self._save()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data))
        os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    # ---- PIN -----------------------------------------------------------------
    @property
    def configured(self) -> bool:
        return bool(self.env_pin or self.data.get("pin_hash"))

    @property
    def pin_from_env(self) -> bool:
        return bool(self.env_pin)

    @staticmethod
    def _hash(pin: str, salt: bytes) -> bytes:
        return hashlib.scrypt(pin.encode(), salt=salt, n=2**14, r=8, p=1, dklen=32)

    def set_pin(self, pin: str) -> None:
        salt = secrets.token_bytes(16)
        with self._lock:
            self.data["pin_hash"] = salt.hex() + ":" + self._hash(pin, salt).hex()
            self.data["gen"] = int(self.data.get("gen", 1)) + 1
            self._save()

    def check_pin(self, pin: str) -> bool:
        if self.env_pin:
            return hmac.compare_digest(pin.encode(), self.env_pin.encode())
        stored = self.data.get("pin_hash")
        if not stored:
            return False
        salt_hex, h_hex = stored.split(":")
        return hmac.compare_digest(self._hash(pin, bytes.fromhex(salt_hex)), bytes.fromhex(h_hex))

    # ---- brute-force throttle --------------------------------------------------
    def throttled(self, ip: str) -> int:
        """Seconds until this client may try again (0 = allowed)."""
        now = time.time()
        hits = [t for t in self._fails.get(ip, []) if now - t < FAIL_WINDOW]
        self._fails[ip] = hits
        if len(hits) >= MAX_FAILS:
            return int(FAIL_WINDOW - (now - hits[0])) + 1
        return 0

    def record_fail(self, ip: str) -> None:
        self._fails.setdefault(ip, []).append(time.time())

    def clear_fails(self, ip: str) -> None:
        self._fails.pop(ip, None)

    # ---- API keys --------------------------------------------------------------
    @staticmethod
    def _key_hash(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def create_key(self, name: str) -> tuple[dict, str]:
        token = "bk_" + secrets.token_urlsafe(32)
        rec = {"id": secrets.token_hex(4), "name": name, "hash": self._key_hash(token),
               "hint": f"{token[:6]}…{token[-4:]}", "created": time.time(), "last_used": None}
        with self._lock:
            self.data.setdefault("api_keys", []).append(rec)
            self._save()
        return self._public(rec), token

    @staticmethod
    def _public(rec: dict) -> dict:
        return {k: v for k, v in rec.items() if k != "hash"}

    def list_keys(self) -> list[dict]:
        return [self._public(r) for r in self.data.get("api_keys", [])]

    def revoke_key(self, key_id: str) -> bool:
        with self._lock:
            keys = self.data.get("api_keys", [])
            left = [r for r in keys if r["id"] != key_id]
            if len(left) == len(keys):
                return False
            self.data["api_keys"] = left
            self._save()
        return True

    def check_key(self, token: str | None) -> dict | None:
        if not token or not token.startswith("bk_"):
            return None
        h = self._key_hash(token)
        for r in self.data.get("api_keys", []):
            if hmac.compare_digest(r["hash"], h):
                now = time.time()
                if not r.get("last_used") or now - r["last_used"] > 600:   # don't rewrite the file on every call
                    with self._lock:
                        r["last_used"] = now
                        self._save()
                return r
        return None

    # ---- sessions ------------------------------------------------------------
    def _sign(self, msg: str) -> str:
        return hmac.new(bytes.fromhex(self.data["secret"]), msg.encode(), hashlib.sha256).hexdigest()

    def make_token(self) -> str:
        msg = f"{int(time.time()) + SESSION_DAYS * 86400}.{self.data.get('gen', 1)}"
        return f"{msg}.{self._sign(msg)}"

    def valid(self, token: str | None) -> bool:
        if not token or token.count(".") != 2:
            return False
        exp, gen, sig = token.split(".")
        if not hmac.compare_digest(sig, self._sign(f"{exp}.{gen}")):
            return False
        try:
            return int(exp) > time.time() and int(gen) == int(self.data.get("gen", 1))
        except ValueError:
            return False
