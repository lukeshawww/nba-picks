"""Guarda los picks de cada día y los corrige cuando ya hay resultados (historial de aciertos)."""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from .data import DATA
from .props import COMBOS

PICKS_DIR = DATA / "picks"
HISTORY = DATA / "history.csv"
HIST_COLS = ["date", "game_id", "partido", "tipo", "nivel", "mercado", "seleccion", "prob", "resultado", "real"]


def save_picks(day: str, payload: dict, started: set[str]) -> dict:
    """Guarda los picks del día partido a partido y devuelve la versión guardada.

    - Partidos que aún no han empezado: se actualizan (lesiones de última hora, etc.).
    - Partidos ya empezados: se mantienen los picks que se guardaron antes de empezar.
    - Combinada: se congela en cuanto empieza el partido de alguna de sus selecciones.
    Solo se escribe el archivo si algo ha cambiado (así no hay commits vacíos cada hora).
    """
    PICKS_DIR.mkdir(parents=True, exist_ok=True)
    path = PICKS_DIR / f"{day}.json"
    old = json.loads(path.read_text()) if path.exists() else None
    merged = dict(payload)
    if old:
        def mix(key):
            kept = [x for x in old.get(key, []) if x["game_id"] in started]
            kept_ids = {x["game_id"] for x in kept}
            return kept + [x for x in payload.get(key, []) if x["game_id"] not in kept_ids]
        merged["props"] = mix("props")
        merged["game_picks"] = mix("game_picks")
        ids = {g["game_id"] for g in old.get("games", [])} | {g["game_id"] for g in payload.get("games", [])}
        merged["games"] = [{"game_id": i} for i in sorted(ids)]
        if old.get("reto"):
            merged["reto"] = old["reto"]  # el pick del reto, como la combinada, no cambia una vez publicado
        oc = old.get("combinada")
        if oc and oc.get("legs"):
            # la combinada se fija la primera vez que se publica (es la apuesta del día de la banca y
            # la que puedes jugar tú); las actualizaciones posteriores ya no la cambian
            merged["combinada"] = {**oc, "bloqueada": True}

    def body(d):
        return json.dumps({k: v for k, v in (d or {}).items() if k != "generated"}, sort_keys=True, ensure_ascii=False)

    if body(merged) != body(old):
        path.write_text(json.dumps(merged, ensure_ascii=False, indent=1))
    return merged


def grade(games: pd.DataFrame, players: pd.DataFrame, today: str) -> pd.DataFrame:
    hist = pd.read_csv(HISTORY, dtype={"game_id": str}) if HISTORY.exists() else pd.DataFrame(columns=HIST_COLS)
    if "nivel" not in hist.columns:
        hist["nivel"] = "seguro"
    graded_dates = set(hist["date"].astype(str))
    gidx = games.set_index("game_id")
    pl = players.copy()
    for c, parts in COMBOS.items():
        pl[c] = pl[parts].sum(axis=1)
    pidx = pl.set_index(["game_id", "player_id"])

    new = []
    for f in sorted(PICKS_DIR.glob("*.json")) if PICKS_DIR.exists() else []:
        day = f.stem
        if day >= today or day in graded_dates:
            continue
        data = json.loads(f.read_text())
        game_ids = {g["game_id"] for g in data.get("games", [])}
        old_enough = (pd.Timestamp(today) - pd.Timestamp(day)).days >= 3
        if not old_enough and not all(gid in gidx.index for gid in game_ids):
            continue  # aún faltan resultados; se reintenta en la próxima ejecución

        for p in data.get("props", []):
            key = (p["game_id"], p["player_id"])
            res, real = "nula", ""
            if key in pidx.index:
                row = pidx.loc[key]
                if isinstance(row, pd.DataFrame):
                    row = row.iloc[0]
                if int(row["dnp"]) == 0:
                    v = float(row[p["stat"]])
                    real = int(v)
                    res = int(v >= p["line"]) if p["direction"] == "over" else int(v < p["line"])
            new.append({"date": day, "game_id": p["game_id"], "partido": p.get("matchup", ""), "tipo": "jugador",
                        "nivel": p.get("tier", "seguro"),
                        "mercado": p["stat_name"], "seleccion": f"{p['player']} {p['label']} {p['stat_name'].lower()}",
                        "prob": p["prob"], "resultado": res, "real": real})

        cb = data.get("combinada")
        if cb and cb.get("legs"):
            ok, prob, cuota, n_hit, n_valid = True, 1.0, 1.0, 0, 0
            for leg in cb["legs"]:
                key = (leg["game_id"], leg["player_id"])
                if key not in pidx.index:
                    continue
                row = pidx.loc[key]
                if isinstance(row, pd.DataFrame):
                    row = row.iloc[0]
                if int(row["dnp"]) == 1:
                    continue  # selección nula (cuota 1), como en bet365
                v = float(row[leg["stat"]])
                hit = v >= leg["line"] if leg["direction"] == "over" else v < leg["line"]
                n_valid += 1
                n_hit += int(hit)
                ok &= bool(hit)
                prob *= leg["prob"]
                cuota *= 1 / leg["prob"]
            new.append({"date": day, "game_id": "", "partido": f"{len(cb['legs'])} partidos", "tipo": "combinada",
                        "nivel": "combinada", "mercado": "Combinada",
                        "seleccion": f"Combinada de {len(cb['legs'])} (cuota justa {cuota:.2f})",
                        "prob": round(prob, 4), "resultado": int(ok) if n_valid else "nula",
                        "real": f"{n_hit}/{n_valid}"})

        for gp in data.get("game_picks", []):
            res, real = "nula", ""
            if gp["game_id"] in gidx.index:
                r = gidx.loc[gp["game_id"]]
                total = r["home_pts"] + r["away_pts"]
                if gp["market"] == "ganador":
                    winner = r["home_id"] if r["home_pts"] > r["away_pts"] else r["away_id"]
                    res, real = int(winner == gp["team_id"]), f"{int(r['away_pts'])}-{int(r['home_pts'])}"
                elif gp["market"] == "over":
                    res, real = int(total > gp["line"]), int(total)
                elif gp["market"] == "under":
                    res, real = int(total < gp["line"]), int(total)
            new.append({"date": day, "game_id": gp["game_id"], "partido": gp.get("matchup", ""), "tipo": "partido",
                        "nivel": "partido" if gp.get("tier", "seguro") == "seguro" else f"partido_{gp['tier']}",
                        "mercado": {"ganador": "Ganador", "over": "Total (más de)", "under": "Total (menos de)"}[gp["market"]],
                        "seleccion": gp["label"], "prob": gp["prob"], "resultado": res, "real": real})

    if new:
        hist = pd.concat([hist, pd.DataFrame(new, columns=HIST_COLS)], ignore_index=True)
        hist.to_csv(HISTORY, index=False)
    return hist


