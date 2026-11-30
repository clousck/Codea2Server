"""Métricas oficiales de CODEA2, calculadas solas a partir de cada JSON.

Siguen el documento «Métricas por escenario de CODEA2» del 29/11/2026 y solo las que salen
del registro: MC1 y MC2 en los cuatro escenarios, E1A a E4C y la distribución automática por
pilar, E1J a E4J (pillars.py). Además, fuera del documento y provisional, el indicador de
desempeño por pilar, E1J2 a E4J2 (indicators.py). Los perfiles de los pilares (E1P a E4P, registros O1 a O4) son
observación del docente y se llevan fuera del panel.

Reglas comunes (secciones 1.1, 2 y 8):
- La unidad es una sesión en un escenario y una dificultad. Las dificultades no se mezclan.
- Lo que no se puede calcular queda en None («sin dato»), nunca en cero.
- Cada porcentaje conserva numerador y denominador, y se redondea a un decimal al final.
- Los eventos se cuentan en orden de seq (formato 1); un seq repetido es un duplicado técnico y
  cuenta una vez. Sin seq, se ordenan por timestamp con el orden del JSON como desempate.
- Los contadores de la aplicación se conservan aparte: no sustituyen a lo contado en la lista.
- En el escenario 3 no hay tasa de fallos: solved = 0 es una ejecución sin resolución
  registrada. E3C mide el ajuste de las repeticiones a los objetos que quedaban (aprobado por el
  equipo docente el 17/11/2026, en lugar de los contadores de error).
"""

from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone

from . import indicators, pillars
from .checks import seq_of
from .model import SCENARIOS, as_int, is_selected, parse_utc


@dataclass(frozen=True)
class Definition:
    code: str
    name: str
    fields: str  # campos del JSON
    rule: str  # cómo se calcula, en corto


