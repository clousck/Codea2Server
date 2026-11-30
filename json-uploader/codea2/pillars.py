"""E1J a E4J · distribución automática de registros por pilar (reglas J1.0).

Siguen las secciones 1.2 a 1.7 de «Métricas por escenario de CODEA2» del 29/11/2026. Reparten
los registros clasificables de un escenario entre descomposición (D), toma de decisiones (TD),
pensamiento algorítmico (PA) y reconocimiento de patrones (RP): P = 100 × S / N. Describen qué
tipo de registro hay, no el dominio de un pilar ni el acierto: solved y correct solo tienen que
ser válidos, no ponderan. No sustituyen a E1P–E4P, que son observación del docente.

- Cada registro aporta una unidad: entera a un pilar, o media a dos.
- Con N = 0 los cuatro porcentajes son NC (None), nunca cero.
- Los duplicados (idénticos o con el mismo seq) se señalan sin quitarlos: N puede no coincidir con el de E1A–E4C, que
  descartan los seq repetidos. Los filtros de J no cambian los de las demás métricas.
- El documento pide indicadores enteros 0 o 1 y el visor escribe solved y correct como
  true/false. Aquí valen las dos formas; booleans cuenta los registros así leídos.
"""

import json
from fractions import Fraction

from .checks import seq_of

RULES = "J1.0"

# En el orden que desempata el redondeo (sección 1.7)
PILLARS = {"D": "Descomposición", "TD": "Toma de decisiones", "PA": "Pensamiento algorítmico",
           "RP": "Reconocimiento de patrones"}

HALF = Fraction(1, 2)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _indicator(value):
    """0, 1, true o false. Textos, nulos y decimales no valen."""
    return isinstance(value, int) and value in (0, 1)


def _deselected(number, entry):
    """Solo en E2: una deselección confirmada."""
    return (number == 2 and isinstance(entry, dict) and _indicator(entry.get("selected"))
            and entry["selected"] == 0)


def _sequence(value):
    return isinstance(value, list) and bool(value) and all(_text(block) for block in value)


def classify(number, entry):
    """{pilar: unidades} de una entrada, o None si no es clasificable (sección 1.4)."""
    if not isinstance(entry, dict):
        return None
    if number == 1:
        valid = _indicator(entry.get("solved")) and _sequence(entry.get("sequence"))
        return {"PA": Fraction(1)} if valid else None
    if number == 2:
        # Entre el 06/10/2026 y el formato 1 solo se escribían las que marcan, sin selected
        selected = entry.get("selected", 1)
        valid = (_indicator(selected) and selected == 1 and _indicator(entry.get("correct"))
                 and _text(entry.get("module")) and _text(entry.get("option")))
        return {"TD": Fraction(1)} if valid else None
    if number == 3:
        repetitions = entry.get("repetitions")
        valid = (_indicator(entry.get("solved")) and _sequence(entry.get("sequence"))
                 and type(repetitions) is int and repetitions >= 1)
        if not valid:
            return None
        return {"PA": HALF, "RP": HALF} if repetitions > 1 else {"PA": Fraction(1)}
    valid = _indicator(entry.get("correct")) and _text(entry.get("socket")) and _text(entry.get("chip"))
    return {"TD": HALF, "RP": HALF} if valid else None


def shares(units, total):
    """{pilar: % con un decimal}, que suman 100,0 por mayores restos; o None sin registros."""
    if not total:
        return None
    exact = {p: Fraction(1000) * units[p] / total for p in PILLARS}
    tenths = {p: value.numerator // value.denominator for p, value in exact.items()}
    missing = 1000 - sum(tenths.values())
    # sorted es estable: a igual resto, el orden D, TD, PA, RP
    for p in sorted(PILLARS, key=lambda p: tenths[p] - exact[p])[:missing]:
        tenths[p] += 1
    return {p: n / 10 for p, n in tenths.items()}


def distribution(scenario):
    """La distribución de una sesión en un escenario. Sin started = true no se procesa (None)."""
    meta = scenario.meta
    if scenario.raw.get("started") is not True:
        return None
    entries = scenario.raw.get(meta.events_key)
    missing = not isinstance(entries, list)
    entries = [] if missing else entries
    units = dict.fromkeys(PILLARS, Fraction(0))
    result = {"received": len(entries), "deselected": 0, "invalid": 0, "N": 0, "duplicates": 0, "repeated": 0,
              "booleans": 0, "missing": missing, "S": units}
    key = "solved" if meta.events_key == "attempts" else "correct"
    seen = set()
    for entry in entries:
        # Solo se señalan: no se puede confirmar que sean un duplicado técnico
        seq = seq_of(entry) if isinstance(entry, dict) else None
        marks = {json.dumps(entry, sort_keys=True)} | ({seq} if seq is not None else set())
        result["duplicates"] += bool(marks & seen)
        seen |= marks
        if _deselected(meta.number, entry):
            result["deselected"] += 1
            continue
        part = classify(meta.number, entry)
        if part is None:
            result["invalid"] += 1
            continue
        result["N"] += 1
        result["booleans"] += isinstance(entry[key], bool)
        result["repeated"] += meta.number == 3 and entry["repetitions"] > 1
        for pillar, amount in part.items():
            units[pillar] += amount
    candidates = result["received"] - result["deselected"]
    result["candidates"] = candidates
    result["coverage"] = round(100 * result["N"] / candidates, 1) if candidates else None
    result["P"] = shares(units, result["N"])
    return result


def group(distributions):
    """Un escenario en un grupo, de las dos maneras: promedio de sesiones y global ΣS/ΣN."""
    used = [d for d in distributions if d is not None]
    valid = [d for d in used if d["N"]]
    total = sum(d["N"] for d in valid)
    units = {p: sum((d["S"][p] for d in valid), Fraction(0)) for p in PILLARS}
    averages = {p: sum((d["S"][p] / d["N"] for d in valid), Fraction(0)) for p in PILLARS}
    candidates = sum(d["candidates"] for d in used)
    ranges = None
    if valid:
        ranges = {p: (min(d["P"][p] for d in valid), max(d["P"][p] for d in valid)) for p in PILLARS}
    return {"sessions": len(valid), "without": len(used) - len(valid), "N": total, "S": units,
            "mean": shares(averages, len(valid)), "global": shares(units, total), "ranges": ranges,
            "candidates": candidates, "coverage": round(100 * total / candidates, 1) if candidates else None,
            **{key: sum(d[key] for d in used) for key in ("received", "deselected", "invalid", "duplicates",
                                                          "repeated", "booleans", "missing")}}
