"""Descarga y guarda (de forma incremental) los box scores de la temporada.

Se guardan dos CSV en data/:
  - games.csv    -> un partido por fila (marcador final)
  - players.csv  -> un jugador por partido (minutos, puntos, rebotes...)
La primera ejecución descarga toda la temporada; las siguientes solo lo nuevo.
"""
from __future__ import annotations

import json
import time
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from . import espn

DATA = Path(__file__).resolve().parent.parent / "data"
GAMES_CSV = DATA / "games.csv"
PLAYERS_CSV = DATA / "players.csv"
STATE = DATA / "state.json"

GAME_COLS = ["game_id", "date", "season", "season_type", "home_id", "home", "away_id", "away",
             "home_pts", "away_pts"]
PLAYER_COLS = ["game_id", "date", "team_id", "team", "opp_id", "opp", "home", "player_id", "player",
               "pos", "starter", "dnp", "reason", "min", "PTS", "REB", "AST", "STL", "BLK", "3PM",
               "TOV", "FGA", "FTA", "PTS1Q", "REB1Q", "AST1Q"]
Q1_COLS = ["PTS1Q", "REB1Q", "AST1Q"]


def _num(v, default=0.0):
    try:
        return float(str(v).replace("+", ""))
    except (TypeError, ValueError):
        return default


def q1_stats(ev: dict) -> dict[str, dict[str, float]] | None:
    """Puntos, rebotes y asistencias de cada jugador en el 1er cuarto, con la jugada a jugada.

    - Puntos: jugadas de anotación (el primer participante es el anotador).
    - Asistencias: canastas de 2 o 3 con "assists" (el segundo participante es el asistente).
    - Rebotes: jugadas "Defensive/Offensive Rebound" con jugador (los de equipo no cuentan).
    Validado contra el box score: la suma del partido completo coincide jugador a jugador.
    Devuelve None si el partido no tiene jugada a jugada."""
    plays = ev.get("plays") or []
    if not plays:
        return None
    out: dict[str, dict[str, float]] = {}

    def add(aid, col, v):
        out.setdefault(aid, {"PTS1Q": 0.0, "REB1Q": 0.0, "AST1Q": 0.0})[col] += v

    for p in plays:
        if (p.get("period") or {}).get("number") != 1:
            continue
        parts = [x.get("athlete", {}).get("id") for x in (p.get("participants") or [])]
        parts = [x for x in parts if x]
        if not parts:
            continue
        if p.get("scoringPlay"):
            add(parts[0], "PTS1Q", float(p.get("scoreValue") or 0))
            if p.get("shootingPlay") and p.get("scoreValue") in (2, 3) and len(parts) > 1 \
                    and "assist" in (p.get("text") or "").lower():
                add(parts[1], "AST1Q", 1.0)
        elif "rebound" in ((p.get("type") or {}).get("text") or "").lower():
            add(parts[0], "REB1Q", 1.0)
    return out


def parse_summary(ev: dict, game_date: str) -> tuple[dict, list[dict]]:
    comp = ev["header"]["competitions"][0]
    teams = {c["homeAway"]: c for c in comp["competitors"]}
    season = ev["header"]["season"]
    g = {
        "game_id": ev["header"]["id"], "date": game_date,
        "season": season.get("year"), "season_type": season.get("type"),
        "home_id": teams["home"]["team"]["id"], "home": teams["home"]["team"]["abbreviation"],
        "away_id": teams["away"]["team"]["id"], "away": teams["away"]["team"]["abbreviation"],
        "home_pts": _num(teams["home"].get("score")), "away_pts": _num(teams["away"].get("score")),
    }
    q1 = q1_stats(ev)
    rows = []
    for block in ev.get("boxscore", {}).get("players", []):
        tid = block["team"]["id"]
        is_home = tid == g["home_id"]
        opp_id, opp = (g["away_id"], g["away"]) if is_home else (g["home_id"], g["home"])
        for st in block.get("statistics", [])[:1]:
            keys = st.get("keys", [])
            for a in st.get("athletes", []):
                vals = dict(zip(keys, a.get("stats") or []))
                fg = str(vals.get("fieldGoalsMade-fieldGoalsAttempted", "0-0")).split("-")
                tp = str(vals.get("threePointFieldGoalsMade-threePointFieldGoalsAttempted", "0-0")).split("-")
                ft = str(vals.get("freeThrowsMade-freeThrowsAttempted", "0-0")).split("-")
                mins = _num(vals.get("minutes"))
                dnp = bool(a.get("didNotPlay")) or (not a.get("stats")) or mins <= 0
                ath = a["athlete"]
                rows.append({
                    "game_id": g["game_id"], "date": game_date, "team_id": tid,
                    "team": block["team"]["abbreviation"], "opp_id": opp_id, "opp": opp,
                    "home": int(is_home), "player_id": ath["id"], "player": ath.get("displayName", ""),
                    "pos": (ath.get("position") or {}).get("abbreviation", ""),
                    "starter": int(bool(a.get("starter"))), "dnp": int(dnp),
                    "reason": a.get("reason", "") if dnp else "",
                    "min": 0.0 if dnp else mins,
                    "PTS": _num(vals.get("points")), "REB": _num(vals.get("rebounds")),
                    "AST": _num(vals.get("assists")), "STL": _num(vals.get("steals")),
                    "BLK": _num(vals.get("blocks")), "3PM": _num(tp[0]),
                    "TOV": _num(vals.get("turnovers")), "FGA": _num(fg[-1]), "FTA": _num(ft[-1]),
                    **{c: ((0.0 if dnp else q1.get(ath["id"], {}).get(c, 0.0)) if q1 is not None else None)
                       for c in Q1_COLS},
                })
    return g, rows


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    if GAMES_CSV.exists():
        games = pd.read_csv(GAMES_CSV, dtype={"game_id": str, "home_id": str, "away_id": str})
        players = pd.read_csv(PLAYERS_CSV, dtype={"game_id": str, "team_id": str, "opp_id": str,
                                                   "player_id": str, "reason": str})
        players["reason"] = players["reason"].fillna("")
    else:
        games = pd.DataFrame(columns=GAME_COLS)
        players = pd.DataFrame(columns=PLAYER_COLS)
    return games, players


