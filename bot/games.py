"""Ganador del partido y total de puntos.

Modelo propio: rating ofensivo/defensivo de cada equipo (regresión ridge sobre los marcadores de
la temporada, dando más peso a lo reciente) + ventaja de campo + penalización por back-to-back.
Si ESPN publica la línea de DraftKings (gratis), se mezcla con ella (peso configurable): el
mercado ya tiene en cuenta lesiones y noticias de última hora.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def _phi(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def _z(p: float) -> float:
    # inversa aproximada de la normal (Acklam simplificada vía bisección: suficiente aquí)
    lo, hi = -6.0, 6.0
    for _ in range(60):
        mid = (lo + hi) / 2
        if _phi(mid) < p:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def fit_ratings(games: pd.DataFrame, today: str) -> dict:
    g = games[(games["season"] == games["season"].max()) & (games["date"] < today)].copy()
    teams = sorted(set(g["home_id"]) | set(g["away_id"]))
    idx = {t: i for i, t in enumerate(teams)}
    n = len(teams)
    # columnas: [constante, ventaja_campo, O_1..O_n, D_1..D_n]
    rows, y, w = [], [], []
    age = (pd.Timestamp(today) - pd.to_datetime(g["date"])).dt.days.to_numpy()
    rec = 0.5 ** (age / 45.0)
    for (_, r), wt in zip(g.iterrows(), rec):
        for team, opp, pts, home in ((r["home_id"], r["away_id"], r["home_pts"], 1),
                                     (r["away_id"], r["home_id"], r["away_pts"], 0)):
            x = np.zeros(2 + 2 * n)
            x[0], x[1] = 1, home
            x[2 + idx[team]] = 1
            x[2 + n + idx[opp]] = 1
            rows.append(x); y.append(pts); w.append(wt)
    X, y, w = np.array(rows), np.array(y, float), np.array(w)
    lam = 4.0
    sw = np.sqrt(w)
    Xa = np.vstack([X * sw[:, None], np.hstack([np.zeros((2 * n, 2)), np.eye(2 * n) * math.sqrt(lam)])])
    ya = np.concatenate([y * sw, np.zeros(2 * n)])
    beta, *_ = np.linalg.lstsq(Xa, ya, rcond=None)
    pred = X @ beta
    # error típico del margen y del total (por partido)
    res = (y - pred).reshape(-1, 2)
    sd_margin = float(np.std(res[:, 0] - res[:, 1]))
    sd_total = float(np.std(res[:, 0] + res[:, 1]))
    return {"beta": beta, "idx": idx, "n": n,
            # el error dentro de muestra subestima el real: se infla un 15% (calibrado con backtest)
            "sd_margin": max(sd_margin, 11.5), "sd_total": max(sd_total * 1.15, 18.0)}


def _team_pts(model: dict, team: str, opp: str, home: int) -> float:
    b, idx, n = model["beta"], model["idx"], model["n"]
    if team not in idx or opp not in idx:
        return b[0] + b[1] * home
    return b[0] + b[1] * home + b[2 + idx[team]] + b[2 + n + idx[opp]]


def _american_to_prob(odds) -> float | None:
    try:
        o = float(str(odds).replace("+", ""))
    except (TypeError, ValueError):
        return None
    if o == 0:
        return None
    return 100 / (o + 100) if o > 0 else -o / (-o + 100)


def _team_history(games: pd.DataFrame, tid: str, today: str, n: int = 10) -> pd.DataFrame:
    g = games[((games["home_id"] == tid) | (games["away_id"] == tid)) & (games["date"] < today)]
    g = g[g["season"] == games["season"].max()].sort_values("date").tail(n).copy()
    g["total"] = g["home_pts"] + g["away_pts"]
    g["won"] = np.where(g["home_id"] == tid, g["home_pts"] > g["away_pts"], g["away_pts"] > g["home_pts"])
    return g


def analyze(games: pd.DataFrame, slate: list[dict], b2b: dict[str, bool], cfg: dict, today: str) -> dict:
    pc = cfg["partidos"]
    wm = pc["peso_mercado"]
    model = fit_ratings(games, today)
    zt = _z(pc["probabilidad_total"])
    out = {}
    for g in slate:
        h, a = g["home_id"], g["away_id"]
        hp = _team_pts(model, h, a, 1) - (1.0 if b2b.get(h) else 0) + (0.5 if b2b.get(a) else 0)
        ap = _team_pts(model, a, h, 0) - (1.0 if b2b.get(a) else 0) + (0.5 if b2b.get(h) else 0)
        m_margin, m_total = hp - ap, hp + ap
        p_model = _phi(m_margin / model["sd_margin"])

        margin, total, p_home = m_margin, m_total, p_model
        mk_margin = -g["market_spread"] if g.get("market_spread") is not None else None
        mk_total = g.get("market_total")
        ph, pa = _american_to_prob(g.get("ml_home")), _american_to_prob(g.get("ml_away"))
        p_market = ph / (ph + pa) if ph and pa else (_phi(mk_margin / model["sd_margin"]) if mk_margin is not None else None)
        if mk_margin is not None:
            margin = wm * mk_margin + (1 - wm) * m_margin
        if mk_total:
            total = wm * mk_total + (1 - wm) * m_total
        if p_market is not None:
            p_home = wm * p_market + (1 - wm) * p_model

        over_line = math.floor((total - zt * model["sd_total"]) * 2) / 2
        if over_line == int(over_line):
            over_line -= 0.5
        under_line = math.ceil((total + zt * model["sd_total"]) * 2) / 2
        if under_line == int(under_line):
            under_line += 0.5

        hh, ah = _team_history(games, h, today), _team_history(games, a, today)
        out[g["game_id"]] = {
            "p_home": p_home, "p_away": 1 - p_home, "p_model_home": p_model, "p_market_home": p_market,
            "margin": margin, "total": total, "model_total": m_total, "model_margin": m_margin,
            "over_line": over_line, "under_line": under_line,
            "sd_total": model["sd_total"], "sd_margin": model["sd_margin"],
            "p_over": 1 - _phi((over_line - total) / model["sd_total"]),
            "p_under": _phi((under_line - total) / model["sd_total"]),
            "home_hist": {"won": int(hh["won"].sum()), "n": len(hh), "over": int((hh["total"] > over_line).sum()),
                          "under": int((hh["total"] < under_line).sum()), "avg_total": float(hh["total"].mean()) if len(hh) else None},
            "away_hist": {"won": int(ah["won"].sum()), "n": len(ah), "over": int((ah["total"] > over_line).sum()),
                          "under": int((ah["total"] < under_line).sum()), "avg_total": float(ah["total"].mean()) if len(ah) else None},
        }
    return out
