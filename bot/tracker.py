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
        oc = old.get("combinada")
        if oc and any(l["game_id"] in started for l in oc.get("legs", [])):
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
                        "nivel": "partido",
                        "mercado": {"ganador": "Ganador", "over": "Total (más de)", "under": "Total (menos de)"}[gp["market"]],
                        "seleccion": gp["label"], "prob": gp["prob"], "resultado": res, "real": real})

    if new:
        hist = pd.concat([hist, pd.DataFrame(new, columns=HIST_COLS)], ignore_index=True)
        hist.to_csv(HISTORY, index=False)
    return hist


def summary(hist: pd.DataFrame) -> dict:
    if hist.empty:
        return {"total": 0}
    h = hist[hist["resultado"].astype(str) != "nula"].copy()
    h["resultado"] = h["resultado"].astype(int)
    out = {"total": len(h), "nulas": int((hist["resultado"].astype(str) == "nula").sum())}
    if h.empty:
        return out

    def block(df):
        return {"n": len(df), "aciertos": int(df["resultado"].sum()),
                "pct": float(df["resultado"].mean()), "prob_media": float(df["prob"].mean())}

    out["global"] = block(h)
    names = {"seguro": "Jugador · bajos (~90%)", "valor": "Jugador · valor (1,35-1,50)", "alto": "Jugador · altos (~50%)", "partido": "Partido", "combinada": "Combinada del día"}
    out["por_nivel"] = [{"nivel": names.get(n, n), **block(d)} for n, d in h.groupby(h["nivel"].fillna("seguro"))]
    out["por_mercado"] = sorted(({"mercado": m, **block(d)} for m, d in h.groupby("mercado")), key=lambda x: -x["n"])
    days = sorted(h["date"].unique())
    out["ult7"] = block(h[h["date"].isin(days[-7:])])
    out["por_dia"] = [{"date": d, **block(h[h["date"] == d])} for d in days[-30:]]
    out["recientes"] = hist.sort_values("date", ascending=False).head(60).to_dict("records")
    return out