DEFINITIONS = {
    "MC1": Definition("MC1", "Logro final y porcentaje de finalización", "started, completed, endReason",
                      "G = 1 si completó; 0 si agotó el tiempo o lo abandonó. Fuera del denominador: no iniciados, "
                      "interrupciones técnicas (appClosed) y escenarios sin cierre confirmado. "
                      "PG = completados / evaluables × 100."),
    "MC2": Definition("MC2", "Tiempo registrado", "totalSeconds",
                      "totalSeconds en segundos, tal como lo registra la aplicación. No es tiempo activo ni de "
                      "razonamiento. Solo con el escenario completado y el cronómetro sin avisos."),
    "E1A": Definition("E1A", "Intentos hasta la primera resolución", "attempts[].solved",
                      "N = ejecuciones con solved 0 o 1. K = posición de la primera con solved = 1; sin ella, K "
                      "queda vacío."),
    "E1B": Definition("E1B", "Fallos y porcentaje de intentos fallidos", "attempts[].solved, failedAttempts",
                      "F = ejecuciones con solved = 0. PF = F / N × 100. Se contrasta con failedAttempts."),
    "E1C": Definition("E1C", "Errores por tipo", "attempts[].failReason, errorCollisionBot, errorInvalidUse",
                      "Ejecuciones fallidas por motivo (colisión, uso inválido, secuencia incompleta, otro). Los "
                      "contadores de la aplicación, aparte: no se suman entre sí ni con F."),
    "E2A": Definition("E2A", "Decisiones seleccionadas", "selections[].selected, module",
                      "N = selecciones con selected = 1, en total y por módulo. Las deselecciones no cuentan."),
    "E2B": Definition("E2B", "Elecciones incorrectas y porcentaje de error", "selections[].correct, wrongSelections",
                      "F = selecciones con correct = 0. PF = F / N × 100. Se contrasta con wrongSelections."),
    "E2C": Definition("E2C", "Primer acierto por módulo", "selections[].module, correct, timestamp",
                      "A = módulos cuya primera selección fue correcta; M = módulos con primera selección. "
                      "P1 = A / M × 100, con la cobertura M frente a modulesRequired."),
    "E3A": Definition("E3A", "Ejecuciones hasta la primera resolución registrada", "attempts[].solved, completed",
                      "N = ejecuciones con solved 0 o 1; K = posición del primer 1. Un 0 es una ejecución sin "
                      "resolución registrada, no un fallo."),
    "E3B": Definition("E3B", "Cambios del plan entre ejecuciones", "attempts[].sequence, repetitions, itemType",
                      "C = pares consecutivos con algún cambio, solo entre ejecuciones con los tres datos. Un "
                      "itemType vacío excluye el par."),
    "E3C": Definition("E3C", "Ajuste de repeticiones", "attempts[].repetitions, itemType, remaining, itemsRequired",
                      "d = repetitions − remaining en cada ejecución con tipo de objeto; 0 es una ejecución ajustada. "
                      "Ejecuciones ajustadas, mediana de |d| y resolución óptima: una ejecución por tipo, todas con "
                      "d = 0. Sin tasa de fallos."),
    "E4A": Definition("E4A", "Colocaciones evaluadas", "placements[].correct, socket",
                      "N = colocaciones con correct 0 o 1, en total y por receptáculo. Agarrar o soltar no cuenta."),
    "E4B": Definition("E4B", "Colocaciones incorrectas y porcentaje de error", "placements[].correct, wrongPlacements",
                      "F = colocaciones con correct = 0. PF = F / N × 100. Se contrasta con wrongPlacements."),
    "E4C": Definition("E4C", "Primer acierto por receptáculo", "placements[].socket, correct, timestamp",
                      "A = receptáculos cuya primera colocación fue correcta; M = receptáculos con primera "
                      "colocación. P1 = A / M × 100, con la cobertura M frente a socketsRequired."),
    "E1J": Definition("E1J", "Distribución automática por pilar", "attempts[].solved, sequence",
                      "P = 100 × S / N. Cada ejecución con secuencia aporta 1 a PA. Sin registros, NC."),
    "E2J": Definition("E2J", "Distribución automática por pilar", "selections[].selected, correct, module, option",
                      "P = 100 × S / N. Cada selección aporta 1 a TD. Las deselecciones no cuentan. Sin "
                      "registros, NC."),
    "E3J": Definition("E3J", "Distribución automática por pilar", "attempts[].solved, sequence, repetitions",
                      "PA = 100 − 50R / N; RP = 50R / N, con R = ejecuciones con repetitions > 1. Sin "
                      "registros, NC."),
    "E4J": Definition("E4J", "Distribución automática por pilar", "placements[].correct, socket, chip",
                      "P = 100 × S / N. Cada colocación aporta 0,5 a TD y 0,5 a RP. Sin registros, NC."),
    **{f"E{n}J2": Definition(f"E{n}J2", "Indicador de desempeño por pilar (provisional)", fields,
                             " · ".join(f"{p}: {indicators.HOW[n, p]}" for p in indicators.APPLIES[n]) + ".")
       for n, fields in ((1, "attempts[].sequence, solutionPercent"),
                         (2, "attempts[].module, solved; selections[].correct"),
                         (3, "attempts[].repetitions, remaining, itemType, solutionPercent"),
                         (4, "placements[].socket, correct"))},
}

# Las métricas de cada escenario, en el orden del documento
BY_SCENARIO = {
    1: ("MC1", "MC2", "E1A", "E1B", "E1C"),
    2: ("MC1", "MC2", "E2A", "E2B", "E2C"),
    3: ("MC1", "MC2", "E3A", "E3B", "E3C"),
    4: ("MC1", "MC2", "E4A", "E4B", "E4C"),
}

# El contador de la aplicación con que se contrasta F en cada escenario (sección 8.4)
CONTROL = {1: "failedAttempts", 2: "wrongSelections", 4: "wrongPlacements"}

# Los tres módulos de la reparación (sección 4), si el JSON no trae modulesRequired
MODULES = ("enfriamiento", "generadores", "motores")

# Lo que pide la versión del juego, en el formato 1
REQUIRED = {2: "modulesRequired", 4: "socketsRequired"}

# Motivos de fallo de una ejecución del escenario 1 (formato 1)
FAIL_REASONS = {"collision": "Colisión", "invalidUse": "Uso inválido", "incompleteSequence": "Secuencia incompleta",
                "other": "Otro"}

