"""Cliente mínimo para las APIs públicas (gratuitas, sin clave) de ESPN."""
from __future__ import annotations

import time

import requests

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
HEADERS = {"Accept": "application/json"}  # User-Agent por defecto de python-requests

_session = requests.Session()
_session.headers.update(HEADERS)


def get_json(url: str, params: dict | None = None, retries: int = 4) -> dict:
    last = None
    for i in range(retries):
        try:
            r = _session.get(url, params=params, timeout=30)
            if r.status_code == 200:
                return r.json()
            last = f"HTTP {r.status_code}"
        except (requests.RequestException, ValueError) as e:  # red o JSON roto
            last = str(e)
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"No se pudo descargar {url} {params or ''}: {last}")


def scoreboard(date_yyyymmdd: str) -> dict:
    return get_json(f"{BASE}/scoreboard", {"dates": date_yyyymmdd, "limit": 50})


def summary(event_id: str) -> dict:
    return get_json(f"{BASE}/summary", {"event": event_id})


def injuries() -> dict:
    return get_json(f"{BASE}/injuries")
