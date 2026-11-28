"""Análisis de props de jugador (puntos, rebotes, asistencias, triples, combinados...).

Para cada jugador que juega esta noche y cada estadística:
  1. Cuenta en cuántos de los últimos 10 partidos (y de la temporada) se habría cumplido cada línea.
  2. Calcula una probabilidad corregida, porque un 9/10 en bruto no significa un 90% real:
       - acierto ponderado (los partidos recientes pesan más) con suavizado bayesiano
       - modelo binomial negativo: ritmo por minuto x minutos previstos x rival
         (también tiene en cuenta los partidos seguidos, back-to-back)
  3. Se queda con la línea más exigente que siga pasando los umbrales del config.
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

COMBOS = {"PRA": ["PTS", "REB", "AST"], "PR": ["PTS", "REB"], "PA": ["PTS", "AST"], "RA": ["REB", "AST"]}
BASE_STATS = ["PTS", "REB", "AST", "STL", "BLK", "3PM"]

NOMBRES = {
    "PTS": "Puntos", "REB": "Rebotes", "AST": "Asistencias", "3PM": "Triples", "STL": "Robos",
    "BLK": "Tapones", "PRA": "Pts+Reb+Ast", "PR": "Pts+Reb", "PA": "Pts+Ast", "RA": "Reb+Ast",
}

HALF_LIFE = 12  # partidos: a los 12 partidos de antigüedad un partido pesa la mitad


# ---------- distribuciones ----------
def _nb_cdf(k: int, mu: float, var: float) -> float:
    """P(X <= k) para una binomial negativa con media mu y varianza var (Poisson si var<=mu)."""
    if k < 0:
        return 0.0
    mu = max(mu, 1e-6)
    if var <= mu * 1.0001:
        term = math.exp(-mu)
        total = term
        for i in range(1, k + 1):
            term *= mu / i
            total += term
        return min(total, 1.0)
    r = mu * mu / (var - mu)
    p = r / (r + mu)
    total = 0.0
    for i in range(0, k + 1):
        total += math.exp(math.lgamma(i + r) - math.lgamma(i + 1) - math.lgamma(r)
                          + r * math.log(p) + i * math.log(1 - p))
    return min(total, 1.0)


def _weights(n: int) -> np.ndarray:
    age = np.arange(n)[::-1]  # 0 = partido más reciente
    return 0.5 ** (age / HALF_LIFE)


# ---------- contexto ----------
def add_combos(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    for c, parts in COMBOS.items():
        df[c] = df[parts].sum(axis=1)
    return df


def opponent_factors(played: pd.DataFrame, stats: list[str]) -> dict[str, dict[str, float]]:
    """Cuánto concede cada equipo en cada estadística respecto a la media de la liga (factor ~0.92-1.08)."""
    per_game = played.groupby(["game_id", "opp_id"])[stats].sum().reset_index()
    allowed = per_game.groupby("opp_id")[stats].mean()
    league = per_game[stats].mean()
    out: dict[str, dict[str, float]] = {}
    for tid, row in allowed.iterrows():
        out[tid] = {s: float(np.clip((row[s] / league[s]) ** 0.5, 0.92, 1.08)) if league[s] > 0 else 1.0
                    for s in stats}
    return out


def team_last_games(games: pd.DataFrame) -> dict[str, list[tuple[str, str]]]:
    """team_id -> lista de (fecha, game_id) ordenada."""
    out: dict[str, list[tuple[str, str]]] = {}
    for _, g in games.sort_values("date").iterrows():
        for tid in (g["home_id"], g["away_id"]):
            out.setdefault(tid, []).append((g["date"], g["game_id"]))
    return out


# ---------- análisis principal ----------
def analyze(players: pd.DataFrame, games: pd.DataFrame, slate: list[dict], injuries: dict, cfg: dict,
            today: str, played_yesterday: set[str] | None = None) -> tuple[list[dict], dict[str, dict]]:
    fj, um, lr = cfg["filtros_jugadores"], cfg["umbrales"], cfg["lineas_realistas"]
    q_low = lr.get("riesgo_pocos_minutos", 0.05)
    stats = [s for s in cfg["mercados"]["activos"] if s in BASE_STATS or s in COMBOS]
    over_lines, under_lines = cfg["lineas_over"], cfg["lineas_under"]
    with_unders = cfg["mercados"].get("incluir_unders", True)

    season = games["season"].max()
    season_games = set(games.loc[games["season"] == season, "game_id"])
    df = players[players["game_id"].isin(season_games)].copy()
    df = add_combos(df).sort_values(["date", "game_id"])
    played = df[df["dnp"] == 0]
    opp_f = opponent_factors(played, BASE_STATS + list(COMBOS))
    team_games = team_last_games(games[games["season"] == season])

    # equipo actual de cada jugador = el de su partido más reciente
    latest = df.sort_values("date").groupby("player_id").tail(1).set_index("player_id")

    picks: list[dict] = []
    context: dict[str, dict] = {}  # por game_id: bajas, back-to-back...

    for g in slate:
        gctx = {"bajas": {}, "dudosos": {}, "b2b": {}}
        for side in ("home", "away"):
            tid, opp_id = g[f"{side}_id"], g["away_id" if side == "home" else "home_id"]
            tgames = [x for x in team_games.get(tid, []) if x[0] < today]
            if played_yesterday is not None:
                b2b = tid in played_yesterday
            else:
                b2b = bool(tgames) and (pd.Timestamp(today) - pd.Timestamp(tgames[-1][0])).days == 1
            gctx["b2b"][tid] = b2b
            last2_ids = [x[1] for x in tgames[-2:]]

            roster = latest[latest["team_id"] == tid].index
            pl_team = played[played["player_id"].isin(roster)]
            avg_min = pl_team.groupby("player_id")["min"].apply(lambda s: s.tail(10).mean())

            # bajas importantes NUEVAS (jugó alguno de los 3 últimos partidos): más uso para los demás.
            # Las bajas largas ya están reflejadas en las estadísticas recientes.
            last3_ids = {x[1] for x in tgames[-3:]}
            key_out = []
            for pid in roster:
                inj = injuries.get(pid)
                recent = bool(set(pl_team.loc[pl_team["player_id"] == pid, "game_id"]) & last3_ids)
                if inj and inj["out"] and avg_min.get(pid, 0) >= 24 and recent:
                    key_out.append(latest.loc[pid, "player"])
            gctx["bajas"][tid] = [latest.loc[p, "player"] for p in roster
                                  if injuries.get(p, {}).get("out") and avg_min.get(p, 0) >= 12]
            gctx["dudosos"][tid] = [latest.loc[p, "player"] for p in roster
                                    if p in injuries and not injuries[p]["out"] and avg_min.get(p, 0) >= 12]

            for pid in roster:
                hist = played[played["player_id"] == pid]
                if len(hist) < fj["partidos_minimos"]:
                    continue
                l10 = hist.tail(10)
                if l10["min"].mean() < fj["minutos_minimos_l10"]:
                    continue
                inj = injuries.get(pid)
                if inj and inj["out"]:
                    continue
                if inj and fj.get("excluir_dudosos"):
                    continue
                # ¿jugó los últimos partidos de su equipo?
                pgames = set(hist["game_id"])
                missed = [gid for gid in last2_ids if gid not in pgames]
                if len(last2_ids) == 2 and len(missed) == 2 and not inj:
                    continue  # lleva 2 partidos sin jugar y no hay parte médico: muy dudoso

                flags = []
                if inj:
                    flags.append(f"Dudoso: {inj['status']}")
                if missed:
                    flags.append("No jugó el último partido")
                if b2b:
                    flags.append("2º partido seguido (back-to-back)")
                if abs(g.get("market_spread") or 0) >= 11:
                    flags.append("Posible paliza: menos minutos")
                if key_out:
                    flags.append("Sin " + ", ".join(key_out[:3]))

                mins = hist["min"].to_numpy()
                w = _weights(len(hist))
                proj_min = 0.6 * mins[-5:].mean() + 0.4 * mins[-10:].mean()
                if b2b:
                    proj_min *= 0.97
                if abs(g.get("market_spread") or 0) >= 11:
                    proj_min *= 0.96

                for stat in stats:
                    s = hist[stat].to_numpy(dtype=float)
                    rate = float((w * s).sum() / max((w * mins).sum(), 1e-6))
                    mean_w = float((w * s).sum() / w.sum())
                    var_w = float((w * (s - mean_w) ** 2).sum() / w.sum())
                    mu = rate * proj_min * opp_f.get(opp_id, {}).get(stat, 1.0)
                    disp = var_w / mean_w if mean_w > 0 else 1.0
                    var = max(disp * mu, mu * 1.05)

                    avg_s = float(s.mean())

                    def p_over(k):  # mezcla: partido normal / partido con pocos minutos (~40%)
                        return ((1 - q_low) * (1 - _nb_cdf(int(k) - 1, mu, var))
                                + q_low * (1 - _nb_cdf(int(k) - 1, 0.4 * mu, max(0.4 * var, 0.4 * mu * 1.05))))

                    def p_under(x):
                        return ((1 - q_low) * _nb_cdf(int(math.floor(x)), mu, var)
                                + q_low * _nb_cdf(int(math.floor(x)), 0.4 * mu, max(0.4 * var, 0.4 * mu * 1.05)))

                    def evaluate(hit_mask: np.ndarray, p_model: float, penalty: float = 0.0):
                        n10 = min(10, len(s))
                        h10 = int(hit_mask[-n10:].sum())
                        p_emp = float(((w * hit_mask).sum() + 1) / (w.sum() + 2))
                        return {
                            "h10": h10, "n10": n10, "r10": h10 / n10,
                            "hS": int(hit_mask.sum()), "nS": len(s), "rS": float(hit_mask.mean()),
                            "p_emp": p_emp, "p_model": p_model, "prob": 0.5 * p_emp + 0.5 * p_model - penalty,
                        }

                    def ok(r):
                        return (r["r10"] >= um["acierto_minimo_l10"] and r["rS"] >= um["acierto_minimo_temporada"]
                                and r["prob"] >= um["probabilidad_minima"])

                    candidates = []
                    for k in sorted(over_lines.get(stat, []), reverse=True):  # la más alta primero
                        if k < lr["over_min_sobre_media"] * avg_s:
                            break  # línea demasiado fácil: la casa no la paga
                        r = evaluate(s >= k, p_over(k))
                        if ok(r):
                            candidates.append(("over", k, f"{k}+", r))
                            break
                    if with_unders and avg_s >= lr["media_minima_under"].get(stat, 0):
                        for x in sorted(under_lines.get(stat, [])):  # la más baja primero
                            if x > lr["under_max_sobre_media"] * avg_s:
                                break
                            r = evaluate(s < x, p_under(x), lr.get("penalizacion_unders", 0.0))
                            if ok(r):
                                candidates.append(("under", x, f"Menos de {x}", r))
                                break

                    for direction, line, label, r in candidates:
                        last10 = s[-10:]
                        picks.append({
                            "game_id": g["game_id"], "player_id": pid, "player": latest.loc[pid, "player"],
                            "team": g[f"{side}"], "team_id": tid, "opp": g["away" if side == "home" else "home"],
                            "pos": latest.loc[pid, "pos"], "stat": stat, "stat_name": NOMBRES[stat],
                            "direction": direction, "line": line, "label": label,
                            "avg10": round(float(last10.mean()), 1), "avgS": round(float(s.mean()), 1),
                            "proj": round(mu, 1), "min10": round(float(mins[-10:].mean()), 1),
                            "last10": [int(v) for v in last10],
                            "last10_hit": [bool(v >= line) if direction == "over" else bool(v < line) for v in last10],
                            "flags": flags, **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()},
                        })
        context[g["game_id"]] = gctx

    # máximo 3 picks por jugador y N por partido (los de mayor probabilidad)
    picks.sort(key=lambda p: (-p["prob"], -p["r10"]))
    per_player: dict[str, int] = {}
    per_game: dict[str, int] = {}
    final = []
    for p in picks:
        if per_player.get(p["player_id"], 0) >= 3 or per_game.get(p["game_id"], 0) >= um["max_picks_por_partido"]:
            continue
        per_player[p["player_id"]] = per_player.get(p["player_id"], 0) + 1
        per_game[p["game_id"]] = per_game.get(p["game_id"], 0) + 1
        final.append(p)
    return final, context