# Avisos que dejan el cronómetro de un escenario sin validar (sección 8.5). No se corrige nada
TIME_ISSUES = {
    "evento_antes": "hay un evento anterior al inicio del reto",
    "evento_despues": "hay un evento posterior al fin del escenario",
    "tiempo_distinto": "totalSeconds supera al reloj entre inicio y fin",
    "duracion_mayor": "un evento dura más que el escenario",
    "tiempo_incoherente": "totalSeconds no cuadra con inicio del reto, fin y pausas",
}

_END = datetime.max.replace(tzinfo=timezone.utc)


def percent(part, whole):
    """part / whole × 100 con un decimal, o None sin denominador."""
    return round(100 * part / whole, 1) if whole else None


def outcome(event, key):
    """1 o 0 si el evento trae un resultado evaluable en key; None si no."""
    value = event.get(key)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)) and value in (0, 1):
        return int(value)
    if isinstance(value, str) and value.strip().lower() in ("0", "1", "true", "false"):
        return int(value.strip().lower() in ("1", "true"))
    return None


def ordered(events, with_duplicates=False):
    """Los eventos en el orden en que se cuentan (sección 8.3).

    - Formato 1: por seq. Un seq repetido es el mismo evento escrito dos veces: se queda el primero
      (con with_duplicates se devuelven todos, para enseñarlos).
    - Sin seq: por timestamp, con el orden del JSON como desempate. Si alguno no trae una hora
      válida no se puede ordenar sin suponer: queda el orden del JSON.
    """
    events = list(events)
    seqs = [seq_of(e) for e in events]
    if events and all(seq is not None for seq in seqs):
        result = [e for _, _, e in sorted(zip(seqs, range(len(events)), events), key=lambda t: (t[0], t[1]))]
        if with_duplicates:
            return result
        seen, unique = set(), []
        for event in result:
            if seq_of(event) not in seen:
                seen.add(seq_of(event))
                unique.append(event)
        return unique
    stamps = [parse_utc(e.get("timestamp")) for e in events]
    if any(stamp is None for stamp in stamps):
        return events
    return [e for _, _, e in sorted(zip(stamps, range(len(events)), events), key=lambda t: (t[0], t[1]))]


def event_rows(scenario):
    """Los eventos de un escenario en el orden en que se cuentan, con lo que decide cada uno.

    [{order, index, at, event, result, selected, counted, first, unit, duplicate, deviation}]:
    result es solved o correct; counted, si entra en N; first, si es la primera decisión de su
    módulo o receptáculo; duplicate, si repite el seq de otro; deviation, la d de E3C.
    """
    meta = scenario.meta
    key = "solved" if meta.events_key == "attempts" else "correct"
    original = {id(e): i for i, e in enumerate(scenario.events, start=1)}
    rows, seen, seqs = [], set(), set()
    for order, event in enumerate(ordered(scenario.events, with_duplicates=True), start=1):
        seq = seq_of(event)
        duplicate = seq is not None and seq in seqs
        seqs.add(seq)
        result = outcome(event, key)
        selected = is_selected(event) if meta.number == 2 else None
        counted = scenario.started and result is not None and selected is not False and not duplicate
        unit = str(event.get(meta.unit_key) or "").strip() if meta.unit_key else ""
        first = None
        if unit and counted:
            first = unit not in seen
            seen.add(unit)
        rows.append({"order": order, "index": original[id(event)], "at": parse_utc(event.get("timestamp")),
                     "event": event, "result": result, "selected": selected, "counted": counted,
                     "first": first, "unit": unit, "duplicate": duplicate, "seq": seq,
                     "deviation": deviation(event) if meta.number == 3 else None})
    return rows


def first_position(outcomes):
    """K: posición (desde 1) del primer 1, o None."""
    return next((i for i, ok in enumerate(outcomes, start=1) if ok == 1), None)


def first_by_unit(events, unit_key):
    """{módulo o receptáculo: 1 o 0} con el resultado de su primera decisión evaluable."""
    first = {}
    for event in events:
        ok, unit = outcome(event, "correct"), str(event.get(unit_key) or "").strip()
        if ok is not None and unit:
            first.setdefault(unit, ok)
    return first


