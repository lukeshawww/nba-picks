"""Análisis de props de jugador (puntos, rebotes, asistencias, triples, combinados...).

Para cada jugador que juega esta noche y cada estadística:
  1. Cuenta en cuántos de los últimos 10 partidos (y de la temporada) se habría cumplido cada línea.
  2. Calcula una probabilidad corregida, porque un 9/10 en bruto no significa un 90% real:
       - acierto ponderado (los partidos recientes pesan más) con suavizado bayesiano
       - modelo binomial negativo: ritmo por minuto x minutos previstos x rival
         (también tiene en cuenta los partidos seguidos, back-to-back)
  3. Tres niveles, siempre sobre los hitos "X o más" que ofrece bet365 (ver config.toml):
       - SEGURO / "bajos" (~90%): el hito más exigente que siga pasando los umbrales.
       - VALOR (cuota ~1,35-1,50): el hito con probabilidad más cercana al objetivo (~74%).
       - ALTO (cuota ~1,70-2,50): el hito con probabilidad más cercana al ~50%.
  Puntos en el 1er cuarto (PTS1Q): solo titulares; el modelo usa la media por partido
  (no el ritmo por minuto, porque los minutos del 1er cuarto apenas cambian).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from . import calibration, market as market_mod, odds

COMBOS = {"PRA": ["PTS", "REB", "AST"], "PR": ["PTS", "REB"], "PA": ["PTS", "AST"], "RA": ["REB", "AST"]}
BASE_STATS = ["PTS", "REB", "AST", "STL", "BLK", "3PM"]
Q1_STATS = ["PTS1Q", "REB1Q", "AST1Q"]

NOMBRES = {
    "PTS": "Puntos", "REB": "Rebotes", "AST": "Asistencias", "3PM": "Triples", "STL": "Robos",
    "BLK": "Tapones", "PRA": "Pts+Reb+Ast", "PR": "Pts+Reb", "PA": "Pts+Ast", "RA": "Reb+Ast",
    "PTS1Q": "Puntos 1er cuarto", "REB1Q": "Rebotes 1er cuarto", "AST1Q": "Asistencias 1er cuarto",
}

HALF_LIFE = 12  # partidos: a los 12 partidos de antigüedad un partido pesa la mitad


# ---------- distribuciones ----------
_LGF = np.array([math.lgamma(k + 1) for k in range(301)])  # log(k!)


def _nb_cdf_arr(mu: float, var: float, kmax: int = 300) -> np.ndarray:
    """Vector con P(X <= k) para k = 0..kmax (binomial negativa; Poisson si var<=mu)."""
    mu = max(mu, 1e-6)
    k = np.arange(kmax + 1)
    if var <= mu * 1.0001:
        logp = -mu + k * math.log(mu) - _LGF[: kmax + 1]
    else:
        r = mu * mu / (var - mu)
        p = r / (r + mu)
        lg = np.array([math.lgamma(i + r) for i in range(kmax + 1)])
        logp = lg - _LGF[: kmax + 1] - math.lgamma(r) + r * math.log(p) + k * math.log(1 - p)
    return np.minimum(np.cumsum(np.exp(logp)), 1.0)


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
            today: str, played_yesterday: set[str] | None = None,
            collect: list | None = None, market: dict | None = None) -> tuple[list[dict], dict[str, dict]]:
    """collect: si se pasa una lista, se añaden TODAS las líneas evaluadas (para calibrar)."""
    cal = calibration.load()
    fj, um, lr = cfg["filtros_jugadores"], cfg["umbrales"], cfg["lineas_realistas"]
    use_mkt = cfg.get("mercado_props", {}).get("usar", True)
    band_tiers = [("valor", cfg.get("valor", {"activo": False})), ("alto", cfg.get("altos", {"activo": False}))]
    min_starter_1q = cfg["mercados"].get("titular_minimo_1q", 0.7)
    rc = odds.recorte(cfg)
    bands = {name: odds.band(tc, rc) for name, tc in band_tiers if tc.get("activo", True)}
    q_low = lr.get("riesgo_pocos_minutos", 0.05)
    stats = [s for s in cfg["mercados"]["activos"] if s in BASE_STATS or s in COMBOS
             or (s in Q1_STATS and s in players.columns)]
    over_lines, under_lines = cfg["lineas_over"], cfg["lineas_under"]
    with_unders = cfg["mercados"].get("incluir_unders", True)

    season = games["season"].max()
    season_games = set(games.loc[games["season"] == season, "game_id"])
    df = players[players["game_id"].isin(season_games)].copy()
    df = add_combos(df).sort_values(["date", "game_id"])
    played = df[df["dnp"] == 0]
    opp_f = opponent_factors(played, BASE_STATS + list(COMBOS) + [q for q in Q1_STATS if q in played.columns])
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
            # compañeros importantes que NO juegan esta noche (de baja larga o nueva): para cada jugador
            # se mira qué hace en los partidos en los que esos compañeros no jugaron
            avg_min_season = pl_team.groupby("player_id")["min"].mean()
            out_mates = [p for p in roster if injuries.get(p, {}).get("out") and avg_min_season.get(p, 0) >= 22]
            mate_games = {m: set(pl_team.loc[pl_team["player_id"] == m, "game_id"]) for m in out_mates}
            gctx["bajas"][tid] = [latest.loc[p, "player"] for p in roster
                                  if injuries.get(p, {}).get("out") and avg_min.get(p, 0) >= 12]
            gctx["dudosos"][tid] = [latest.loc[p, "player"] for p in roster
                                    if p in injuries and not injuries[p]["out"] and avg_min.get(p, 0) >= 12]
            # dudosos importantes (titulares): si juegan o no cambia el partido y el papel de los demás
            dudas_clave = {p: latest.loc[p, "player"] for p in roster
                           if p in injuries and not injuries[p]["out"] and avg_min.get(p, 0) >= 25}
            gctx.setdefault("dudosos_clave", {})[tid] = list(dudas_clave.values())
            # compañeros importantes que VUELVEN esta noche tras perderse partidos recientes
            # (p. ej. Hartenstein): los números recientes de los demás están inflados por su ausencia
            last3_team = {x[1] for x in tgames[-3:]}
            played_by = {m: set(pl_team.loc[pl_team["player_id"] == m, "game_id"]) for m in roster}
            vuelven = [m for m in roster if not injuries.get(m, {}).get("out") and avg_min_season.get(m, 0) >= 20
                       and len(played_by[m]) >= 5 and (last3_team - played_by[m])]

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
                if last2_ids and last2_ids[-1] not in pgames:  # solo si faltó al ÚLTIMO (no al penúltimo)
                    flags.append("No jugó el último partido")
                if b2b:
                    flags.append("2º partido seguido (back-to-back)")
                if abs(g.get("market_spread") or 0) >= 11:
                    flags.append("Posible paliza: menos minutos")
                if key_out:
                    flags.append("Sin " + ", ".join(key_out[:3]))
                companeros_duda = [n for q, n in dudas_clave.items() if q != pid]
                if companeros_duda:
                    flags.append("Compañero clave en duda: " + ", ".join(companeros_duda[:3]))

                mins = hist["min"].to_numpy()
                w = _weights(len(hist))
                proj_min = 0.6 * mins[-5:].mean() + 0.4 * mins[-10:].mean()
                if b2b:
                    proj_min *= 0.97
                # posible paliza: los titulares juegan menos cuanto mayor es el hándicap
                # (p. ej. Jokic esta temporada: 38,8 min y 30+ pts+ast en el 89% de partidos ajustados;
                # 35,6 min y solo el 55% en los decididos por 10-20 puntos)
                spread = abs(g.get("market_spread") or 0)
                if spread > 6:
                    proj_min *= max(0.88, 1 - 0.007 * (spread - 6))

                base_min = 0.6 * mins[-5:].mean() + 0.4 * mins[-10:].mean()
                ctx_mult = proj_min / base_min if base_min else 1.0  # back-to-back / paliza
                # partidos de este jugador SIN los compañeros que hoy no juegan
                wo_ids = {gid for gid in pgames if all(gid not in mate_games[m] for m in out_mates)}
                n_min_sin = fj.get("partidos_minimos_sin", 6)
                usar_sin = (fj.get("ajuste_sin_companeros", True) and bool(out_mates)
                            and len(wo_ids) >= n_min_sin and len(pgames - wo_ids) >= n_min_sin)
                sin_nombres = [latest.loc[m, "player"] for m in out_mates]
                # partidos de este jugador CON los compañeros que vuelven (lo que se espera esta noche)
                vuelven_p = [m for m in vuelven if m != pid]
                con_ids = {gid for gid in pgames if all(gid in played_by[m] for m in vuelven_p)}
                ult3_jugador = set(hist["game_id"].tail(3))
                usar_vuelta = (fj.get("ajuste_vuelta_companeros", True) and bool(vuelven_p)
                               and len(con_ids) >= 5 and bool(ult3_jugador - con_ids))
                vuelta_nombres = [latest.loc[m, "player"] for m in vuelven_p]
                if usar_vuelta:
                    flags.append("Vuelve " + ", ".join(vuelta_nombres[:2]) + ": sus últimos partidos fueron sin él")

                starter_share = float(hist["starter"].tail(10).mean())
                for stat in stats:
                    if stat in Q1_STATS and starter_share < min_starter_1q:
                        continue  # el 1er cuarto solo tiene sentido para titulares
                    hs = hist[hist[stat].notna()]
                    if len(hs) < fj["partidos_minimos"]:
                        continue
                    s = hs[stat].to_numpy(dtype=float)
                    w = _weights(len(hs))
                    smins = hs["min"].to_numpy(dtype=float)
                    mean_w = float((w * s).sum() / w.sum())
                    var_w = float((w * (s - mean_w) ** 2).sum() / w.sum())
                    if stat in Q1_STATS:
                        mu = mean_w * opp_f.get(opp_id, {}).get(stat, 1.0)
                    else:
                        rate = float((w * s).sum() / max((w * smins).sum(), 1e-6))
                        mu = rate * proj_min * opp_f.get(opp_id, {}).get(stat, 1.0)
                    sin_info = None
                    if usar_sin:
                        hw = hs[hs["game_id"].isin(wo_ids)]
                        hc = hs[~hs["game_id"].isin(wo_ids)]
                        if len(hw) >= n_min_sin and len(hc) >= n_min_sin:
                            if stat in Q1_STATS:
                                mu_wo = float(hw[stat].mean()) * opp_f.get(opp_id, {}).get(stat, 1.0)
                            else:
                                rate_wo = float(hw[stat].sum() / max(hw["min"].sum(), 1e-6))
                                mu_wo = rate_wo * float(hw["min"].mean()) * ctx_mult * opp_f.get(opp_id, {}).get(stat, 1.0)
                            k = fj.get("peso_sin_k", 20)
                            peso = len(hw) / (len(hw) + k)  # más partidos sin ellos -> más peso
                            mu = (1 - peso) * mu + peso * mu_wo
                            sin_info = {"quien": sin_nombres[:3], "n_sin": len(hw), "media_sin": round(float(hw[stat].mean()), 1),
                                        "n_con": len(hc), "media_con": round(float(hc[stat].mean()), 1),
                                        "min_sin": round(float(hw["min"].mean()), 1), "min_con": round(float(hc["min"].mean()), 1)}
                    vuelta_info, hcon = None, None
                    if usar_vuelta:
                        hcon = hs[hs["game_id"].isin(con_ids)]
                        hsin = hs[~hs["game_id"].isin(con_ids)]
                        if len(hcon) >= 5 and len(hsin) >= 1:
                            if stat in Q1_STATS:
                                mu_con = float(hcon[stat].mean()) * opp_f.get(opp_id, {}).get(stat, 1.0)
                            else:
                                rate_con = float(hcon[stat].sum() / max(hcon["min"].sum(), 1e-6))
                                mu_con = rate_con * float(hcon["min"].mean()) * ctx_mult * opp_f.get(opp_id, {}).get(stat, 1.0)
                            # validado con la temporada: corregir la media con tan pocos partidos empeora el modelo,
                            # así que por defecto no se toca (peso 0); se usa para avisar y filtrar reto/combinada
                            pv = fj.get("peso_vuelta", 0.0)
                            mu = (1 - pv) * mu + pv * mu_con
                            vuelta_info = {"quien": vuelta_nombres[:2], "n_con": len(hcon), "media_con": round(float(hcon[stat].mean()), 1),
                                           "n_sin": len(hsin), "media_sin": round(float(hsin[stat].mean()), 1),
                                           "min_con": round(float(hcon["min"].mean()), 1), "min_sin": round(float(hsin["min"].mean()), 1)}
                    disp = var_w / mean_w if mean_w > 0 else 1.0
                    var = max(disp * mu, mu * 1.05)
                    avg_s = float(s.mean())
                    # mezcla: partido normal / partido con pocos minutos (~40% de lo habitual)
                    cdf_n = _nb_cdf_arr(mu, var)
                    cdf_l = _nb_cdf_arr(0.4 * mu, max(0.4 * var, 0.42 * mu))

                    def cdf(k):
                        k = int(k)
                        if k < 0:
                            return 0.0
                        if k >= len(cdf_n):
                            return 1.0
                        return float((1 - q_low) * cdf_n[k] + q_low * cdf_l[k])

                    def evaluate(hit_mask: np.ndarray, p_model: float, penalty: float = 0.0):
                        n10 = min(10, len(s))
                        h10 = int(hit_mask[-n10:].sum())
                        p_emp = float(((w * hit_mask).sum() + 1) / (w.sum() + 2))
                        r = {
                            "h10": h10, "n10": n10, "r10": h10 / n10,
                            "hS": int(hit_mask.sum()), "nS": len(s), "rS": float(hit_mask.mean()),
                            "p_emp": p_emp, "p_model": p_model,
                        }
                        # probabilidad final: calibración aprendida de los resultados reales si existe;
                        # si no, media simple de histórico y modelo
                        r["prob"] = (calibration.apply(cal, r, stat) if cal else 0.5 * p_emp + 0.5 * p_model) - penalty
                        return r

                    def ev_over(k):
                        r = evaluate(s >= k, 1 - cdf(k - 1))
                        # con cuota de DraftKings, la probabilidad final mezcla modelo y mercado
                        mp = market_mod.price(market, pid, stat, k) if market else None
                        if mp and use_mkt:
                            pm = r["prob"]
                            r = dict(r, prob_model=pm, prob=market_mod.blend(pm, 1 / mp[0], cfg),
                                     prob_mkt=market_mod.fair(1 / mp[0], cfg),
                                     desacuerdo=pm - market_mod.fair(1 / mp[0], cfg))
                        return r

                    def ev_under(x):
                        return evaluate(s < x, cdf(math.floor(x)), lr.get("penalizacion_unders", 0.0))

                    under_ok = with_unders and avg_s >= lr["media_minima_under"].get(stat, 0)
                    candidates = []
                    if collect is not None:
                        for k in over_lines.get(stat, []):
                            collect.append({"game_id": g["game_id"], "player_id": pid, "stat": stat, "line": k,
                                            "vuelve": vuelta_nombres if vuelta_info else [],
                                            "cumple_con": (float((hcon[stat] >= k).mean()) if vuelta_info else None),
                                            "avg": avg_s, **ev_over(k)})

                    # --- nivel SEGURO (~90%): la línea más exigente que pasa los umbrales ---
                    def ok(r):
                        return (r["r10"] >= um["acierto_minimo_l10"] and r["rS"] >= um["acierto_minimo_temporada"]
                                and r["prob"] >= um["probabilidad_minima"])

                    for k in sorted(over_lines.get(stat, []), reverse=True):  # la más alta primero
                        if k < lr["over_min_sobre_media"] * avg_s:
                            break  # línea demasiado fácil: la casa no la paga
                        r = ev_over(k)
                        if ok(r):
                            candidates.append(("seguro", "over", k, f"{k}+", r))
                            break
                    if under_ok:
                        for x in sorted(under_lines.get(stat, [])):  # la más baja primero
                            if x > lr["under_max_sobre_media"] * avg_s:
                                break
                            r = ev_under(x)
                            if ok(r):
                                candidates.append(("seguro", "under", x, f"Menos de {x}", r))
                                break

                    # --- niveles VALOR y ALTO: el hito con probabilidad más cercana al objetivo ---
                    for tier_name, tc in band_tiers:
                        if not tc.get("activo", True):
                            continue
                        best = None
                        opts = [("over", k, f"{k}+", ev_over(k)) for k in over_lines.get(stat, [])]
                        if under_ok:
                            opts += [("under", x, f"Menos de {x}", ev_under(x)) for x in under_lines.get(stat, [])]
                        for direction, line, label, r in opts:
                            if direction == "over" and not cal:  # corrección manual solo sin calibración
                                r = dict(r, prob=r["prob"] - tc.get("ajuste_over", 0.0))
                            # cuota de referencia: la real de DraftKings si existe; si no, la estimada
                            mp = market_mod.price(market, pid, stat, line) if (market and direction == "over") else None
                            if mp:
                                book_o = odds.bet365(mp[0], cfg)  # lo que pagaría bet365
                                # si modelo y mercado discrepan mucho (en cualquier sentido), el pick es poco
                                # fiable: en los resultados reales esos casos fallaban bastante más
                                if abs(r.get("desacuerdo", 0.0)) > tc.get("max_desacuerdo_mercado", 1.0):
                                    continue
                                if not (tc["cuota_min"] <= book_o <= tc["cuota_max"]):
                                    continue
                                d = abs(book_o - tc["cuota_objetivo"]) / tc["cuota_objetivo"]
                            else:
                                pmin, pmax, ptarget = bands[tier_name]
                                if not (pmin <= r["prob"] <= pmax):
                                    continue
                                d = abs(r["prob"] - ptarget) / ptarget
                            if r["r10"] < tc["acierto_minimo_l10"] or r["rS"] < tc["acierto_minimo_temporada"]:
                                continue
                            # el historial debe contar lo mismo que la probabilidad: un 10/10 con el modelo
                            # en contra lo verá la casa como casi seguro y lo pagará ~1,05, no a la cuota buscada
                            md = tc.get("max_desacuerdo")
                            if md is not None and (abs(r["rS"] - r["prob"]) > md or abs(r["r10"] - r["prob"]) > md + 0.1):
                                continue
                            if best is None or d < best[0]:
                                best = (d, direction, line, label, r)
                        if best:
                            candidates.append((tier_name,) + best[1:])

                    tail = hs.tail(10)
                    last10_games = [{"date": f"{str(d)[8:10]}/{str(d)[5:7]}",
                                     "opp": o, "home": int(h), "min": int(round(m)), "v": int(v)}
                                    for d, o, h, m, v in zip(tail["date"], tail["opp"], tail["home"], tail["min"], tail[stat])]
                    for tier, direction, line, label, r in candidates:
                        last10 = s[-10:]
                        mp = market_mod.price(market, pid, stat, line) if (market and direction == "over") else None
                        picks.append({
                            "tier": tier,
                            "game_id": g["game_id"], "player_id": pid, "player": latest.loc[pid, "player"],
                            "team": g[f"{side}"], "team_id": tid, "opp": g["away" if side == "home" else "home"],
                            "pos": latest.loc[pid, "pos"], "stat": stat, "stat_name": NOMBRES[stat],
                            "direction": direction, "line": line, "label": label,
                            "avg10": round(float(last10.mean()), 1), "avgS": round(float(s.mean()), 1),
                            "proj": round(mu, 1), "min10": round(float(smins[-10:].mean()), 1),
                            "last10": [int(v) for v in last10],
                            "last10_hit": [bool(v >= line) if direction == "over" else bool(v < line) for v in last10],
                            "flags": flags, **{k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()},
                            # contexto para justificar el pick
                            "last10_games": last10_games,
                            "avg5": round(float(s[-5:].mean()), 1), "min5": round(float(smins[-5:].mean()), 1),
                            "proj_min": round(float(proj_min), 1),
                            "opp_factor": round(float(opp_f.get(opp_id, {}).get(stat, 1.0)), 3),
                            "b2b": bool(b2b), "key_out": list(key_out), "starter_share": round(starter_share, 2),
                            "sin_compa": sin_info, "companeros_duda": companeros_duda,
                            "vuelve": ({**vuelta_info, "cumple_con": round(float((hcon[stat] >= line).mean()), 3)}
                                       if vuelta_info else None),
                            # cuota real de mercado (DraftKings) o estimada
                            "odds_mkt": mp[0] if mp else None, "odds_src": mp[1] if mp else None,
                            "prob_model": round(r.get("prob_model", r["prob"]), 4),
                            "prob_mkt": round(r["prob_mkt"], 4) if "prob_mkt" in r else None,
                            "odds_book": odds.bet365(mp[0], cfg) if mp else round(odds.book(r["prob"], rc), 2),
                        })
        context[g["game_id"]] = gctx

    # límites por jugador y por partido, por separado en cada nivel
    final = []
    limits = {"seguro": (3, um["max_picks_por_partido"])}
    for tier_name, tc in band_tiers:
        limits[tier_name] = (tc.get("max_por_jugador", 2), tc.get("max_por_partido", 10))
    for tier, (max_pl, max_g) in limits.items():
        tp = [p for p in picks if p["tier"] == tier]
        if tier == "seguro":
            tp.sort(key=lambda p: (-p["prob"], -p["r10"]))
        else:  # los más consistentes primero (racha reciente y temporada)
            tp.sort(key=lambda p: (-min(p["r10"], p["rS"]), -p["prob"]))
        per_player: dict[str, int] = {}
        per_game: dict[str, int] = {}
        for p in tp:
            if per_player.get(p["player_id"], 0) >= max_pl or per_game.get(p["game_id"], 0) >= max_g:
                continue
            per_player[p["player_id"]] = per_player.get(p["player_id"], 0) + 1
            per_game[p["game_id"]] = per_game.get(p["game_id"], 0) + 1
            final.append(p)
    return final, context
