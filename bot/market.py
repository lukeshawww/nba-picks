"""Cuotas reales de props de jugador de DraftKings, gratis a través de la API pública de ESPN.

DraftKings ofrece "hitos" (X o más) igual que bet365: puntos, rebotes, asistencias, triples,
robos, tapones, combinados y puntos en el 1er cuarto. Los jugadores usan los mismos IDs de ESPN
que el resto del bot.

No son las cuotas de bet365, pero son cuotas reales de mercado, mucho mejores que una estimación.
Para una línea que DraftKings no ofrece exacta, se interpola entre sus dos líneas más cercanas.
"""
from __future__ import annotations

import math
import re

from . import espn

CORE = "https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{eid}/competitions/{eid}/odds/{prov}/propBets"
PROVIDER = 100  # DraftKings

TYPES = {
    "Points Milestones": "PTS", "Rebounds Milestones": "REB", "Assists Milestones": "AST",
    "3-Point Field Goals Milestones": "3PM", "Steals Milestones": "STL", "Blocks Milestones": "BLK",
    "Points + Assists + Rebounds Milestones": "PRA", "Points + Rebounds Milestones": "PR",
    "Points + Assists Milestones": "PA", "Rebounds + Assists Milestones": "RA",
    "Points Milestones - 1st Quarter": "PTS1Q", "Assists Milestones - 1st Quarter": "AST1Q",
    "Rebounds Milestones - 1st Quarter": "REB1Q",
}
_AID = re.compile(r"athletes/(\d+)")


def _median_line(series: list[tuple[float, float]]) -> float:
    """Línea donde la cuota cruza ~2,00 (la "mediana" que ve la casa)."""
    for (k1, o1), (k2, o2) in zip(series, series[1:]):
        if o1 <= 2.0 <= o2:
            return k1 + (k2 - k1) * (2.0 - o1) / max(o2 - o1, 1e-9)
    return series[-1][0] if series[-1][1] < 2.0 else series[0][0]


def fetch_game(event_id: str) -> dict[tuple[str, str], list[tuple[float, float]]]:
    """{(player_id, stat): [(línea, cuota decimal), ...]} para un partido.

    Ojo: ESPN publica a veces bajo el mismo nombre ("Rebounds Milestones") dos series del mismo
    jugador: la del partido entero y la de un tramo del partido (p. ej. 2+..7+ frente a 6+..20+).
    Vienen seguidas y con las líneas en orden creciente, así que se separan en series y se queda
    la del partido entero, que es la de valores más altos.
    """
    raw: dict[tuple[str, str], list[list[tuple[float, float]]]] = {}
    page, pages = 1, 1
    while page <= pages:
        try:
            d = espn.get_json(CORE.format(eid=event_id, prov=PROVIDER), {"limit": 1000, "page": page}, retries=2)
        except RuntimeError:
            break  # sin cuotas para este partido (aún no publicadas o ya empezado)
        pages = d.get("pageCount", 1)
        for it in d.get("items", []):
            stat = TYPES.get((it.get("type") or {}).get("name", ""))
            ath = (it.get("athlete") or {}).get("$ref", "")
            m = _AID.search(ath)
            if not stat or not m:
                continue
            try:
                line = float(it["current"]["target"]["value"])
                odd = float(it["odds"]["decimal"]["value"])
            except (KeyError, TypeError, ValueError):
                continue
            if odd <= 1.0:
                continue
            series = raw.setdefault((m.group(1), stat), [[]])
            if series[-1] and line <= series[-1][-1][0]:
                series.append([])  # empieza otra serie
            series[-1].append((line, odd))
        page += 1
    def clean(sr):  # coherencia: a línea más alta, cuota más alta
        return [sr[0]] + [b for a, b in zip(sr, sr[1:]) if b[1] >= a[1]]

    out = {}
    for (pid, stat), series in raw.items():
        series = sorted((sorted(x) for x in series if x), key=_median_line)
        out[(pid, stat)] = clean(series[-1])  # partido entero: la de valores más altos
        # DraftKings mete los rebotes del 1er cuarto bajo "Rebounds Milestones": es la serie baja,
        # con un valor central de ~1/4 del partido (si fuera ~1/2 sería la 1ª parte y no se usa)
        if stat == "REB" and len(series) > 1 and (pid, "REB1Q") not in raw:
            low, full = _median_line(series[0]), _median_line(series[-1])
            if full > 0 and low / full < 0.4:
                out[(pid, "REB1Q")] = clean(series[0])
    return out


def save_snapshot(day: str, mkt: dict) -> None:
    """Guarda todas las cuotas del día (data/odds/AAAA-MM-DD.json) para recalibrar más adelante
    la mezcla modelo/mercado con todas las líneas, no solo con los picks elegidos."""
    import json
    from pathlib import Path
    d = Path(__file__).resolve().parent.parent / "data" / "odds"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{day}.json").write_text(json.dumps({f"{p}|{s}": v for (p, s), v in mkt.items()}, separators=(",", ":")))


def fetch(slate: list[dict]) -> dict[tuple[str, str], list[tuple[float, float]]]:
    allm: dict = {}
    for g in slate:
        if g.get("status", "STATUS_SCHEDULED") != "STATUS_SCHEDULED":
            continue
        allm.update(fetch_game(g["game_id"]))
    return allm


def _logit(p: float) -> float:
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _sig(z: float) -> float:
    return 1 / (1 + math.exp(-z))


def fair(implied: float, cfg: dict) -> float:
    """Probabilidad real que implica la cuota de DraftKings, quitando su margen."""
    mc = cfg.get("mercado_props", {})
    return _sig(mc.get("constante", -0.15) + _logit(implied))


def blend(p_model: float, implied: float, cfg: dict) -> float:
    """Probabilidad final cuando hay cuota de mercado.

    Con los picks reales del 1 al 3 de diciembre (381 con cuota de DraftKings), la cuota predijo
    mejor que el modelo (log-loss 0,483 frente a 0,494) y, combinadas, el mercado pesó ~90%.
    Se usa 80% mercado / 20% modelo (en escala logit), quitando el margen de la casa. Cuando haya
    más días guardados en data/odds/ se podrá reajustar con todas las líneas, no solo las elegidas.
    """
    mc = cfg.get("mercado_props", {})
    z = (mc.get("constante", -0.15) + mc.get("peso_modelo", 0.2) * _logit(p_model)
         + mc.get("peso_mercado", 0.8) * _logit(implied))
    return _sig(z)


def price(mkt: dict, player_id: str, stat: str, line: float) -> tuple[float, str] | None:
    """Cuota de mercado para "line o más". Devuelve (cuota, "exacta"|"interpolada") o None."""
    pts = mkt.get((player_id, stat))
    if not pts:
        return None
    for k, o in pts:
        if abs(k - line) < 1e-9:
            return o, "exacta"
    if len(pts) < 2 or line < pts[0][0] or line > pts[-1][0]:
        return None  # fuera del rango que ofrece DraftKings: no se inventa
    for (k1, o1), (k2, o2) in zip(pts, pts[1:]):
        if k1 < line < k2:
            z = _logit(1 / o1) + (line - k1) / (k2 - k1) * (_logit(1 / o2) - _logit(1 / o1))
            return round(1 / (1 / (1 + math.exp(-z))), 2), "interpolada"
    return None