def by_unit(events, unit_key):
    """[{unit, N, F, PF, first}] por módulo o receptáculo, en orden de aparición."""
    first = first_by_unit(events, unit_key)
    units = {}
    for event in events:
        ok, unit = outcome(event, "correct"), str(event.get(unit_key) or "").strip()
        if ok is None or not unit:
            continue
        entry = units.setdefault(unit, {"unit": unit, "N": 0, "F": 0})
        entry["N"] += 1
        entry["F"] += 1 - ok
    for entry in units.values():
        entry["PF"] = percent(entry["F"], entry["N"])
        entry["first"] = first.get(entry["unit"])
    return list(units.values())


def _plan(event):
    """Secuencia, repeticiones y objeto de una ejecución, o None si falta alguno (E3B)."""
    sequence, repetitions = event.get("sequence"), as_int(event.get("repetitions"))
    item = str(event.get("itemType") or "").strip()
    if not isinstance(sequence, list) or not sequence or repetitions is None or not item:
        return None
    return tuple(str(b) for b in sequence), repetitions, item


def plan_changes(events):
    """E3B: (C, pares evaluables, pares excluidos). C es None si no hay pares evaluables."""
    plans = [_plan(e) for e in events]
    pairs = list(zip(plans, plans[1:]))
    evaluable = [(a, b) for a, b in pairs if a is not None and b is not None]
    changes = sum(1 for a, b in evaluable if a != b) if evaluable else None
    return changes, len(evaluable), len(pairs) - len(evaluable)


def deviation(event):
    """E3C: d = repetitions − remaining de una ejecución, o None si falta el tipo o algún número."""
    repetitions, left = as_int(event.get("repetitions")), as_int(event.get("remaining"))
    if repetitions is None or left is None or left < 0 or not str(event.get("itemType") or "").strip():
        return None
    return repetitions - left


def adjustment(events, required, completed):
    """E3C: (ajustadas, evaluables, mediana de |d|, óptima).

    Óptima es una ejecución por cada tipo de itemsRequired, todas con d = 0. Solo se valora en un
    escenario completado y con itemsRequired; si no, None.
    """
    deviations = [deviation(e) for e in events]
    evaluable = [d for d in deviations if d is not None]
    median = describe(abs(d) for d in evaluable)["median"]
    optimal = None
    types = [str(r.get("itemType") or "").strip() for r in required or () if isinstance(r, dict)]
    if completed and types:
        played = [str(e.get("itemType") or "").strip() for e in events]
        optimal = int(len(events) == len(types) and sorted(played) == sorted(types)
                      and all(d == 0 for d in deviations))
    return sum(1 for d in evaluable if d == 0), len(evaluable), median, optimal


