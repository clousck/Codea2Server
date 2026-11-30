"""E1J2 a E4J2 · indicador de desempeño por pilar (reglas J2.0, PROVISIONALES).

Propuesta propia, pendiente de que la apruebe el equipo docente. J1.0 (pillars.py) reparte los
registros por tipo y no distingue a quien acierta de quien falla. J2.0 conserva los pilares que
J1.0 asigna a cada escenario y los calcula con el desempeño; cada pilar va de 0 a 100 % por su
cuenta. Añade una aproximación a la descomposición, que el documento no calcula con el JSON.

Cada indicador es 100 × part / whole:

        Descomposición (D)                        TD            PA                RP
    E1  partes del plan en cada secuencia         —             solutionPercent   —
        (orientar, desplazar, abrir)
    E2  módulos reparados en su primer Probar     100 − E2B     —                 —
    E3  partes bien resueltas en cada ejecución   —             solutionPercent   E3C
        (objeto, repeticiones, traslado)                        (intermedia)
    E4  receptáculos / tramos seguidos            100 − E4B     —                 E4C

- «No aplica» (NA): las reglas no evalúan ese pilar ahí. NC: se evalúa, pero faltan datos. Nunca
  se ponen a cero.
- En la dificultad básica la fila del escenario 3 es fija: solutionPercent vale siempre 100, así
  que no hay PA y la descomposición no cuenta el traslado.
- En E4, quien resuelve cada receptáculo antes de pasar a otro tiene tantos tramos como
  receptáculos (100 %). No impone un orden entre ellos.
- Un escenario sin completar es parcial: se enseña con su avance, porque pocos registros pueden dar
  un porcentaje alto. Describen desempeño en el juego; no prueban el dominio de un pilar.
"""

from .model import as_int
from .pillars import PILLARS

RULES = "J2.0"

# Los pilares que se evalúan en cada escenario. En E3, PA solo en intermedia
APPLIES = {1: ("D", "PA"), 2: ("D", "TD"), 3: ("D", "PA", "RP"), 4: ("D", "TD", "RP")}

HOW = {
    (1, "D"): "Partes del plan (orientar, desplazar, abrir) que incluye cada secuencia",
    (1, "PA"): "Promedio de solutionPercent de las ejecuciones",
    (2, "D"): "Módulos reparados en su primer Probar, de los que se probaron",
    (2, "TD"): "Selecciones correctas (100 − E2B)",
    (3, "D"): "Partes bien resueltas en cada ejecución: objeto con existencias, repeticiones justas y, en "
              "intermedia, traslado correcto",
    (3, "PA"): "Promedio de solutionPercent de las ejecuciones (solo intermedia)",
    (3, "RP"): "Ejecuciones con las repeticiones justas (E3C)",
    (4, "D"): "Receptáculos entre tramos seguidos: 100 % si resuelve cada uno antes de pasar a otro",
    (4, "TD"): "Colocaciones correctas (100 − E4B)",
    (4, "RP"): "Receptáculos acertados a la primera (E4C)",
}

INTERMEDIATE = 2


def applies(number, difficulty):
    return tuple(p for p in APPLIES[number] if (number, p) != (3, "PA") or difficulty == INTERMEDIATE)


def _solution(event):
    """solutionPercent de 0 a 100, o None (-1 es que al juego le faltaba la solución)."""
    value = event.get("solutionPercent")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 100:
        return None
    return value


def _average(values):
    """(part, whole) del promedio de los valores que hay, entre 0 y 1."""
    values = [v for v in values if v is not None]
    return sum(values), len(values)


def _plan_parts(event):
    sequence = event.get("sequence")
    if not isinstance(sequence, list) or not sequence:
        return None
    blocks = [str(b).strip().lower() for b in sequence]
    return (any(b.startswith("girar") for b in blocks) + any(b.startswith("avanzar") for b in blocks)
            + ("usar" in blocks)) / 3


def _run_parts(event, difficulty):
    repetitions, left = as_int(event.get("repetitions")), as_int(event.get("remaining"))
    if repetitions is None or left is None or left < 0 or not str(event.get("itemType") or "").strip():
        return None
    parts = [left > 0, repetitions == left]
    if difficulty == INTERMEDIATE:
        solution = _solution(event)
        if solution is None:
            return None
        parts.append(solution == 100)
    return sum(parts) / len(parts)


