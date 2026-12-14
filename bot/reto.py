"""Reto de 5 € a 1.000 €: un solo pick al día de cuota ~1,5, reinvirtiendo lo ganado.

- Cada día se elige UN pick con cuota entre cuota_min y cuota_max (~1,5): el más fiable de ese
  rango (cuota real de DraftKings, modelo y mercado de acuerdo, sin avisos de lesión).
- Se apuesta todo el saldo hasta llegar a `apostar_todo_hasta`; a partir de ahí solo un
  `porcentaje_despues` del saldo y el resto se aparta (asegurado).
- Si se pierde, el intento termina y al día siguiente empieza otro con el capital inicial.
- Si el jugador no juega (apuesta nula), se devuelve lo apostado.

El registro se recalcula entero cada vez desde los picks guardados (data/picks/*.json), así que
no puede descuadrarse.
"""
from __future__ import annotations

import json
import math

import pandas as pd

from .props import COMBOS
from .tracker import PICKS_DIR

AVISOS_GRAVES = ("Dudoso", "No jugó")


def pick(player_picks: list[dict], game_picks: list[dict], slate: list[dict], cfg: dict) -> dict | None:
    rc = cfg.get("reto", {})
    if not rc.get("activo", True):
        return None
    lo, hi, target = rc.get("cuota_min", 1.40), rc.get("cuota_max", 1.60), rc.get("cuota_objetivo", 1.50)
    max_hcp = rc.get("max_handicap", 9.5)
    # sin partidos con pinta de paliza: el favorito descansa a sus titulares en el último cuarto
    abiertos = {g["game_id"] for g in slate if g.get("status", "STATUS_SCHEDULED") == "STATUS_SCHEDULED"
                and abs(g.get("market_spread") or 0) <= max_hcp}
    by_id = {g["game_id"]: g for g in slate}
    cands = []
    for p in player_picks:
        # solo picks con cuota real de DraftKings; se compara con lo que pagaría bet365
        o = p.get("odds_book") if p.get("odds_mkt") else None
        if not o or not (lo <= o <= hi) or p["game_id"] not in abiertos:
            continue
        if any(f.startswith(AVISOS_GRAVES) for f in p.get("flags", [])):
            continue
        if p.get("companeros_duda"):
            continue  # un compañero clave en duda cambia minutos y papel: demasiada incertidumbre
        dis = abs(p.get("prob_model", p["prob"]) - (p.get("prob_mkt") or p["prob"]))
        l5 = [v >= p["line"] for v in p.get("last10", [])[-5:]]
        forma = sum(l5) / len(l5) if l5 else 0.5  # forma reciente: que venga cumpliéndolo
        score = (p["prob"] - 0.5 * dis - 0.3 * abs(o - target) + 0.02 * min(p["r10"], p["rS"])
                 + 0.05 * forma)
        cands.append((score, {"tipo": "jugador", "game_id": p["game_id"], "player_id": p["player_id"],
                              "player": p["player"], "team": p["team"], "stat": p["stat"], "line": p["line"],
                              "label": f"{p['player']} {p['label']} {p['stat_name'].lower()}",
                              "cuota": o, "cuota_dk": p["odds_mkt"], "prob": p["prob"], "matchup": p.get("matchup", ""),
                              "h10": p["h10"], "n10": p["n10"], "hS": p["hS"], "nS": p["nS"],
                              "prob_model": p.get("prob_model"), "prob_mkt": p.get("prob_mkt")}))
    for gp in game_picks:
        o = gp.get("odds_book")
        if gp.get("market") != "ganador" or not o or not (lo <= o <= hi) or gp["game_id"] not in abiertos:
            continue
        if by_id.get(gp["game_id"], {}).get("dudas_clave"):
            continue  # titulares en duda en el partido (p. ej. Wembanyama): el ganador es una lotería
        score = gp["prob"] - 0.3 * abs(o - target)
        cands.append((score, {"tipo": "partido", "game_id": gp["game_id"], "team_id": gp["team_id"],
                              "label": f"{gp['label']} ({gp['matchup']})", "cuota": o, "cuota_dk": gp.get("odds"),
                              "prob": gp["prob"],
                              "matchup": gp["matchup"]}))
    if not cands:
        return None
    best = max(cands, key=lambda x: x[0])[1]
    best["start_local"] = by_id.get(best["game_id"], {}).get("start_local", "")
    return best


def _resultado(rp: dict, pidx: pd.DataFrame, gidx: pd.DataFrame) -> str | None:
    """'gana' | 'pierde' | 'nula' | None (aún sin resultado)."""
    if rp["tipo"] == "jugador":
        key = (rp["game_id"], rp["player_id"])
        if rp["game_id"] not in gidx.index:
            return None
        if key not in pidx.index:
            return "nula"
        row = pidx.loc[key]
        if isinstance(row, pd.DataFrame):
            row = row.iloc[0]
        if int(row["dnp"]) == 1 or pd.isna(row[rp["stat"]]):
            return "nula"
        return "gana" if float(row[rp["stat"]]) >= rp["line"] else "pierde"
    if rp["game_id"] not in gidx.index:
        return None
    r = gidx.loc[rp["game_id"]]
    winner = r["home_id"] if r["home_pts"] > r["away_pts"] else r["away_id"]
    return "gana" if winner == rp["team_id"] else "pierde"


