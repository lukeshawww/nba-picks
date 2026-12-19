"""Combinada del día con picks de nivel VALOR, con la justificación de cada selección.

Las cuotas se MULTIPLICAN (1,35 x 1,35 = 1,82), igual que las probabilidades
(0,75 x 0,75 = 0,56). Para llegar a la cuota objetivo (5 o más) se van añadiendo
selecciones de partidos distintos hasta que el producto de cuotas justas la supera.

Criterio de elección:
  1. Un pick por partido (partidos distintos ~ independientes). Si la jornada es corta y no
     llega a la cuota, se permite un 2º pick del mismo partido, del otro equipo.
  2. Sin avisos graves (dudoso, no jugó el último partido).
  3. Los más consistentes: min(acierto últimos 10, acierto temporada).
  4. Contexto del partido. En el backtest de esta temporada:
       - jugar en el equipo favorito sumó ~+1,6 puntos de acierto sobre lo previsto
         (el no favorito ~-0,4) -> pequeña ventaja al favorito;
       - partido igualado o desigual apenas cambió el acierto (76% en ambos casos), así que
         no se usa como filtro, solo se explica. Las palizas claras ya restan minutos en el modelo.
  5. A igualdad, mayor acuerdo entre el acierto histórico y el modelo.
"""
from __future__ import annotations

import math

from . import odds

AVISOS_GRAVES = ("Dudoso", "No jugó")


def _team_margin(p: dict, g: dict, info: dict | None) -> float | None:
    """Diferencia de puntos prevista a favor del equipo del jugador (positiva = favorito)."""
    if not info:
        return None
    m = info.get("margin")
    if m is None:
        return None
    return m if p["team_id"] == g.get("home_id") else -m


def _score(p: dict, g: dict, info: dict | None) -> float:
    s = min(p["r10"], p["rS"])
    tm = _team_margin(p, g, info)
    if tm is not None:
        s += 0.02 if tm > 0 else -0.01
        if tm <= -10:  # muy no favorito: riesgo de que el partido se rompa en su contra
            s -= 0.03
    if p.get("b2b"):
        s -= 0.01
    s -= 0.25 * abs(p["p_emp"] - p["p_model"])  # histórico y modelo deben coincidir
    if p.get("prob_mkt") is not None:  # mejor donde modelo y mercado coinciden
        s -= 0.5 * abs(p.get("prob_model", p["prob"]) - p["prob_mkt"])
    return s


def _pct(x: float) -> str:
    return f"{round(100 * x)}%"


def explain(p: dict, g: dict, info: dict | None, rc: float = 0.0) -> list[str]:
    """Razones en lenguaje natural para una selección."""
    stat = p["stat_name"].lower()
    line = p["line"]
    games = p.get("last10_games", [])
    r = []

    # 1. racha
    r.append(f"Ha llegado a {line} o más en {p['h10']} de sus últimos {p['n10']} partidos "
             f"y en {p['hS']} de {p['nS']} esta temporada.")
    misses = [x for x in games if x["v"] < line]
    if not misses:
        r.append("No ha fallado esta línea en ninguno de sus últimos 10 partidos.")
    else:
        txt = ", ".join(f"{x['v']} {'en casa ante' if x['home'] else 'en'} {x['opp']} ({x['date']}, {x['min']} min)"
                        for x in misses[-2:])
        r.append(f"Fallo{'s' if len(misses) > 1 else ''} reciente{'s' if len(misses) > 1 else ''}: {txt}.")

    # 2. colchón respecto a la línea
    media = f"Media en {stat}: {p['avg5']} en los últimos 5, {p['avg10']} en los últimos 10 y {p['avgS']} en la temporada."
    if p["avg10"] >= line:
        media += f" La línea ({line}+) queda {p['avg10'] - line:.1f} por debajo de su media reciente."
    if p["avg5"] < line:
        media += f" Ojo: en los últimos 5 está por debajo de la línea; tendencia a la baja."
    elif p["avg5"] < 0.85 * p["avg10"]:
        media += " Tendencia algo a la baja en los últimos 5."
    elif p["avg5"] > 1.15 * p["avg10"]:
        media += " En racha al alza en los últimos 5."
    r.append(media)

    # 3. minutos
    if p["stat"].endswith("1Q"):
        r.append(f"Titular en el {_pct(p.get('starter_share', 1))} de sus últimos 10 partidos: juega el 1er cuarto completo o casi.")
    else:
        r.append(f"Minutos: {p['min5']:.0f} de media en los últimos 5; el modelo prevé {p.get('proj_min', p['min10']):.0f} esta noche.")

    # 4. rival
    of = p.get("opp_factor", 1.0)
    ef = of ** 2 - 1  # el factor guardado es la raíz del efecto bruto
    if ef >= 0.04:
        r.append(f"{p['opp']} concede un {_pct(ef)} más de {stat} que la media de la liga: rival favorable.")
    elif ef <= -0.04:
        r.append(f"{p['opp']} concede un {_pct(-ef)} menos de {stat} que la media: rival exigente, ya descontado en la probabilidad.")
    else:
        r.append(f"{p['opp']} concede {stat} en la media de la liga: rival neutro.")

    # 5. contexto del partido
    tm = _team_margin(p, g, info)
    if tm is not None:
        team = p["team"]
        if abs(tm) < 4:
            ctx = f"Partido previsto igualado ({team} {tm:+.1f}): no se espera que los titulares descansen al final."
        elif tm > 0:
            ctx = f"{team} es favorito por ~{tm:.0f} puntos."
            if tm >= 10:
                ctx += " Si el partido se rompe pronto puede jugar menos minutos (ya descontado en el modelo)."
        else:
            ctx = f"{team} parte como no favorito por ~{-tm:.0f} puntos."
            if tm <= -10:
                ctx += " Riesgo de que el partido se rompa en su contra."
        total = info.get("total") if info else None
        if total:
            if total >= 232:
                ctx += f" Ritmo alto: total previsto {total:.0f} puntos, más posesiones."
            elif total <= 216:
                ctx += f" Ritmo bajo: total previsto {total:.0f} puntos, menos posesiones."
        r.append(ctx)

    # 6. descanso y bajas
    if p.get("b2b"):
        r.append("Juega el segundo de dos días seguidos: el modelo le resta un 3% de minutos.")
    vu = p.get("vuelve")
    if vu:
        r.append(f"Vuelve {', '.join(vu['quien'])}: con él promedia {vu['media_con']} {stat} ({vu['min_con']:.0f} min, "
                 f"{vu['n_con']} partidos) y cumple la línea el {_pct(vu['cumple_con'])}; sin él, {vu['media_sin']}.")
    si = p.get("sin_compa")
    if si:
        r.append(f"Sin {', '.join(si['quien'])} esta noche: en los {si['n_sin']} partidos sin ellos promedia "
                 f"{si['media_sin']} {stat} ({si['min_sin']:.0f} min), frente a {si['media_con']} con ellos "
                 f"({si['n_con']} partidos). El modelo lo tiene en cuenta.")
    if p.get("key_out"):
        r.append(f"Baja en su equipo de {', '.join(p['key_out'][:2])}: más protagonismo para él.")

    if p.get("odds_mkt"):
        ev = p["prob"] * p["odds_mkt"] - 1
        r.append(f"Probabilidad estimada {_pct(p['prob'])}: cuota justa {1 / p['prob']:.2f}. DraftKings la paga a "
                 f"{p['odds_mkt']:.2f}{' (interpolada)' if p.get('odds_src') == 'interpolada' else ''}: "
                 + ("tiene valor." if ev >= 0 else f"el mercado la ve algo más difícil ({ev:+.0%})."))
    else:
        r.append(f"Probabilidad estimada {_pct(p['prob'])}: cuota justa {1 / p['prob']:.2f} "
                 f"(sin cuota de DraftKings; estimada en ~{odds.book(p['prob'], rc):.2f}).")
    return r


