"""Aprende la calibración de probabilidades con los resultados reales de la temporada.

Uso: python -m bot.calibrate [--validar]
  --validar: entrena con las primeras jornadas y mide en las últimas (que no ha visto),
             comparando con la media 50/50 anterior.
"""
from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

from . import calibration, data, props
from .main import load_config


def build_dataset(start: date, end: date, verbose: bool = True) -> pd.DataFrame:
    cfg = load_config()
    games, players = data.load()
    pl = props.add_combos(players)
    pidx = pl.set_index(["game_id", "player_id"])
    rows = []
    d = start
    while d <= end:
        day = d.isoformat()
        gt = games[games["date"] == day]
        if not gt.empty:
            gb, pb = games[games["date"] < day], players[players["date"] < day]
            yday = (d - timedelta(days=1)).isoformat()
            py = set(gb.loc[gb["date"] == yday, "home_id"]) | set(gb.loc[gb["date"] == yday, "away_id"])
            slate = [{"game_id": r.game_id, "home_id": r.home_id, "away_id": r.away_id, "home": r.home,
                      "away": r.away, "market_spread": None} for r in gt.itertuples()]
            col: list = []
            props.analyze(pb, gb, slate, {}, cfg, day, py, collect=col)
            for c in col:
                key = (c["game_id"], c["player_id"])
                if key not in pidx.index:
                    continue
                row = pidx.loc[key]
                if int(row["dnp"]) == 1 or pd.isna(row[c["stat"]]):
                    continue
                c["date"] = day
                c["hit"] = int(float(row[c["stat"]]) >= c["line"])
                rows.append(c)
            if verbose:
                print(f"  {day}: {len(col)} líneas evaluadas")
        d += timedelta(days=1)
    return pd.DataFrame(rows)


def _design(df: pd.DataFrame, stats: list[str]) -> np.ndarray:
    X = np.array([calibration.features(r) for r in df.to_dict("records")])
    S = np.array([[1.0 if s == st else 0.0 for st in stats] for s in df["stat"]])
    return np.hstack([np.ones((len(df), 1)), X, S])


def fit(df: pd.DataFrame, l2: float = 1.0, l2_stat: float = 20.0) -> dict:
    stats = sorted(df["stat"].unique())
    X, y = _design(df, stats), df["hit"].to_numpy(float)
    k = X.shape[1]
    pen = np.diag([0.0] + [l2] * 4 + [l2_stat] * len(stats))
    beta = np.zeros(k)
    for _ in range(50):  # Newton-Raphson (IRLS)
        p = 1 / (1 + np.exp(-(X @ beta)))
        g = X.T @ (p - y) + pen @ beta
        H = (X * (p * (1 - p))[:, None]).T @ X + pen
        step = np.linalg.solve(H, g)
        beta -= step
        if np.abs(step).max() < 1e-7:
            break
    return {"coefs": [float(b) for b in beta[:5]],
            "stat_offsets": {s: float(b) for s, b in zip(stats, beta[5:])},
            "features": ["const"] + calibration.FEATURES, "n": int(len(df)),
            "desde": str(df["date"].min()), "hasta": str(df["date"].max()),
            "actualizado": datetime.now().isoformat(timespec="minutes")}


def _report(df: pd.DataFrame, p: np.ndarray, name: str) -> None:
    y = df["hit"].to_numpy(float)
    pc = np.clip(p, 1e-4, 1 - 1e-4)
    ll = -np.mean(y * np.log(pc) + (1 - y) * np.log(1 - pc))
    print(f"  {name:12} logloss {ll:.4f} | brier {np.mean((p - y) ** 2):.4f}")
    t = df.assign(p=p, tramo=pd.cut(p, [0, .3, .45, .55, .64, .7, .76, .82, .88, .92, .96, 1]))
    print(t.groupby("tramo", observed=True).agg(n=("hit", "size"), acierto=("hit", "mean"), prob=("p", "mean")).round(3).to_string())


def main(validar: bool) -> None:
    cfg = load_config()
    start = date.fromisoformat(cfg["general"]["inicio_temporada"]) + timedelta(days=14)
    games, _ = data.load()
    end = date.fromisoformat(games["date"].max())
    print(f"Generando líneas de {start} a {end}...")
    df = build_dataset(start, end, verbose=False)
    print(f"{len(df)} líneas con resultado")
    if validar:
        days = sorted(df["date"].unique())
        cut = days[int(len(days) * 0.6)]
        tr, te = df[df["date"] < cut], df[df["date"] >= cut]
        cal = fit(tr)
        stats = sorted(tr["stat"].unique())
        p_new = np.array([calibration.apply(cal, r, r["stat"]) for r in te.to_dict("records")])
        p_old = 0.5 * te["p_emp"].to_numpy() + 0.5 * te["p_model"].to_numpy()
        print(f"\nValidación: entrena {len(tr)} líneas (hasta {cut}), prueba {len(te)} líneas (desde {cut})")
        print("Coeficientes:", dict(zip(cal["features"], np.round(cal["coefs"], 3))))
        _report(te, p_old, "50/50 antes")
        _report(te, p_new, "calibrado")
        # casos como Sengun/Jaquez: histórico alto, modelo bajo, media 50/50 en zona "valor"
        m = (p_old >= 0.64) & (p_old <= 0.76) & (te["p_emp"].to_numpy() >= 0.85)
        if m.sum():
            print(f"\nCasos 'histórico alto + modelo bajo' que antes caían en valor: {m.sum()} líneas, "
                  f"acierto real {te['hit'].to_numpy()[m].mean():.1%}, antes {p_old[m].mean():.1%}, "
                  f"ahora {p_new[m].mean():.1%}")
    cal = fit(df)
    calibration.CAL_FILE.write_text(json.dumps(cal, indent=1))
    calibration.reset()
    print(f"\nCalibración guardada ({cal['n']} líneas): {calibration.CAL_FILE}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--validar", action="store_true")
    main(ap.parse_args().validar)