NIVELES = [("seguro", "Bajos"), ("valor", "Valor"), ("alto", "Altos"), ("partido", "Partido bajos"),
           ("partido_valor", "Partido valor"), ("partido_alto", "Partido altos"), ("combinada", "Combinada")]
VENTANAS = [(1, "Último día"), (3, "Últimos 3 días"), (7, "Últimos 7 días"), (14, "Últimos 14 días"),
            (30, "Últimos 30 días"), (None, "Toda la temporada")]


def _pcts(df: pd.DataFrame) -> dict:
    out = {"todos": float(df["resultado"].mean()) if len(df) else None, "n": int(len(df))}
    for key, _ in NIVELES:
        d = df[df["nivel"] == key]
        out[key] = float(d["resultado"].mean()) if len(d) else None
    return out


def summary(hist: pd.DataFrame) -> dict:
    """Porcentajes de acierto por nivel, en ventanas de días y día a día."""
    if hist.empty:
        return {"total": 0}
    h = hist[hist["resultado"].astype(str) != "nula"].copy()
    if h.empty:
        return {"total": 0}
    h["resultado"] = h["resultado"].astype(int)
    h["nivel"] = h["nivel"].fillna("seguro")
    days = sorted(h["date"].astype(str).unique())
    g = _pcts(h)
    out = {"total": len(h), "global": {"pct": g["todos"], "n": len(h)}, "niveles": NIVELES}
    out["ventanas"] = []
    for n, name in VENTANAS:
        if n is not None and n > len(days):
            continue
        sel = days if n is None else days[-n:]
        out["ventanas"].append({"nombre": name, "desde": sel[0], "hasta": sel[-1],
                                **_pcts(h[h["date"].astype(str).isin(sel)])})
    out["por_dia"] = [{"date": d, **_pcts(h[h["date"].astype(str) == d])} for d in reversed(days[-30:])]
    return out


# ---------------------------------------------------------------- banca ficticia
BANCA = DATA / "banca.csv"
BANCA_COLS = ["date", "selecciones", "validas", "aciertos", "cuota", "apuesta", "resultado", "retorno", "beneficio"]


def _bet(dk: float) -> float:
    from .main import load_config
    from .odds import bet365
    return bet365(dk, load_config())


def _leg_odds(l: dict, cfg: dict, rc: float) -> float:
    """Cuota bet365 de una selección: estimada desde DraftKings si la hay (también en combinadas
    antiguas que guardaban la de DK); si no, la estimación por margen."""
    from .odds import bet365, book
    if l.get("odds_mkt"):
        return bet365(l["odds_mkt"], cfg)
    return l.get("odds_book") or book(l["prob"], rc)