def ledger(players: pd.DataFrame, games: pd.DataFrame, today: str, cfg: dict) -> dict:
    rc = cfg.get("reto", {})
    cap0 = float(rc.get("capital_inicial", 5))
    goal = float(rc.get("objetivo", 1000))
    todo_hasta = float(rc.get("apostar_todo_hasta", 100))
    pct = float(rc.get("porcentaje_despues", 0.5))
    inicio = rc.get("inicio", "2000-01-01")

    pl = players.copy()
    for c, parts in COMBOS.items():
        pl[c] = pl[parts].sum(axis=1)
    pidx = pl.set_index(["game_id", "player_id"])
    gidx = games.set_index("game_id")

    # datos reales que apuntas tú (data/reto_real.json): mandan sobre cualquier estimación
    #   {"AAAA-MM-DD": {"cuota": 1.47, "saldo_tras": 10.80, "nota": "..."}}
    real_f = PICKS_DIR.parent / "reto_real.json"
    reales = json.loads(real_f.read_text()) if real_f.exists() else {}

    saldo, aportado, intento, racha = cap0, cap0, 1, 0
    filas, mejor_racha, max_saldo = [], 0, cap0
    pendiente = None
    descanso = None
    for f in sorted(PICKS_DIR.glob("*.json")) if PICKS_DIR.exists() else []:
        day = f.stem
        if day < inicio:
            continue
        rp = json.loads(f.read_text()).get("reto")
        if not rp:
            continue
        if "cuota_dk" not in rp:  # picks antiguos guardaban la cuota de DraftKings: se pasa a bet365
            from .odds import bet365
            rp = {**rp, "cuota_dk": rp["cuota"], "cuota": bet365(rp["cuota"], cfg)}
        real = reales.get(day, {})
        if real.get("sin_apuesta"):  # ese día no se apostó (o no había un pick fiable)
            if day >= today:
                descanso = {"date": day, "nota": real.get("nota", "Hoy no se apuesta")}
            continue
        if real.get("cuota"):
            rp = {**rp, "cuota": float(real["cuota"])}
        if real.get("pick"):  # cambiaste la selección principal del día
            rp = {**rp, "tipo": "jugador", **real["pick"]}
        if real.get("label"):
            rp = {**rp, "label": real["label"]}
        stake = saldo if saldo < todo_hasta else round(saldo * pct, 2)
        if real.get("apuesta") is not None:  # cantidad que decidiste apostar tú
            stake = min(float(real["apuesta"]), saldo)
        res = _resultado(rp, pidx, gidx) if day < today else None
        # selecciones extra que añadiste tú (p. ej. una doble): hay que acertarlas todas
        for extra in real.get("extra", []):
            if res is None:
                break
            rx = _resultado({"tipo": "jugador", **extra}, pidx, gidx)
            if rx is None:
                res = None
            elif rx == "pierde":
                res = "pierde"
            # una extra nula no cambia el resultado (bet365 la anula y baja la cuota: apúntala en "cuota")
        # selecciones que el bot no puede comprobar (p. ej. fútbol): las confirmas tú con "resultado"
        for m in real.get("manual", []):
            if res is None:
                break
            if m.get("resultado") is None:
                res = None  # pendiente hasta que confirmes el resultado
            elif m["resultado"] == "pierde":
                res = "pierde"
        if res is None:
            pendiente = {**rp, "date": day, "apuesta": round(stake, 2), "saldo": round(saldo, 2),
                         "si_gana": round(saldo - stake + stake * rp["cuota"], 2), "intento": intento}
            break
        antes = saldo
        if res == "gana":
            saldo = saldo - stake + stake * rp["cuota"]
            racha += 1
        elif res == "pierde":
            saldo -= stake
            racha = 0
        if real.get("saldo_tras") is not None:
            saldo = float(real["saldo_tras"])
        filas.append({"date": day, "intento": intento, "pick": rp["label"], "cuota": rp["cuota"],
                      "saldo_antes": round(antes, 2), "apuesta": round(stake, 2), "resultado": res,
                      "saldo": round(saldo, 2), "real": bool(real), "nota": real.get("nota", "")})
        mejor_racha = max(mejor_racha, racha)
        max_saldo = max(max_saldo, saldo)
        if saldo >= goal:
            filas[-1]["resultado"] = "gana · ¡objetivo!"
        if saldo < 1.0:  # reto perdido: se empieza otro intento con el capital inicial
            intento += 1
            saldo = cap0
            aportado += cap0
            racha = 0
    # pasos que faltan hasta el objetivo a la cuota objetivo
    q = float(rc.get("cuota_objetivo", 1.5))
    pasos, s, plan = 0, saldo, []
    while s < goal and pasos < 60:
        st = s if s < todo_hasta else s * pct
        s = s - st + st * q
        pasos += 1
        plan.append({"paso": pasos, "apuesta": round(st, 2), "saldo": round(s, 2)})
    return {"capital_inicial": cap0, "objetivo": goal, "saldo": round(saldo, 2), "intento": intento,
            "racha": racha, "mejor_racha": mejor_racha, "aportado": round(aportado, 2),
            "max_saldo": round(max_saldo, 2), "filas": filas[::-1], "pendiente": pendiente,
            "pasos_restantes": pasos, "plan": plan, "descanso": descanso, "todo_hasta": todo_hasta, "pct": pct, "cuota_objetivo": q,
            # progreso en escala logarítmica: cada acierto a 1,5 avanza lo mismo
            "progreso": min(1.0, max(0.0, math.log(max(saldo, 0.01) / cap0) / math.log(goal / cap0)))}
