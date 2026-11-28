"""Combinada del día con picks de nivel VALOR.

Las cuotas se MULTIPLICAN (1,35 x 1,35 = 1,82), igual que las probabilidades
(0,75 x 0,75 = 0,56). Para llegar a la cuota objetivo (5 o más) se van añadiendo
selecciones de partidos distintos hasta que el producto de cuotas justas la supera.

Criterio de elección (por orden):
  1. Un pick por partido (resultados de partidos distintos ~ independientes). Si la jornada es
     corta y no llega a la cuota, se permite un 2º pick del mismo partido, del otro equipo.
  2. Sin avisos graves (dudoso, no jugó el último partido).
  3. Los más consistentes: racha reciente y temporada (min(L10, temporada)).
  4. A igualdad, mayor acuerdo entre el acierto histórico y el modelo.
"""
from __future__ import annotations

import math

AVISOS_GRAVES = ("Dudoso", "No jugó")


def _score(p: dict) -> tuple:
    consistencia = min(p["r10"], p["rS"])
    acuerdo = -abs(p["p_emp"] - p["p_model"])
    return (consistencia, acuerdo, p["prob"])


def build(player_picks: list[dict], slate: list[dict], cfg: dict) -> dict | None:
    cc = cfg.get("combinada", {})
    if not cc.get("activa", True):
        return None
    objetivo = cc.get("cuota_objetivo", 5.0)
    max_legs = cc.get("max_selecciones", 8)
    min_legs = cc.get("min_selecciones", 3)
    abiertos = {g["game_id"] for g in slate if g.get("status", "STATUS_SCHEDULED") == "STATUS_SCHEDULED"}
    by_id = {g["game_id"]: g for g in slate}

    cands = [p for p in player_picks if p.get("tier") == "valor" and p["game_id"] in abiertos
             and not any(f.startswith(AVISOS_GRAVES) for f in p.get("flags", []))]
    cands.sort(key=_score, reverse=True)

    legs, players_used = [], set()
    teams_used: dict[str, set] = {}  # game_id -> equipos ya usados
    cuota = 1.0

    def done():
        return (cuota >= objetivo and len(legs) >= min_legs) or len(legs) >= max_legs

    # 1ª pasada: un pick por partido. 2ª (solo si no llega, p. ej. jornadas cortas): otro del
    # mismo partido pero del equipo contrario.
    for max_per_game in (1, 2):
        for p in cands:
            if done():
                break
            used = teams_used.get(p["game_id"], set())
            if p["player_id"] in players_used or len(used) >= max_per_game or p["team_id"] in used:
                continue
            legs.append(p)
            players_used.add(p["player_id"])
            teams_used.setdefault(p["game_id"], set()).add(p["team_id"])
            cuota *= 1 / p["prob"]
        if done():
            break

    if len(legs) < min_legs:
        return None
    prob = math.prod(p["prob"] for p in legs)
    out_legs = []
    for p in sorted(legs, key=lambda x: by_id.get(x["game_id"], {}).get("start_utc", "")):
        g = by_id.get(p["game_id"], {})
        out_legs.append({**p, "start_local": g.get("start_local", ""), "matchup": g.get("matchup", p.get("matchup", ""))})
    return {
        "legs": out_legs, "prob": prob, "cuota_justa": 1 / prob,
        "alcanza_objetivo": (1 / prob) >= objetivo, "objetivo": objetivo,
    }
