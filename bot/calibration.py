"""Calibración de probabilidades aprendida de resultados reales.

En vez de promediar 50/50 el acierto histórico (p_emp) y el modelo estadístico (p_model),
se ajusta una regresión logística con los resultados de TODAS las líneas evaluadas en jornadas
pasadas (cada línea, con datos solo anteriores a su partido):

    logit(p) = b0 + b1*logit(p_emp) + b2*logit(p_model) + b3*logit(acierto temporada)
             + b4*logit(acierto últimos 10)

Los coeficientes se guardan en data/calibration.json (python -m bot.calibrate).
"""
from __future__ import annotations

import json
import math
from pathlib import Path

CAL_FILE = Path(__file__).resolve().parent.parent / "data" / "calibration.json"
FEATURES = ["emp", "model", "season", "l10"]


def _logit(p: float) -> float:
    p = min(max(p, 0.01), 0.99)
    return math.log(p / (1 - p))


def features(r: dict) -> list[float]:
    return [
        _logit(r["p_emp"]),
        _logit(r["p_model"]),
        _logit((r["hS"] + 1) / (r["nS"] + 2)),
        _logit((r["h10"] + 1) / (r["n10"] + 2)),
    ]


_cache: dict | None = None


def load() -> dict | None:
    global _cache
    if _cache is None:
        _cache = json.loads(CAL_FILE.read_text()) if CAL_FILE.exists() else {}
    return _cache or None


def reset() -> None:
    global _cache
    _cache = None


def apply(cal: dict, r: dict, stat: str) -> float:
    coefs = cal["coefs"]
    z = coefs[0] + sum(c * x for c, x in zip(coefs[1:], features(r)))
    z += cal.get("stat_offsets", {}).get(stat, 0.0)
    return 1 / (1 + math.exp(-z))
