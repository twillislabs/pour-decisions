"""Small JSON-file store for stations and drink recipes."""

from __future__ import annotations

import json
import os
import threading
import uuid
from pathlib import Path

from .protocol import STATIONS

DEFAULT = {
    "stations": {s: {"ingredient": ""} for s in STATIONS},
    "drinks": [
        {"id": "margarita", "name": "Margarita", "color": "#c6e377",
         "ingredients": [{"ingredient": "Tequila", "ml": 50}, {"ingredient": "Triple Sec", "ml": 20},
                         {"ingredient": "Lime Juice", "ml": 25}]},
        {"id": "cosmo", "name": "Cosmopolitan", "color": "#f06292",
         "ingredients": [{"ingredient": "Vodka", "ml": 40}, {"ingredient": "Triple Sec", "ml": 15},
                         {"ingredient": "Cranberry Juice", "ml": 30}, {"ingredient": "Lime Juice", "ml": 15}]},
        {"id": "daiquiri", "name": "Daiquiri", "color": "#fff176",
         "ingredients": [{"ingredient": "White Rum", "ml": 60}, {"ingredient": "Lime Juice", "ml": 25},
                         {"ingredient": "Simple Syrup", "ml": 15}]},
        {"id": "screwdriver", "name": "Screwdriver", "color": "#ffb74d",
         "ingredients": [{"ingredient": "Vodka", "ml": 45}, {"ingredient": "Orange Juice", "ml": 120}]},
        {"id": "rum-coke", "name": "Rum & Coke", "color": "#8d6e63",
         "ingredients": [{"ingredient": "White Rum", "ml": 50}, {"ingredient": "Cola", "ml": 120}]},
    ],
}


class Store:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.Lock()
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            self._write(DEFAULT)

    def read(self) -> dict:
        with self._lock:
            data = json.loads(self.path.read_text())
        for s in STATIONS:
            data["stations"].setdefault(s, {"ingredient": ""})
        return data

    def _write(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, self.path)

    def update(self, fn) -> dict:
        with self._lock:
            data = json.loads(self.path.read_text())
            fn(data)
            self._write(data)
            return data

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:8]
