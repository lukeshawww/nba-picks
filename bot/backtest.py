"""Backtest: simula el bot en jornadas pasadas (solo con datos anteriores a cada día) y mide el acierto real.

Uso: python -m bot.backtest --desde 2026-11-05 --hasta 2026-11-27
Nota: no conoce el parte de lesiones histórico; los jugadores que no jugaron cuentan como apuesta nula
(igual que hace bet365 con las props de un jugador que no sale a pista).
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta

import pandas as pd

from . import data, games as games_mod, props
from .main import load_config


def run(start: date, end: date) -> None:
    cfg = load_config()
    games, players = data.load()
    pl = props.add_combos(players)
    pidx = pl.set_index(["game_id", "player_id"])
    rows, grows = [], []
    d = start
    while d <= end:
        day = d.isoformat()
        g_today = games[games["date"] == day]
        if g_today.empty:
            d += timedelta(days=1)
            continue
        gb, pb = games[games["date"] < day], players[players["date"] < day]
        yday = (d - timedelta(days=1)).isoformat()
        played_y = set(gb.loc[gb["date"] == yday, "home_id"]) | set(gb.loc[gb["date"] == yday, "away_id"])
        slate = [{"game_id": r.game_id, "home_id": r.home_id, "away_id": r.away_id, "home": r.home, "away": r.away,
                  "market_spread": None} for r in g_today.itertuples()]
        picks, ctx = props.analyze(pb, gb, slate, {}, cfg, day, played_y)
        for p in picks:
            key = (p["game_id"], p["player_id"])
            if key not in pidx.index or int(pidx.loc[key]["dnp"]) == 1:
                continue  # nula
            v = float(pidx.loc[key][p["stat"]])
            hit = v >= p["line"] if p["direction"] == "over" else v < p["line"]
            rows.append({"date": day, "stat": p["stat"], "dir": p["direction"], "prob": p["prob"], "hit": int(hit)})
        gi = games_mod.analyze(gb, slate, {t: t in played_y for s in slate for t in (s["home_id"], s["away_id"])}, cfg, day)
        for r in g_today.itertuples():
            x = gi[r.game_id]
            total = r.home_pts + r.away_pts
            fav_home = x["p_home"] >= 0.5
            grows.append({"p_fav": max(x["p_home"], x["p_away"]), "fav_won": int((r.home_pts > r.away_pts) == fav_home),
                          "over_hit": int(total > x["over_line"]), "under_hit": int(total < x["under_line"])})
        print(f"{day}: {len(picks)} picks")
        d += timedelta(days=1)

    df = pd.DataFrame(rows)
    if df.empty:
        print("Sin picks en el periodo")
        return
    print("\n===== PROPS DE JUGADOR =====")
    print(f"Picks válidos: {len(df)}  |  acierto real: {df.hit.mean():.1%}  |  prob. media del modelo: {df.prob.mean():.1%}")
    print("\nPor dirección:\n", df.groupby("dir").agg(n=("hit", "size"), acierto=("hit", "mean"), prob=("prob", "mean")).round(3))
    print("\nPor estadística:\n", df.groupby("stat").agg(n=("hit", "size"), acierto=("hit", "mean"), prob=("prob", "mean")).round(3))
    df["tramo"] = pd.cut(df.prob, [0.85, 0.9, 0.93, 0.95, 1.0])
    print("\nCalibración por tramo de probabilidad:\n",
          df.groupby("tramo", observed=True).agg(n=("hit", "size"), acierto=("hit", "mean"), prob=("prob", "mean")).round(3))
    gdf = pd.DataFrame(grows)
    print("\n===== PARTIDOS (solo modelo propio; sin línea de mercado en el backtest) =====")
    print(f"Partidos: {len(gdf)} | favorito ganó: {gdf.fav_won.mean():.1%} (prob media {gdf.p_fav.mean():.1%})")
    print(f"Total 'más de' alternativo cumplido: {gdf.over_hit.mean():.1%} | 'menos de': {gdf.under_hit.mean():.1%}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--desde", required=True)
    ap.add_argument("--hasta", required=True)
    a = ap.parse_args()
    run(date.fromisoformat(a.desde), date.fromisoformat(a.hasta))
