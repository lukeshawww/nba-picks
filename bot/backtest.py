"""Backtest: simula el bot en jornadas pasadas (solo con datos anteriores a cada día) y mide el acierto real.

Uso: python -m bot.backtest --desde 2026-11-05 --hasta 2026-11-27
Nota: no conoce el parte de lesiones histórico; los jugadores que no jugaron cuentan como apuesta nula
(igual que hace bet365 con las props de un jugador que no sale a pista).
"""
from __future__ import annotations

import argparse
from datetime import date, timedelta

import pandas as pd

from . import combo, data, games as games_mod, odds, props
from .main import load_config


def run(start: date, end: date) -> None:
    cfg = load_config()
    games, players = data.load()
    pl = props.add_combos(players)
    pidx = pl.set_index(["game_id", "player_id"])
    rows, grows, crows = [], [], []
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
            rows.append({"date": day, "tier": p.get("tier", "seguro"), "stat": p["stat"], "dir": p["direction"], "prob": p["prob"], "hit": int(hit)})
        gi = games_mod.analyze(gb, slate, {t: t in played_y for s in slate for t in (s["home_id"], s["away_id"])}, cfg, day)
        cb = combo.build(picks, slate, cfg, gi)
        if cb:
            legs_ok, prob, cuota, void, nh, casa = True, 1.0, 1.0, 0, 0, 1.0
            for p in cb["legs"]:
                key = (p["game_id"], p["player_id"])
                if key not in pidx.index or int(pidx.loc[key]["dnp"]) == 1:
                    void += 1
                    continue  # selección nula: cuenta como cuota 1
                v = float(pidx.loc[key][p["stat"]])
                hit = v >= p["line"] if p["direction"] == "over" else v < p["line"]
                legs_ok &= bool(hit)
                nh += int(hit)
                prob *= p["prob"]
                cuota *= 1 / p["prob"]
                casa *= odds.book(p["prob"], odds.recorte(cfg))
            crows.append({"date": day, "legs": len(cb["legs"]), "void": void, "prob": prob, "cuota": cuota,
                          "win": int(legs_ok), "legs_hit": nh, "casa": casa, "leg_p": prob ** (1 / max(1, len(cb["legs"]) - void))})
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
    agg = dict(n=("hit", "size"), acierto=("hit", "mean"), prob=("prob", "mean"))
    for tier, t in df.groupby("tier"):
        print(f"\n===== PROPS DE JUGADOR · nivel {tier.upper()} =====")
        print(f"Picks válidos: {len(t)}  |  acierto real: {t.hit.mean():.1%}  |  prob. media del modelo: {t.prob.mean():.1%}"
              f"  |  cuota justa media: {(1 / t.prob).mean():.2f}"
              f"  |  cuota bet365 estimada media: {odds.book(t.prob, odds.recorte(cfg)).mean():.2f}")
        print("\nPor dirección:\n", t.groupby("dir").agg(**agg).round(3))
        print("\nPor estadística:\n", t.groupby("stat").agg(**agg).round(3))
        bins = {"seguro": [0.85, 0.9, 0.93, 0.95, 1.0], "valor": [0.6, 0.7, 0.74, 0.78, 0.82], "alto": [0.35, 0.45, 0.5, 0.55, 0.6]}[tier]
        print("\nCalibración por tramo:\n",
              t.assign(tramo=pd.cut(t.prob, bins)).groupby("tramo", observed=True).agg(**agg).round(3))
    cdf = pd.DataFrame(crows)
    if not cdf.empty:
        print("\n===== COMBINADA DEL DÍA (picks de valor) =====")
        print(f"Jornadas: {len(cdf)} | selecciones medias: {cdf.legs.mean():.1f} | cuota justa media: {cdf.cuota.mean():.2f}")
        print(f"Combinadas acertadas: {cdf.win.sum()}/{len(cdf)} ({cdf.win.mean():.1%}) | prob. media prevista: {cdf.prob.mean():.1%}")
        valid = (cdf.legs - cdf.void).sum()
        print(f"Selecciones acertadas: {cdf.legs_hit.sum()}/{valid} ({cdf.legs_hit.sum() / valid:.1%}) | prob. media por selección: {cdf.leg_p.mean():.1%}")
        print(f"Cuota bet365 estimada media: {cdf.casa.mean():.2f}")
        for col, nombre in (("cuota", "a cuota justa"), ("casa", "a la cuota estimada de bet365")):
            pagos = [(getattr(r, col) if r.win else 0) - 1 for r in cdf.itertuples()]
            print(f"Beneficio apostando 1 u. cada día {nombre}: {sum(pagos):+.2f} u. ({sum(pagos) / len(cdf):+.1%} por apuesta)")
        print(cdf[["date", "legs", "void", "legs_hit", "cuota", "prob", "win"]].round(3).to_string(index=False))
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
