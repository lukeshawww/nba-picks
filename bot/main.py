"""Ejecución diaria: actualiza datos -> corrige picks de ayer -> analiza la jornada -> genera la web.

Uso:  python -m bot.main                (jornada de hoy, hora de EE. UU. Este)
      python -m bot.main --fecha 2026-11-28
"""
from __future__ import annotations

import argparse
import json
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import combo, data, espn, games as games_mod, market, props, report, tracker

ROOT = Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")


def load_config() -> dict:
    with open(ROOT / "config.toml", "rb") as f:
        return tomllib.load(f)


def parse_slate(sb: dict, tz: ZoneInfo) -> list[dict]:
    slate = []
    for e in sb.get("events", []):
        if (e.get("season") or {}).get("type") not in (2, 3, 5):
            continue
        c = e["competitions"][0]
        t = {x["homeAway"]: x for x in c["competitors"]}
        g = {
            "game_id": e["id"], "status": e["status"]["type"]["name"],
            "status_text": e["status"]["type"].get("shortDetail", ""),
            "start_utc": e["date"],
            "start_local": datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(tz).strftime("%d/%m %H:%M"),
        }
        for side in ("home", "away"):
            tm = t[side]["team"]
            g[f"{side}_id"], g[side] = tm["id"], tm["abbreviation"]
            g[f"{side}_name"] = tm.get("displayName", tm["abbreviation"])
            g[f"{side}_logo"] = tm.get("logo", "")
            rec = t[side].get("records") or []
            g[f"{side}_record"] = rec[0].get("summary", "") if rec else ""
        g["matchup"] = f"{g['away']} @ {g['home']}"
        odds = (c.get("odds") or [None])[0] or {}
        g["market_provider"] = (odds.get("provider") or {}).get("name")
        g["market_spread"] = odds.get("spread")          # línea del local (negativa = local favorito)
        g["market_total"] = odds.get("overUnder")
        g["market_details"] = odds.get("details")
        ml = odds.get("moneyline") or {}
        g["ml_home"] = ((ml.get("home") or {}).get("close") or {}).get("odds")
        g["ml_away"] = ((ml.get("away") or {}).get("close") or {}).get("odds")
        slate.append(g)
    return sorted(slate, key=lambda x: x["start_utc"])


def parse_injuries(raw: dict) -> dict[str, dict]:
    out = {}
    for team in raw.get("injuries", []):
        for inj in team.get("injuries", []):
            ath = inj.get("athlete") or {}
            pid = None
            for l in ath.get("links", []):
                if "/id/" in l.get("href", ""):
                    pid = l["href"].split("/id/")[1].split("/")[0]
                    break
            pid = pid or str(inj.get("id", ""))
            status = inj.get("status", "")
            out[pid] = {"status": status, "name": ath.get("displayName", ""), "comment": inj.get("shortComment", ""),
                        "out": status.lower() in ("out", "suspension", "suspended") or "out" == status.lower()}
    return out