def measure(run, number):
    """Las métricas de una sesión en un escenario. Lo que no aplica o no se puede calcular, None."""
    scenario, meta = run.scenarios[number], SCENARIOS[number]
    row = dict.fromkeys(("G", "seconds", "recorded", "N", "K", "F", "PF", "unsolved", "A", "M", "P1",
                         "C", "pairs", "pairsExcluded", "control", "consistent", "required", "reasons",
                         "adjusted", "adjustEvaluable", "adjustShare", "adjustMedian", "optimal"))
    row.update(run=run, number=number, meta=meta, started=scenario.started, completed=scenario.completed,
               timedOut=scenario.timed_out if "timedOut" in scenario.raw else None,
               endReason=scenario.end_reason, pausedSeconds=scenario.paused_seconds,
               G_why="", time_why="", units=[], events=[],
               counters={key: scenario.counter(key) for key in meta.counters},
               pillars=pillars.distribution(scenario), performance=None)

    # MC1 · logro final (sección 2.1)
    if not scenario.started:
        row["G_why"] = "no iniciado"
    elif scenario.completed:
        row["G"] = 1
    elif scenario.timed_out or scenario.end_reason in ("timedOut", "abandoned"):
        # La sala agotó su tiempo o el jugador la dejó: resultado final
        row["G"] = 0
    elif scenario.end_reason == "appClosed":
        row["G_why"] = "interrupción técnica"
    elif run.format_version is None and run.ended_at:
        # Antes del formato 1 no hay endReason: una sesión cerrada con el escenario a medias es un resultado
        row["G"] = 0
    else:
        row["G_why"] = "sin cierre confirmado"

    # MC2 · tiempo registrado (sección 2.2): se enseña siempre; a MC2 solo pasa si es fiable
    codes = {issue.code for issue in run.issues if issue.scenario == number}
    row["recorded"] = scenario.total_seconds if scenario.started else None
    if not scenario.started:
        row["time_why"] = "no iniciado"
    elif not scenario.completed:
        row["time_why"] = "tiempo agotado" if scenario.timed_out else "no completado"
    elif not scenario.total_seconds:
        row["time_why"] = "sin tiempo registrado"
    elif codes & TIME_ISSUES.keys():
        row["time_why"] = "sin validar: " + "; ".join(why for code, why in TIME_ISSUES.items() if code in codes)
    else:
        row["seconds"] = scenario.total_seconds

    if not scenario.started:
        return row

    events = ordered(scenario.events)
    if number == 2:
        events = [e for e in events if is_selected(e)]  # las deselecciones no son decisiones
    row["events"] = events

    if meta.events_key == "attempts":
        # E1A / E3A
        solved = [ok for ok in (outcome(e, "solved") for e in events) if ok is not None]
        row["N"], row["K"] = len(solved), first_position(solved)
        if number == 1:
            # E1B
            row["F"] = solved.count(0)
            row["PF"] = percent(row["F"], row["N"])
            # E1C: motivo de cada ejecución fallida, si el JSON lo trae (formato 1)
            failed = [e for e in events if outcome(e, "solved") == 0]
            if any("failReason" in e for e in events):
                reasons = Counter(str(e.get("failReason") or "").strip() for e in failed)
                row["reasons"] = {key: reasons.get(key, 0) for key in FAIL_REASONS}
                row["reasons"]["unknown"] = sum(n for key, n in reasons.items() if key not in FAIL_REASONS)
        else:
            # E3A–E3C; las ejecuciones sin resolución registrada se cuentan, sin tasa
            row["unsolved"] = solved.count(0)
            row["C"], row["pairs"], row["pairsExcluded"] = plan_changes(events)
            row["adjusted"], row["adjustEvaluable"], row["adjustMedian"], row["optimal"] = adjustment(
                events, scenario.required("itemsRequired"), scenario.completed)
            row["adjustShare"] = percent(row["adjusted"], row["adjustEvaluable"])
    else:
        # E2A–E2C / E4A–E4C
        outcomes = [ok for ok in (outcome(e, "correct") for e in events) if ok is not None]
        row["N"], row["F"] = len(outcomes), outcomes.count(0)
        row["PF"] = percent(row["F"], row["N"])
        first = first_by_unit(events, meta.unit_key)
        row["M"], row["A"] = len(first), sum(first.values())
        row["P1"] = percent(row["A"], row["M"])
        row["units"] = by_unit(events, meta.unit_key)
        listed = scenario.required(REQUIRED[number])
        row["required"] = len(listed) if listed else len(MODULES) if number == 2 else None

    # Control de consistencia: F frente al contador de la aplicación (sección 8.4)
    control = CONTROL.get(number)
    if control and row["F"] is not None:
        row["control"] = row["counters"].get(control)
        row["consistent"] = None if row["control"] is None else row["control"] == row["F"]

    # E1J2 a E4J2. En el escenario 2 los Probar van en attempts, aparte de las selecciones
    tests = scenario.raw.get("attempts") if number == 2 else None
    tests = ordered(t for t in tests if isinstance(t, dict)) if isinstance(tests, list) else []
    row["performance"] = indicators.performance(row, run.difficulty, tests, scenario.required("itemsRequired"))
    return row


# ── Resumen de un grupo (sección 9.2) ─────────────────────────────────────────

def describe(values):
    """n, mediana, mínimo, máximo y media de los valores que hay. Sin valores, todo None menos n."""
    values = sorted(v for v in values if v is not None)
    n = len(values)
    if not n:
        return {"n": 0, "median": None, "min": None, "max": None, "mean": None, "sum": None}
    middle = n // 2
    median = values[middle] if n % 2 else (values[middle - 1] + values[middle]) / 2
    return {"n": n, "median": median, "min": values[0], "max": values[-1], "mean": sum(values) / n,
            "sum": sum(values)}