def _first_tests(tests):
    """{módulo: True si lo reparó en su primer Probar}."""
    first = {}
    for test in tests:
        module = str(test.get("module") or "").strip()
        if module and isinstance(test.get("solved"), int) and test["solved"] in (0, 1):
            first.setdefault(module, test["solved"] == 1)
    return first


def _continuity(events):
    """(receptáculos, tramos). Con menos de dos receptáculos no hay nada que separar."""
    sockets = [str(e.get("socket") or "").strip() for e in events]
    sockets = [s for s in sockets if s]
    if len(set(sockets)) < 2:
        return 0, 0
    runs = sum(1 for i, s in enumerate(sockets) if i == 0 or sockets[i - 1] != s)
    return len(set(sockets)), runs


def _complement(row):
    return (row["N"] or 0) - (row["F"] or 0), row["N"] or 0


def _parts(row, difficulty, tests):
    """{pilar: (part, whole)} de una sesión."""
    number, events = row["number"], row["events"]
    solutions = [_solution(e) for e in events]
    quality = _average(None if s is None else s / 100 for s in solutions)
    if number == 1:
        return {"D": _average(_plan_parts(e) for e in events), "PA": quality}
    if number == 2:
        first = _first_tests(tests)
        return {"D": (sum(first.values()), len(first)), "TD": _complement(row)}
    if number == 3:
        return {"D": _average(_run_parts(e, difficulty) for e in events), "PA": quality,
                "RP": (row["adjusted"] or 0, row["adjustEvaluable"] or 0)}
    return {"D": _continuity(events), "TD": _complement(row), "RP": (row["A"] or 0, row["M"] or 0)}


def _progress(row, tests, required):
    """(hechos, pedidos, qué) de un escenario sin completar, o None si el JSON no lo permite saber."""
    number = row["number"]
    if number == 2:
        done = {str(t.get("module") or "") for t in tests if t.get("solved") in (1, True)}
        if not tests:
            return None
        return len(done), row["required"], "módulos"
    if number == 3:
        types = {str(r.get("itemType") or "") for r in required or () if isinstance(r, dict)}
        done = {str(e.get("itemType") or "") for e in row["events"] if e.get("phaseCompleted") in (1, True)}
        return (len(done & types), len(types), "tipos de objeto") if types else None
    if number == 4 and row["required"]:
        done = {str(e.get("socket") or "") for e in row["events"] if e.get("correct") in (1, True)}
        return len(done - {""}), row["required"], "receptáculos"
    return None


def performance(row, difficulty, tests=(), required=None):
    """Los indicadores de una sesión en un escenario ya medido; None si no se inició.

    values: {pilar: %, o None si es NC} solo de los que aplican; parts: {pilar: (part, whole)}.
    """
    if not row["started"]:
        return None
    allowed = applies(row["number"], difficulty)
    parts = {p: v for p, v in _parts(row, difficulty, tests).items() if p in allowed}
    partial = not row["completed"]
    return {"values": {p: round(100 * part / whole, 1) if whole else None for p, (part, whole) in parts.items()},
            "parts": parts, "partial": partial,
            "progress": _progress(row, tests, required) if partial else None}


def group(rows, number, difficulty):
    """{pilar: …} de un grupo. Entran las sesiones con resultado final (las de MC1, también las parciales)."""
    usable = [r["performance"] for r in rows if r["performance"] and r["G"] is not None]
    result = {"partial": sum(f["partial"] for f in usable), "sessions": len(usable),
              "left_out": sum(1 for r in rows if r["performance"] and r["G"] is None), "pillars": {}}
    for p in PILLARS:
        if p not in applies(number, difficulty):
            result["pillars"][p] = None  # no aplica
            continue
        found = [f for f in usable if f["values"].get(p) is not None]
        values = [f["parts"][p][0] / f["parts"][p][1] for f in found]
        part, whole = sum(f["parts"][p][0] for f in found), sum(f["parts"][p][1] for f in found)
        result["pillars"][p] = {
            "sessions": len(found), "without": len(usable) - len(found), "part": part, "whole": whole,
            "mean": round(100 * sum(values) / len(values), 1) if values else None,
            "global": round(100 * part / whole, 1) if whole else None,
            "range": (min(f["values"][p] for f in found), max(f["values"][p] for f in found)) if found else None}
    return result
