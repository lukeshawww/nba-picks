"""Conversión entre probabilidad, cuota justa y cuota estimada en bet365.

La casa no paga la cuota justa (1 / probabilidad): se queda una parte de la ganancia.
Modelo: cuota_casa = 1 + (cuota_justa - 1) * (1 - recorte).
"""
from __future__ import annotations


def recorte(cfg: dict) -> float:
    return float(cfg.get("casa", {}).get("recorte", 0.0))


def book(p: float, r: float) -> float:
    """Cuota estimada en la casa para una probabilidad real p."""
    return 1 + (1 / p - 1) * (1 - r)


def prob_for_book(o: float, r: float) -> float:
    """Probabilidad real que corresponde a una cuota o de la casa."""
    return 1 / (1 + (o - 1) / (1 - r))


def bet365(dk: float, cfg: dict) -> float:
    """Cuota estimada en bet365 a partir de la de DraftKings: bet365 paga una parte de la ganancia.
    Calibrado con cuotas reales que has visto en bet365 (Harden 15+: DK 1,42 -> bet365 1,32, un 76%;
    combinada del 1/12: DK 6,90 -> bet365 5,80, ~89% por selección; reto del 4-5/12: ~112%). Varía según
    el mercado; se usa el término medio ([casa] factor_bet365)."""
    k = float(cfg.get("casa", {}).get("factor_bet365", 0.9))
    return round(1 + (dk - 1) * k, 2)


def band(tc: dict, r: float) -> tuple[float, float, float]:
    """(prob_min, prob_max, prob_objetivo) de un nivel, a partir de su rango de cuota en la casa."""
    if "cuota_min" in tc:
        return (prob_for_book(tc["cuota_max"], r), prob_for_book(tc["cuota_min"], r),
                prob_for_book(tc["cuota_objetivo"], r))
    return tc["prob_min"], tc["prob_max"], tc["prob_objetivo"]