def _rate(rows, part, whole, rate):
    """Un porcentaje de grupo de las dos maneras: promedio de los individuales y global Σ/Σ."""
    usable = [r for r in rows if r[whole]]
    total_part, total_whole = sum(r[part] for r in usable), sum(r[whole] for r in usable)
    return {"sessions": len(usable), "mean": describe(r[rate] for r in usable)["mean"],
            "part": total_part, "whole": total_whole, "global": percent(total_part, total_whole),
            "spread": describe(r[rate] for r in usable)}


def _units(rows, unit_key, expected=()):
    """Desglose por módulo o receptáculo sumando las sesiones."""
    found = {unit: {"unit": unit, "sessions": 0, "N": 0, "F": 0, "A": 0} for unit in expected}
    for row in rows:
        for entry in row["units"]:
            unit = found.setdefault(entry["unit"], {"unit": entry["unit"], "sessions": 0, "N": 0, "F": 0, "A": 0})
            unit["sessions"] += 1
            unit["N"] += entry["N"]
            unit["F"] += entry["F"]
            unit["A"] += entry["first"] or 0
    for unit in found.values():
        unit["PF"] = percent(unit["F"], unit["N"])
        unit["P1"] = percent(unit["A"], unit["sessions"])
    return list(found.values())


def summary(runs, number):
    """El resumen de un escenario para un grupo de sesiones de una misma dificultad."""
    meta = SCENARIOS[number]
    rows = [measure(run, number) for run in runs]
    started = [r for r in rows if r["started"]]
    evaluable = [r for r in rows if r["G"] is not None]
    completed = sum(r["G"] for r in evaluable)
    result = {
        "meta": meta, "number": number, "rows": rows, "sessions": len(rows), "started": len(started),
        "codes": BY_SCENARIO[number],
        "MC1": {"C": completed, "n": len(evaluable), "PG": percent(completed, len(evaluable)),
                "timedOut": sum(1 for r in evaluable if r["timedOut"]),
                "excluded": Counter(r["G_why"] for r in rows if r["G"] is None)},
        "MC2": {**describe(r["seconds"] for r in rows),
                "excluded": Counter(r["time_why"].split(":")[0] for r in started if r["seconds"] is None)},
        "N": describe(r["N"] for r in started),
        "counters": {key: describe(r["counters"].get(key) for r in started) for key in meta.counters},
        "pillars": pillars.group(r["pillars"] for r in rows),
        "performance": indicators.group(rows, number, runs[0].difficulty if runs else None),
    }
    if meta.events_key == "attempts":
        result["K"] = {**describe(r["K"] for r in started),
                       "without": sum(1 for r in started if r["K"] is None)}
    if number in CONTROL:
        result["F"] = _rate(started, "F", "N", "PF")
        checked = [r for r in started if r["consistent"] is not None]
        result["consistency"] = {"control": CONTROL[number], "checked": len(checked),
                                 "match": sum(1 for r in checked if r["consistent"])}
    if number == 1:
        with_reasons = [r for r in started if r["reasons"] is not None]
        result["reasons"] = {"sessions": len(with_reasons),
                             **{key: sum(r["reasons"][key] for r in with_reasons)
                                for key in (*FAIL_REASONS, "unknown")}}
    if number == 3:
        evaluable_adjust = [r for r in started if r["adjustEvaluable"]]
        valued = [r for r in started if r["optimal"] is not None]
        result["E3C"] = {"sessions": len(evaluable_adjust),
                         "adjusted": sum(r["adjusted"] for r in evaluable_adjust),
                         "evaluable": sum(r["adjustEvaluable"] for r in evaluable_adjust),
                         "share": _rate(evaluable_adjust, "adjusted", "adjustEvaluable", "adjustShare")
                         if evaluable_adjust else None,
                         "median": describe(r["adjustMedian"] for r in evaluable_adjust),
                         "optimal": sum(r["optimal"] for r in valued), "valued": len(valued)}
        result["unsolved"] = describe(r["unsolved"] for r in started)
        result["C"] = {**describe(r["C"] for r in started),
                       "pairs": sum(r["pairs"] or 0 for r in started),
                       "excluded": sum(r["pairsExcluded"] or 0 for r in started),
                       "without": sum(1 for r in started if r["C"] is None)}
    if meta.unit_key:
        result["P1"] = _rate(started, "A", "M", "P1")
        # Lo que pide la versión viene en el JSON (formato 1). Si no, en E4 son los receptáculos
        # que cubrió quien completó el nivel
        solved = [r["M"] for r in started if r["G"] == 1 and r["M"]]
        inferred = max(solved) if solved else None
        requireds = {r["required"] or inferred for r in started} - {None}
        result["P1"]["required"] = requireds.pop() if len(requireds) == 1 else None
        result["P1"]["full"] = sum(1 for r in started if (r["required"] or inferred) and r["M"] == (r["required"] or inferred))
        result["units"] = _units(started, meta.unit_key, MODULES if number == 2 else ())
    return result