def backfill_q1(games: pd.DataFrame, players: pd.DataFrame, verbose: bool = True) -> pd.DataFrame:
    """Añade las estadísticas del 1er cuarto a partidos descargados antes de existir esas columnas."""
    for c in Q1_COLS:
        if c not in players.columns:
            players[c] = float("nan")
    miss = players[Q1_COLS].isna().any(axis=1) & (players["dnp"] == 0)
    missing = sorted(set(players.loc[miss, "game_id"]))
    if not missing:
        return players
    if verbose:
        print(f"  Calculando estadísticas del 1er cuarto de {len(missing)} partidos...")
    for gid in missing:
        q1 = q1_stats(espn.summary(gid))
        if q1 is None:
            continue
        m = players["game_id"] == gid
        for c in Q1_COLS:
            players.loc[m, c] = [0.0 if d else q1.get(pid, {}).get(c, 0.0)
                                 for pid, d in zip(players.loc[m, "player_id"], players.loc[m, "dnp"])]
        time.sleep(0.1)
    players.sort_values(["date", "game_id", "team", "player"]).to_csv(PLAYERS_CSV, index=False)
    return players


def update(season_start: date, through: date, verbose: bool = True) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Descarga los partidos terminados entre la última fecha revisada y `through` (incluida)."""
    DATA.mkdir(exist_ok=True)
    games, players = load()
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    known = set(games["game_id"].astype(str))

    start = season_start
    if state.get("last_scanned"):
        # se repasan 2 días por si algún partido se aplazó o terminó tarde
        start = max(season_start, date.fromisoformat(state["last_scanned"]) - timedelta(days=2))

    new_g, new_p = [], []
    d = start
    while d <= through:
        sb = espn.scoreboard(d.strftime("%Y%m%d"))
        for e in sb.get("events", []):
            stype = (e.get("season") or {}).get("type")
            done = e.get("status", {}).get("type", {}).get("completed")
            if stype not in (2, 3, 5) or not done or e["id"] in known:  # 2=regular,3=playoffs,5=play-in
                continue
            g, rows = parse_summary(espn.summary(e["id"]), d.isoformat())
            new_g.append(g)
            new_p.extend(rows)
            known.add(e["id"])
            time.sleep(0.15)
        if verbose:
            print(f"  {d}: {len(sb.get('events', []))} partidos en calendario")
        d += timedelta(days=1)

    if new_g:
        games = pd.concat([games, pd.DataFrame(new_g, columns=GAME_COLS)], ignore_index=True)
        players = pd.concat([players, pd.DataFrame(new_p, columns=PLAYER_COLS)], ignore_index=True)
        games.sort_values(["date", "game_id"]).to_csv(GAMES_CSV, index=False)
        players.sort_values(["date", "game_id", "team", "player"]).to_csv(PLAYERS_CSV, index=False)
    state["last_scanned"] = through.isoformat()
    STATE.write_text(json.dumps(state, indent=2))
    if verbose:
        print(f"  +{len(new_g)} partidos nuevos (total {len(games)})")
    games, players = load()
    players = backfill_q1(games, players, verbose)
    return games, players