def run(day: date | None = None) -> None:
    cfg = load_config()
    tz = ZoneInfo(cfg["general"]["zona_horaria"])
    now_et = datetime.now(ET)
    day = day or now_et.date()
    today = day.isoformat()
    print(f"== Jornada NBA {today} (hora EE. UU. Este) ==")

    print("1) Actualizando box scores...")
    games, players = data.update(date.fromisoformat(cfg["general"]["inicio_temporada"]), day - timedelta(days=1))

    print("2) Corrigiendo picks anteriores...")
    hist = tracker.grade(games, players, today)
    ledger = tracker.update_banca(players, games, today, cfg)

    from . import calibrate, calibration
    cal = calibration.load()
    every = cfg["general"].get("recalibrar_cada_dias", 7)
    if not cal or (datetime.now() - datetime.fromisoformat(cal["actualizado"])).days >= every:
        print("2b) Recalibrando probabilidades con los resultados de la temporada...")
        calibrate.main(False)

    print("3) Calendario, lesiones y líneas de hoy...")
    slate = parse_slate(espn.scoreboard(day.strftime("%Y%m%d")), tz)
    injuries = parse_injuries(espn.injuries())

    next_day = None
    if not slate:
        for i in range(1, 8):
            d2 = day + timedelta(days=i)
            if parse_slate(espn.scoreboard(d2.strftime("%Y%m%d")), tz):
                next_day = d2.isoformat()
                break
        print(f"   Hoy no hay partidos. Próxima jornada: {next_day}")
        player_picks, ctx, game_info = [], {}, {}
    else:
        print(f"   {len(slate)} partidos, {len(injuries)} jugadores en el parte de lesiones")
        print("4) Analizando props de jugadores...")
        yday = espn.scoreboard((day - timedelta(days=1)).strftime("%Y%m%d"))
        played_yesterday = {c["team"]["id"] for e in yday.get("events", []) for c in e["competitions"][0]["competitors"]}
        print("   Cuotas reales de DraftKings (vía ESPN)...")
        mkt = market.fetch(slate)
        print(f"   {len(mkt)} mercados jugador/estadística con cuota")
        player_picks, ctx = props.analyze(players, games, slate, injuries, cfg, today, played_yesterday, market=mkt)
        b2b = {tid: v for c in ctx.values() for tid, v in c["b2b"].items()}
        print("5) Analizando ganador y totales...")
        game_info = games_mod.analyze(games, slate, b2b, cfg, today)

    by_id = {g["game_id"]: g for g in slate}
    for p in player_picks:
        p["matchup"] = by_id[p["game_id"]]["matchup"]

    combinada = combo.build(player_picks, slate, cfg, game_info) if slate else None

    game_picks = []
    pmin = cfg["partidos"]["probabilidad_minima_ganador"]
    for g in slate:
        gi = game_info[g["game_id"]]
        fav_home = gi["p_home"] >= gi["p_away"]
        p = max(gi["p_home"], gi["p_away"])
        team, tid = (g["home"], g["home_id"]) if fav_home else (g["away"], g["away_id"])
        gi["fav"], gi["fav_p"], gi["is_pick"] = team, p, p >= pmin
        if p >= pmin:
            game_picks.append({"game_id": g["game_id"], "matchup": g["matchup"], "market": "ganador",
                               "team_id": tid, "label": f"Gana {team}", "prob": round(p, 4)})
        game_picks.append({"game_id": g["game_id"], "matchup": g["matchup"], "market": "over", "line": gi["over_line"],
                           "label": f"Más de {gi['over_line']} puntos", "prob": round(gi["p_over"], 4)})
        game_picks.append({"game_id": g["game_id"], "matchup": g["matchup"], "market": "under", "line": gi["under_line"],
                           "label": f"Menos de {gi['under_line']} puntos", "prob": round(gi["p_under"], 4)})

    # guardado partido a partido: lo ya empezado no cambia, lo pendiente se actualiza
    started = {g["game_id"] for g in slate if g["status"] != "STATUS_SCHEDULED"}
    if slate:
        saved = tracker.save_picks(today, {"date": today, "generated": now_et.isoformat(), "props": player_picks,
                                           "games": [{"game_id": g["game_id"]} for g in slate],
                                           "game_picks": game_picks, "combinada": combinada}, started)
        player_picks, combinada = saved["props"], saved.get("combinada")
        if started:
            print(f"   {len(started)} partidos ya empezados: se mantienen sus picks guardados")

    print("6) Generando web...")
    report.render(
        out_dir=ROOT / "site", day=today, generated=datetime.now(tz).strftime("%d/%m/%Y %H:%M"),
        slate=slate, game_info=game_info, ctx=ctx, player_picks=player_picks, cfg=cfg,
        record=tracker.summary(hist), next_day=next_day, combinada=combinada,
        banca=tracker.banca_summary(ledger, cfg, combinada),
    )
    print(f"   {len(player_picks)} picks de jugador, {sum(1 for g in game_picks if g['market']=='ganador')} de ganador")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fecha", help="YYYY-MM-DD (por defecto hoy, hora EE. UU. Este)")
    a = ap.parse_args()
    run(date.fromisoformat(a.fecha) if a.fecha else None)