# ── Tarjetas del panel ────────────────────────────────────────────────────────

NO_DATA = "sin dato"


def fmt(value, decimals=1):
    """Número con coma decimal; sin decimales si es entero. None es «sin dato»."""
    if value is None:
        return NO_DATA
    if isinstance(value, int) or float(value).is_integer() and decimals <= 1:
        return str(int(value))
    return f"{value:.{decimals}f}".replace(".", ",")


def fmt_pct(value):
    return NO_DATA if value is None else f"{fmt(value)} %"


def _spread(stats, unit=""):
    if not stats["n"]:
        return NO_DATA
    return f"{fmt(stats['min'])}{unit} a {fmt(stats['max'])}{unit}"


def _reasons(counter):
    return ", ".join(f"{n} {why}" for why, n in counter.most_common()) or "ninguna"


def _card(code, value, note, lines=(), ratio=None):
    definition = DEFINITIONS[code]
    return {"code": code, "name": definition.name, "hint": definition.rule, "fields": definition.fields,
            "value": value, "note": note, "lines": list(lines), "ratio": ratio}


def _rate_card(code, rate, what, consistency=None):
    lines = [("Global ΣF/ΣN", f"{fmt_pct(rate['global'])} ({rate['part']} de {rate['whole']})"),
             ("Rango individual", _spread(rate["spread"], " %"))]
    if consistency:
        lines.append((f"F = {consistency['control']}",
                      f"{consistency['match']} de {consistency['checked']}" if consistency["checked"]
                      else "el JSON no trae el contador"))
    return _card(code, fmt_pct(rate["mean"]), f"promedio de los F/N de {rate['sessions']} sesiones con {what}",
                 lines, ratio=rate["mean"] / 100 if rate["mean"] is not None else None)


def _first_card(code, rate, units):
    required = rate["required"]
    coverage = (f"{rate['full']} sesiones con los {required} {units}" if required
                else "sin sesión completada que marque cuántos hay")
    return _card(code, fmt_pct(rate["mean"]), f"promedio de los A/M de {rate['sessions']} sesiones",
                 [("Global ΣA/ΣM", f"{fmt_pct(rate['global'])} ({rate['part']} de {rate['whole']})"),
                  ("Rango individual", _spread(rate["spread"], " %")),
                  ("Cobertura", coverage)],
                 ratio=rate["mean"] / 100 if rate["mean"] is not None else None)


def _counter_lines(s, keys):
    """Los contadores de la aplicación que trae el JSON, cada uno por separado."""
    lines = []
    for key in keys:
        stats = s["counters"][key]
        if stats["n"]:
            lines.append((key, f"total {fmt(stats['sum'])} · mediana {fmt(stats['median'])} · "
                               f"{_spread(stats)}"))
    return lines or [("Contadores de la aplicación", "el JSON no trae ninguno")]


def _reason_lines(reasons):
    if not reasons["sessions"]:
        return [("Motivos de fallo", "el JSON no trae failReason")]
    lines = [(f"Fallos · {label}", fmt(reasons[key])) for key, label in FAIL_REASONS.items()]
    if reasons["unknown"]:
        lines.append(("Fallos sin motivo", fmt(reasons["unknown"])))
    return lines