def update_banca(players: pd.DataFrame, games: pd.DataFrame, today: str, cfg: dict) -> pd.DataFrame:
    """Apuesta ficticia diaria a la combinada; se liquida cuando terminan sus partidos.

    Cuota cobrada: producto de las cuotas de las selecciones que se jugaron (DraftKings real si la
    había al cerrar la combinada; si no, la estimada). Una selección cuyo jugador no juega se anula
    (cuenta como cuota 1), igual que en bet365.
    """
    from .odds import book, recorte
    bc = cfg.get("banca", {})
    stake = float(bc.get("apuesta_diaria", 10))
    inicio = bc.get("inicio", "2000-01-01")
    led = pd.read_csv(BANCA) if BANCA.exists() else pd.DataFrame(columns=BANCA_COLS)
    done = set(led["date"].astype(str))
    pl = players.copy()
    for c, parts in COMBOS.items():
        pl[c] = pl[parts].sum(axis=1)
    pidx = pl.set_index(["game_id", "player_id"])
    finished = set(games["game_id"])
    rc = recorte(cfg)
    rows = []
    for f in sorted(PICKS_DIR.glob("*.json")) if PICKS_DIR.exists() else []:
        day = f.stem
        if day < inicio or day >= today or day in done:
            continue
        cb = json.loads(f.read_text()).get("combinada")
        if not cb or not cb.get("legs"):
            continue
        legs = cb["legs"]
        old = (pd.Timestamp(today) - pd.Timestamp(day)).days >= 3
        if not old and not all(l["game_id"] in finished for l in legs):
            continue  # faltan resultados
        cuota, valid, hits = 1.0, 0, 0
        for l in legs:
            key = (l["game_id"], l["player_id"])
            if key not in pidx.index:
                continue
            row = pidx.loc[key]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[0]
            if int(row["dnp"]) == 1 or pd.isna(row[l["stat"]]):
                continue
            valid += 1
            hits += int(float(row[l["stat"]]) >= l["line"])
            cuota *= _leg_odds(l, cfg, rc)
        if valid == 0:
            res, ret = "Nula", stake
        elif hits == valid:
            res, ret = "Ganada", stake * cuota
        else:
            res, ret = "Perdida", 0.0
        rows.append({"date": day, "selecciones": len(legs), "validas": valid, "aciertos": hits,
                     "cuota": round(cuota, 2), "apuesta": stake, "resultado": res,
                     "retorno": round(ret, 2), "beneficio": round(ret - stake, 2)})
    if rows:
        led = pd.concat([led, pd.DataFrame(rows, columns=BANCA_COLS)], ignore_index=True).sort_values("date")
        led.to_csv(BANCA, index=False)
    return led


def combo_detalle(day: str, players: pd.DataFrame) -> list[dict]:
    """Selecciones de la combinada de un día con su resultado real (acierto / fallo / nula)."""
    f = PICKS_DIR / f"{day}.json"
    if not f.exists():
        return []
    cb = json.loads(f.read_text()).get("combinada") or {}
    if not cb.get("legs"):
        return []
    pl = players.copy()
    for c, parts in COMBOS.items():
        pl[c] = pl[parts].sum(axis=1)
    pidx = pl.set_index(["game_id", "player_id"])
    out = []
    for l in cb["legs"]:
        d = {"player": l["player"], "team": l.get("team", ""), "matchup": l.get("matchup", ""),
             "label": l["label"], "stat_name": l["stat_name"], "line": l["line"],
             "cuota": l.get("odds_book") if not l.get("odds_mkt") else _bet(l["odds_mkt"]),
             "estado": "pendiente", "real": None, "min": None}
        key = (l["game_id"], l["player_id"])
        if key in pidx.index:
            row = pidx.loc[key]
            if isinstance(row, pd.DataFrame):
                row = row.iloc[0]
            if int(row["dnp"]) == 1 or pd.isna(row[l["stat"]]):
                d["estado"] = "nula"
            else:
                d["real"] = int(row[l["stat"]])
                d["min"] = int(round(float(row["min"])))
                d["estado"] = "acierto" if row[l["stat"]] >= l["line"] else "fallo"
        out.append(d)
    return out


def banca_summary(led: pd.DataFrame, cfg: dict, hoy: dict | None, players: pd.DataFrame | None = None) -> dict:
    stake = float(cfg.get("banca", {}).get("apuesta_diaria", 10))
    out = {"apuesta": stake, "inicio": cfg.get("banca", {}).get("inicio"), "hoy": hoy, "filas": []}
    if led.empty:
        out.update({"n": 0, "balance": 0.0, "apostado": 0.0, "retorno": 0.0, "roi": None, "ganadas": 0})
        return out
    led = led.sort_values("date").copy()
    led["balance"] = led["beneficio"].cumsum()
    apostado = float(led["apuesta"].sum())
    out.update({
        "n": int(len(led)), "ganadas": int((led["resultado"] == "Ganada").sum()),
        "apostado": apostado, "retorno": float(led["retorno"].sum()),
        "balance": float(led["beneficio"].sum()),
        "roi": float(led["beneficio"].sum() / apostado) if apostado else None,
        "cuota_media": float(led["cuota"].mean()),
        "filas": [dict(r, legs=combo_detalle(str(r["date"]), players) if players is not None else [])
                  for r in led.to_dict("records")[::-1]],
        "serie": [0.0] + [round(x, 2) for x in led["balance"].tolist()],
    })
    return out