def build(player_picks: list[dict], slate: list[dict], cfg: dict, game_info: dict | None = None) -> dict | None:
    cc = cfg.get("combinada", {})
    if not cc.get("activa", True):
        return None
    game_info = game_info or {}
    objetivo = cc.get("cuota_objetivo", 5.0)  # cuota total estimada en bet365
    rc = odds.recorte(cfg)
    max_legs = cc.get("max_selecciones", 8)
    min_legs = cc.get("min_selecciones", 3)
    abiertos = {g["game_id"] for g in slate if g.get("status", "STATUS_SCHEDULED") == "STATUS_SCHEDULED"}
    by_id = {g["game_id"]: g for g in slate}

    cands = [p for p in player_picks if p.get("tier") == "valor" and p["game_id"] in abiertos
             and not any(f.startswith(AVISOS_GRAVES) for f in p.get("flags", []))
             and not p.get("companeros_duda")
             and not (p.get("vuelve") and p["vuelve"].get("cumple_con", 0) < cc.get("cumple_minimo_con_vuelta", 0.8))]
    cands.sort(key=lambda p: _score(p, by_id[p["game_id"]], game_info.get(p["game_id"])), reverse=True)

    legs, players_used = [], set()
    teams_used: dict[str, set] = {}  # game_id -> equipos ya usados
    cuota = 1.0

    def done():
        return (cuota >= objetivo and len(legs) >= min_legs) or len(legs) >= max_legs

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
            cuota *= p.get("odds_book") or odds.book(p["prob"], rc)
        if done():
            break

    if len(legs) < min_legs:
        return None
    if cuota < cc.get("cuota_minima", 0):
        # jornada corta: en cada hueco (partido + equipo) se cambia la selección por la mejor pagada
        # entre las 3 más consistentes de ese equipo, por si así se llega a la cuota mínima
        def leg_odds(p):
            return p.get("odds_book") or odds.book(p["prob"], rc)
        swapped = []
        for leg in legs:
            same = [p for p in cands if p["game_id"] == leg["game_id"] and p["team_id"] == leg["team_id"]][:3]
            swapped.append(max(same, key=leg_odds))
        if len({p["player_id"] for p in swapped}) == len(swapped):
            legs = swapped
            cuota = math.prod(leg_odds(p) for p in legs)
        if cuota < cc.get("cuota_minima", 0):
            return None  # ni así se llega a una cuota razonable: ese día no hay combinada
    prob = math.prod(p["prob"] for p in legs)
    out_legs = []
    for p in sorted(legs, key=lambda x: by_id.get(x["game_id"], {}).get("start_utc", "")):
        g = by_id.get(p["game_id"], {})
        info = game_info.get(p["game_id"])
        tm = _team_margin(p, g, info)
        out_legs.append({**p, "start_local": g.get("start_local", ""), "matchup": g.get("matchup", p.get("matchup", "")),
                         "team_margin": tm, "razones": explain(p, g, info, rc)})
    cuota_casa = math.prod(p.get("odds_book") or odds.book(p["prob"], rc) for p in legs)
    return {
        "legs": out_legs, "prob": prob, "cuota_justa": 1 / prob, "cuota_casa": cuota_casa,
        "alcanza_objetivo": cuota_casa >= objetivo, "objetivo": objetivo,
    }