def _adjust_card(e3c, counters):
    share = e3c["share"]
    if not share:
        return _card("E3C", NO_DATA, "ninguna ejecución con tipo de objeto y objetos restantes", counters)
    lines = [("Global", f"{fmt_pct(share['global'])} ({e3c['adjusted']} de {e3c['evaluable']} ejecuciones)"),
             ("Mediana de |d|", f"{fmt(e3c['median']['median'])} · {_spread(e3c['median'])}"),
             ("Resolución óptima", f"{e3c['optimal']} de {e3c['valued']} sesiones" if e3c["valued"]
              else "sin itemsRequired o sin completar")]
    return _card("E3C", fmt_pct(share["mean"]), f"promedio de ejecuciones ajustadas (d = 0) en {e3c['sessions']} sesiones",
                 lines + counters, ratio=share["mean"] / 100 if share["mean"] is not None else None)


def cards(s):
    """Las cinco tarjetas de un escenario: MC1, MC2 y sus tres métricas."""
    number, mc1, mc2 = s["number"], s["MC1"], s["MC2"]
    result = [
        _card("MC1", fmt_pct(mc1["PG"]), f"{mc1['C']} de {mc1['n']} sesiones evaluables completaron",
              [("Tiempo agotado", f"{mc1['timedOut']} de {mc1['n']}"),
               ("Fuera del denominador", _reasons(mc1["excluded"]))],
              ratio=mc1["PG"] / 100 if mc1["PG"] is not None else None),
        _card("MC2", f"{fmt(mc2['median'])} s" if mc2["n"] else NO_DATA,
              f"mediana de {mc2['n']} tiempos validados",
              [("En minutos", f"{fmt(mc2['median'] / 60, 2)} min" if mc2["n"] else NO_DATA),
               ("Rango", _spread(mc2, " s")),
               ("Sin tiempo validado", _reasons(mc2["excluded"]))]),
    ]
    n, k = s["N"], s.get("K")
    errors = [c for c in s["meta"].counters if c.startswith("error")]
    if number == 1:
        result += [
            _card("E1A", fmt(k["median"]), f"mediana de K en {k['n']} sesiones con resolución",
                  [("Promedio de K", fmt(k["mean"])), ("Rango de K", _spread(k)),
                   ("Sin resolución (sin K)", f"{k['without']} de {s['started']}"),
                   ("Ejecuciones N", f"mediana {fmt(n['median'])} · {_spread(n)}")]),
            _rate_card("E1B", s["F"], "ejecuciones", s["consistency"]),
            _card("E1C", "", "ejecuciones fallidas por motivo y contadores de la aplicación, por separado",
                  _reason_lines(s["reasons"]) + _counter_lines(s, errors)),
        ]
    elif number == 3:
        c = s["C"]
        result += [
            _card("E3A", fmt(k["median"]), f"mediana de K en {k['n']} sesiones con resolución",
                  [("Promedio de K", fmt(k["mean"])), ("Rango de K", _spread(k)),
                   ("Sin resolución (sin K)", f"{k['without']} de {s['started']}"),
                   ("Ejecuciones N", f"mediana {fmt(n['median'])} · {_spread(n)}"),
                   ("Sin resolución registrada", f"mediana {fmt(s['unsolved']['median'])} por sesión")]),
            _card("E3B", fmt(c["median"]), f"mediana de C en {c['n']} sesiones con pares evaluables",
                  [("Rango de C", _spread(c)), ("Pares evaluables", str(c["pairs"])),
                   ("Pares excluidos", str(c["excluded"])),
                   ("Sesiones sin pares evaluables", f"{c['without']} de {s['started']}")]),
            _adjust_card(s["E3C"], _counter_lines(s, ["failedAttempts", *errors])),
        ]
    else:
        units = "módulos" if number == 2 else "receptáculos"
        what = "selecciones" if number == 2 else "colocaciones"
        result += [
            _card(f"E{number}A", fmt(n["median"]), f"mediana de N ({what}) por sesión",
                  [("Rango", _spread(n)), ("Total", fmt(n["sum"]))]
                  + (_counter_lines(s, ["chipsGrabbed", "chipsReleased"]) if number == 4 else [])),
            _rate_card(f"E{number}B", s["F"], what, s["consistency"]),
            _first_card(f"E{number}C", s["P1"], units),
        ]
    return result
