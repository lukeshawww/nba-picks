"""Ejecución diaria: actualiza datos -> corrige picks de ayer -> analiza la jornada -> genera la web.

Uso:  python -m bot.main                (jornada de hoy, hora de EE. UU. Este)
      python -m bot.main --fecha 2026-11-28
"""
from __future__ import annotations

import argparse
import os
import json
import tomllib
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import combo, data, espn, games as games_mod, market, props, report, reto, tracker
from . import odds as odds_mod

ROOT = Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")


def _american_to_dec(a) -> float | None:
    try:
        a = float(str(a).replace("+", ""))
    except (TypeError, ValueError):
        return None
    if a == 0:
        return None
    return round(1 + (a / 100 if a > 0 else 100 / -a), 2)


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


def _estado() -> dict:
    return json.loads(data.STATE.read_text()) if data.STATE.exists() else {}


def _marcar(modo: str) -> None:
    st = _estado()
    st.setdefault("ultima_ejecucion", {})[modo] = datetime.now(ZoneInfo("UTC")).isoformat(timespec="minutes")
    data.STATE.write_text(json.dumps(st, indent=2))


def _salida_github(clave: str, valor: str) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a") as f:
            f.write(f"{clave}={valor}\n")


def run(day: date | None = None, modo: str = "normal", respaldo: int | None = None) -> None:
    """modo: "normal" (publica y fija la combinada si aún no lo está), "revision" (mañana: solo corrige
    picks, liquida la banca y actualiza el historial; no fija la combinada del día) o "tarde"/"noche"
    (igual que normal, con nombre propio para las ejecuciones de respaldo).
    respaldo: si la ejecución de este mismo modo ya se hizo hace menos de N minutos, no hace nada
    (GitHub a veces retrasa o se salta ejecuciones programadas; la de respaldo cubre ese caso)."""
    if respaldo:
        hecho = _estado().get("ultima_ejecucion", {}).get(modo)
        if hecho and datetime.now(ZoneInfo("UTC")) - datetime.fromisoformat(hecho) < timedelta(minutes=respaldo):
            print(f"Respaldo: la ejecución '{modo}' ya se hizo a las {hecho}. No hace falta repetirla.")
            _salida_github("omitido", "true")
            return
    cfg = load_config()
    tz = ZoneInfo(cfg["general"]["zona_horaria"])
    now_et = datetime.now(ET)
    day = day or now_et.date()
    today = day.isoformat()
    print(f"== Jornada NBA {today} (hora EE. UU. Este) · modo {modo} ==")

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
        player_picks, ctx, game_info, lineas, mkt = [], {}, {}, [], {}
    else:
        print(f"   {len(slate)} partidos, {len(injuries)} jugadores en el parte de lesiones")
        print("4) Analizando props de jugadores...")
        yday = espn.scoreboard((day - timedelta(days=1)).strftime("%Y%m%d"))
        played_yesterday = {c["team"]["id"] for e in yday.get("events", []) for c in e["competitions"][0]["competitors"]}
        print("   Cuotas reales de DraftKings (vía ESPN)...")
        mkt = market.fetch(slate)
        print(f"   {len(mkt)} mercados jugador/estadística con cuota")
        if mkt and modo != "revision":
            market.save_snapshot(today, mkt)
        lineas = []  # todas las líneas evaluadas (para buscar la sencilla o doble del reto)
        player_picks, ctx = props.analyze(players, games, slate, injuries, cfg, today, played_yesterday, market=mkt,
                                          collect=lineas)
        b2b = {tid: v for c in ctx.values() for tid, v in c["b2b"].items()}
        print("5) Analizando ganador y totales...")
        game_info = games_mod.analyze(games, slate, b2b, cfg, today)

    by_id = {g["game_id"]: g for g in slate}
    for p in player_picks:
        p["matchup"] = by_id[p["game_id"]]["matchup"]

    revision = modo == "revision"
    # nada se fija (combinada, reto) antes de la hora mínima: los partes de lesiones salen durante el
    # día y GitHub a veces lanza de madrugada ejecuciones retrasadas de la noche anterior
    hora_local = datetime.now(tz).hour
    if not revision and modo != "normal" and hora_local < cfg["general"].get("hora_minima_fijar", 17):
        print(f"   Son las {hora_local}h en {cfg['general']['zona_horaria']}: aún no se fija nada (modo revisión)")
        revision = True
        modo = "revision"
    # partidos con titulares en duda: el reto y la combinada los evitan
    for g in slate:
        c = ctx.get(g["game_id"], {}).get("dudosos_clave", {})
        g["dudas_clave"] = [n for names in c.values() for n in names]
    combinada = combo.build(player_picks, slate, cfg, game_info) if (slate and not revision) else None

    game_picks = []
    pmin = cfg["partidos"]["probabilidad_minima_ganador"]
    rc = odds_mod.recorte(cfg)
    for g in slate:
        gi = game_info[g["game_id"]]
        fav_home = gi["p_home"] >= gi["p_away"]
        p = max(gi["p_home"], gi["p_away"])
        team, tid = (g["home"], g["home_id"]) if fav_home else (g["away"], g["away_id"])
        gi["fav"], gi["fav_p"], gi["is_pick"] = team, p, p >= pmin
        base = {"game_id": g["game_id"], "matchup": g["matchup"], "start_local": g.get("start_local", "")}
        # bajos: totales alternativos al ~90% y ganador muy claro
        if p >= pmin:
            o = _american_to_dec(g["ml_home" if fav_home else "ml_away"])
            game_picks.append({**base, "tier": "seguro", "market": "ganador", "team_id": tid, "label": f"Gana {team}",
                               "prob": round(p, 4), "odds": o, "odds_book": odds_mod.bet365(o, cfg) if o else None})
        for mk, line, pp in (("over", gi["over_line"], gi["p_over"]), ("under", gi["under_line"], gi["p_under"])):
            game_picks.append({**base, "tier": "seguro", "market": mk, "line": line, "prob": round(pp, 4),
                               "label": f"{'Más' if mk == 'over' else 'Menos'} de {line} puntos",
                               "odds": None, "odds_est": round(odds_mod.book(pp, rc), 2)})
        # valor y altos: ganador cuando la cuota real (DraftKings) cae en el rango del nivel.
        # Como mucho un equipo por partido y nivel: el que mejor paga para su probabilidad.
        for tname, sect in (("valor", "valor"), ("alto", "altos")):
            tc = cfg.get(sect, {})
            best = None
            for side in ("home", "away"):
                o = _american_to_dec(g.get(f"ml_{side}"))
                ps = gi["p_home"] if side == "home" else gi["p_away"]
                ob = odds_mod.bet365(o, cfg) if o else None
                if not o or not (tc.get("cuota_min", 9) <= ob <= tc.get("cuota_max", 0)):
                    continue
                ev = ps * o - 1
                if ev >= -0.05 and (best is None or ev > best[0]):
                    best = (ev, side, o, ps)
            if best:
                _, side, o, ps = best
                game_picks.append({**base, "tier": tname, "market": "ganador", "team_id": g[f"{side}_id"],
                                   "label": f"Gana {g[side]}", "prob": round(ps, 4), "odds": o,
                                   "odds_book": odds_mod.bet365(o, cfg)})

    reto_pick = (reto.pick(player_picks, game_picks, slate, cfg, lines=lineas, players=players, injuries=injuries,
                           ctx=ctx, mkt=mkt) if (slate and not revision) else None)

    # guardado partido a partido: lo ya empezado no cambia, lo pendiente se actualiza
    started = {g["game_id"] for g in slate if g["status"] != "STATUS_SCHEDULED"}
    if slate and revision:
        # revisión matutina: si ya hay picks guardados de hoy se muestran; si no, nada se fija aún
        path = tracker.PICKS_DIR / f"{today}.json"
        if path.exists():
            saved = json.loads(path.read_text())
            player_picks, combinada = saved.get("props", player_picks), saved.get("combinada")
    elif slate:
        saved = tracker.save_picks(today, {"date": today, "generated": now_et.isoformat(), "props": player_picks,
                                           "games": [{"game_id": g["game_id"]} for g in slate],
                                           "game_picks": game_picks, "combinada": combinada,
                                           "reto": reto_pick}, started)
        player_picks, combinada = saved["props"], saved.get("combinada")
        game_picks = saved.get("game_picks", game_picks)
        if started:
            print(f"   {len(started)} partidos ya empezados: se mantienen sus picks guardados")

    if combinada and combinada.get("legs"):  # cuota total siempre como bet365 (también si se fijó antes)
        import math
        for l in combinada["legs"]:
            if l.get("odds_mkt"):
                l["odds_book"] = odds_mod.bet365(l["odds_mkt"], cfg)
        combinada["cuota_casa"] = math.prod(l.get("odds_book") or odds_mod.book(l["prob"], odds_mod.recorte(cfg))
                                            for l in combinada["legs"])

    print("6) Generando web...")
    report.render(
        out_dir=ROOT / "site", day=today, generated=datetime.now(tz).strftime("%d/%m/%Y %H:%M"),
        slate=slate, game_info=game_info, ctx=ctx, player_picks=player_picks, cfg=cfg,
        record=tracker.summary(hist), next_day=next_day, combinada=combinada,
        banca=tracker.banca_summary(ledger, cfg, combinada, players), modo=modo, game_picks=game_picks,
        reto=reto.ledger(players, games, today, cfg),
    )
    _marcar(modo)
    print(f"   {len(player_picks)} picks de jugador, {sum(1 for g in game_picks if g['market']=='ganador')} de ganador")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--fecha", help="YYYY-MM-DD (por defecto hoy, hora EE. UU. Este)")
    ap.add_argument("--modo", default="normal", choices=["normal", "revision", "tarde", "noche"])
    ap.add_argument("--respaldo", type=int, help="minutos: no hacer nada si este modo ya se ejecutó hace menos")
    a = ap.parse_args()
    run(date.fromisoformat(a.fecha) if a.fecha else None, a.modo, a.respaldo)
