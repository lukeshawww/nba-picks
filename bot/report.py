"""Genera la web estática (site/index.html) con Jinja2."""
from __future__ import annotations

import json
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from . import odds as odds_mod

TEMPLATES = Path(__file__).resolve().parent / "templates"

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto", "septiembre",
         "octubre", "noviembre", "diciembre"]


def _fecha_larga(iso: str) -> str:
    from datetime import date
    d = date.fromisoformat(iso)
    return f"{DIAS[d.weekday()]} {d.day} de {MESES[d.month - 1]}"


def _pct(x) -> str:
    return "—" if x is None else f"{round(100 * x)}%"


def _odds(p) -> str:
    return "—" if not p else f"{1 / p:.2f}"


def _group_game_picks(gp: list[dict]) -> dict:
    out: dict[str, dict[str, list]] = {}
    for p in gp:
        out.setdefault(p["game_id"], {"seguro": [], "valor": [], "alto": []}).setdefault(p.get("tier", "seguro"), []).append(p)
    return out


def render(out_dir: Path, day: str, generated: str, slate, game_info, ctx, player_picks, cfg, record, next_day,
           combinada=None, banca=None, modo="normal", game_picks=None, reto=None):
    env = Environment(loader=FileSystemLoader(TEMPLATES), autoescape=select_autoescape(["html", "j2"]))
    env.filters["pct"] = _pct
    env.filters["odds"] = _odds
    rc = odds_mod.recorte(cfg)
    env.filters["book"] = lambda p: "—" if not p else f"{odds_mod.book(p, rc):.2f}"
    env.filters["fecha"] = _fecha_larga
    tpl = env.get_template("page.html.j2")

    by_game: dict[str, dict[str, list]] = {}
    for p in player_picks:
        by_game.setdefault(p["game_id"], {"seguro": [], "valor": [], "alto": []})[p.get("tier", "seguro")].append(p)
    stats = sorted({p["stat"] for p in player_picks}, key=lambda s: ["PTS", "PTS1Q", "REB", "REB1Q", "AST", "AST1Q", "3PM", "STL", "BLK", "PRA", "PR", "PA", "RA"].index(s))
    names = {p["stat"]: p["stat_name"] for p in player_picks}

    body = tpl.render(day=day, generated=generated, slate=slate, gi=game_info, ctx=ctx, by_game=by_game,
                      n_seguro=sum(1 for p in player_picks if p.get("tier") == "seguro"),
                      n_valor=sum(1 for p in player_picks if p.get("tier") == "valor"),
                      n_alto=sum(1 for p in player_picks if p.get("tier") == "alto"), stats=stats, stat_names=names,
                      cfg=cfg, rec=record, next_day=next_day, combo=combinada, banca=banca or {}, modo=modo,
                      gpicks=_group_game_picks(game_picks or []), reto=reto or {})
    out_dir.mkdir(parents=True, exist_ok=True)
    # fragmento (para vista previa) + documento completo (para GitHub Pages)
    (out_dir / "fragment.html").write_text(body, encoding="utf-8")
    (out_dir / "index.html").write_text(
        '<!doctype html>\n<html lang="es">\n<head>\n<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">\n'
        "</head>\n<body>\n" + body + "\n</body>\n</html>\n", encoding="utf-8")
    (out_dir / "picks.json").write_text(json.dumps({"date": day, "props": player_picks, "games": game_info, "combinada": combinada},
                                                   ensure_ascii=False, default=str), encoding="utf-8")
