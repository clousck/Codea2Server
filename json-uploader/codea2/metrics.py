"""Métricas de desempeño de CODEA2, calculadas solas a partir de cada JSON.

Siguen «Métricas de desempeño por escenario de CODEA2. Fórmulas, variables y ejemplos de
cálculo» del 01/12/2026, para el JSON del formato 1. Todas salen del registro: MC1–MC3, las
métricas de cada escenario (E1A–E1C, E2A–E2F, E3A–E3D y E3Q, E4A–E4C) y los porcentajes de
desempeño vinculados a los pilares (IPA1, ITD2, IPA3, IC4; la descomposición es NM).

Reglas de la sección 3, en el mismo orden:
1. La unidad es una sesión en un escenario y una dificultad; se resume también por versión.
2. Solo true/false y 1/0 son resultados interpretables; un texto, un nulo o un número distinto no.
3. Dentro de cada flujo, una copia con el mismo seq y el mismo contenido cuenta una vez. Mismo seq
   con otro contenido es un conflicto: lo que se calcula con ese flujo queda NC.
4. Se ordena por timestamp, con seq y la posición en el JSON como desempate. Si el orden por seq
   cambiaría una primera respuesta (K, E2C, E2E, E3Q, E4C), ese indicador es NC. Un resultado que
   falta antes de la primera respuesta tampoco se salta.
5. En el formato 1, un selected ausente o inválido no es una selección efectiva.
6. Cada fracción guarda numerador y denominador. Con denominador cero, NC; un contador o una lista
   ausentes no son cero.
7. Los escenarios completos y los parciales se informan por separado.
8. MC2 es totalSeconds tal cual: los avisos del cronómetro se enseñan, pero no lo corrigen.
9. solutionPercent ya va de 0 a 100: no se multiplica ni se reconstruye. -1 significa que el nivel no
   tiene la solución cargada: NC, nunca 0 %. Llega sin redondear (66.6666641) y se redondea al final.
10. Se redondea al final a un decimal. Los pilares van por escenario y nunca se promedian entre
    escenarios distintos.

Estados sin valor numérico: NA (no aplica: la parte viene prefijada), NM (el JSON no lo mide) y
NC (no calculable: faltan datos, hay un conflicto o el denominador es cero).
"""

from collections import Counter
from dataclasses import dataclass

from .checks import seq_of
from .model import SCENARIOS, as_float, as_int, is_selected, parse_utc


@dataclass(frozen=True)
class Definition:
    code: str
    name: str
    fields: str  # campos del JSON
    rule: str  # fórmula y regla, en corto


DEFINITIONS = {
    "MC1": Definition("MC1", "Finalización del escenario", "started, completed, timedOut, endReason",
                      "PG = 100 × C / S. C: sesiones que lo completaron; S: sesiones que lo iniciaron con resultado "
                      "final interpretable. Las interrupciones técnicas y los no iniciados se informan aparte."),
    "MC2": Definition("MC2", "Tiempo registrado", "totalSeconds",
                      "Tmin = t / 60, con t = totalSeconds del escenario. Duración registrada, no tiempo de "
                      "razonamiento; completos y parciales por separado."),
    "MC3": Definition("MC3", "Cobertura de la actividad", "modulesRequired / socketsRequired, selections, placements",
                      "Pcob = 100 × Mobs / Mreq. Mreq: identificadores requeridos distintos; Mobs: requeridos con al "
                      "menos una selección efectiva (E2) o una colocación (E4)."),
    "E1A": Definition("E1A", "Ejecuciones y primera resolución", "attempts[].solved, timestamp",
                      "N: ejecuciones con solved 0 o 1. K: posición de la primera con solved = 1, incluida."),
    "E1B": Definition("E1B", "Exactitud y porcentaje de fallos", "attempts[].solved, failedAttempts",
                      "PA = 100 × A / N; PF = 100 × F / N; N = A + F. F se contrasta con failedAttempts."),
    "E1C": Definition("E1C", "Errores por tipo", "errorCollisionBot, errorInvalidUse",
                      "Ecol = errorCollisionBot; Euso = errorInvalidUse. Por separado, sin sumarlos a los fallos."),
    "E2A": Definition("E2A", "Selecciones efectivas", "selections[].selected, module",
                      "Nsel: entradas con selected = 1. Las deselecciones no cuentan."),
    "E2B": Definition("E2B", "Exactitud y porcentaje de error", "selections[].selected, correct, wrongSelections",
                      "PA = 100 × A / N; PF = 100 × F / N, entre las selecciones efectivas con correct 0 o 1. F se "
                      "contrasta con wrongSelections."),
    "E2C": Definition("E2C", "Primer acierto por módulo", "selections[].module, selected, correct, timestamp",
                      "P1 = 100 × A1 / M. M: módulos cuya primera selección efectiva tiene resultado; A1: los que "
                      "acertaron en ella."),
    "E2D": Definition("E2D", "Pruebas de reparación resueltas", "attempts[].module, solved, failedAttempts",
                      "Ppr = 100 × Apr / Npr, entre los Probar con solved 0 o 1 de un módulo requerido. Fpr se "
                      "contrasta con failedAttempts."),
    "E2E": Definition("E2E", "Módulos resueltos en el primer Probar", "attempts[].module, solved, seq, timestamp",
                      "Ppr1 = 100 × Apr1 / Mpr. Mpr: módulos requeridos cuya primera prueba tiene resultado; Apr1: "
                      "los resueltos en ella."),
    "E2F": Definition("E2F", "Módulos requeridos resueltos", "modulesRequired, attempts[].module, solved",
                      "Pmod = 100 × Rmod / Mreq. Rmod: módulos requeridos con al menos un Probar resuelto."),
    "E3A": Definition("E3A", "Ejecuciones y primera resolución", "attempts[].solved, timestamp",
                      "N: ejecuciones con solved 0 o 1. K: posición de la primera con solved = 1. Un 0 no es un "
                      "fallo de la aplicación."),
    "E3B": Definition("E3B", "Cambios del plan", "attempts[].sequence, repetitions, itemType",
                      "C = suma de d en los pares consecutivos comparables; d = 1 si cambia la secuencia, las "
                      "repeticiones o el objeto."),
    "E3C": Definition("E3C", "Errores registrados por la aplicación", "errorCollisionBot, errorInvalidCommand",
                      "Ecol = errorCollisionBot; Einv = errorInvalidCommand. Por separado; solved = 0 no es un "
                      "contador de errores. En el brazo Ecol vale siempre 0: es un 0 real, el brazo no puede chocar."),
    "E3Q": Definition("E3Q", "Calidad de la solución construida", "attempts[].solutionPercent",
                      "Q = solutionPercent de la primera ejecución de la parte editable. En dificultad básica la "
                      "parte viene prefijada: NA."),
    "E3D": Definition("E3D", "Fases requeridas completadas", "itemsRequired, attempts[].itemType, phaseCompleted",
                      "Pfase = 100 × Rfase / Hreq. Hreq: tipos de objeto requeridos; Rfase: los que tienen una "
                      "ejecución con phaseCompleted = 1."),
    "E4A": Definition("E4A", "Colocaciones evaluables", "placements[].correct, socket",
                      "N: colocaciones con correct 0 o 1. Agarrar o soltar no cuenta."),
    "E4B": Definition("E4B", "Exactitud y porcentaje de error", "placements[].correct, wrongPlacements",
                      "PA = 100 × A / N; PF = 100 × F / N. F se contrasta con wrongPlacements."),
    "E4C": Definition("E4C", "Primer acierto por receptáculo", "placements[].socket, correct, timestamp",
                      "P1 = 100 × A1 / M. M: receptáculos cuya primera colocación tiene resultado; A1: los que "
                      "acertaron en ella."),
}

# Las métricas de cada escenario, en el orden del documento: comunes y propias
COMMON = {1: ("MC1", "MC2"), 2: ("MC1", "MC2", "MC3"), 3: ("MC1", "MC2"), 4: ("MC1", "MC2", "MC3")}
OWN = {1: ("E1A", "E1B", "E1C"), 2: ("E2A", "E2B", "E2C", "E2D", "E2E", "E2F"),
       3: ("E3A", "E3B", "E3C", "E3Q", "E3D"), 4: ("E4A", "E4B", "E4C")}

# Contadores de error de E1C y E3C. Los de los JSON anteriores al formato 1 se enseñan si vienen
ERRORS = {1: ("errorCollisionBot", "errorInvalidUse", "errorInvalidCommand", "errorIncompleteSequence"),
          3: ("errorCollisionBot", "errorInvalidCommand")}

# El contador de la aplicación con que se contrasta cada F (secciones 5.2, 6.2, 6.4 y 8.2)
CONTROL = {"E1B": "failedAttempts", "E2B": "wrongSelections", "E2D": "failedAttempts", "E4B": "wrongPlacements"}

# Los tres módulos de la reparación, si un JSON anterior al formato 1 no trae modulesRequired
MODULES = ("enfriamiento", "generadores", "motores")
REQUIRED = {2: "modulesRequired", 4: "socketsRequired"}

# Los conteos y valores sueltos de cada escenario
VALUE_KEYS = {1: ("N", "K"), 2: ("Nsel",), 3: ("N", "K", "unsolved", "C", "Q"), 4: ("N",)}

# Las métricas que son una fracción, y cómo se llaman su numerador y su denominador
FRACTIONS = {"MC3": ("Mobs", "Mreq"), "E1B": ("A", "N"), "E2B": ("A", "N"), "E2C": ("A1", "M"),
             "E2D": ("Apr", "Npr"), "E2E": ("Apr1", "Mpr"), "E2F": ("Rmod", "Mreq"), "E3D": ("Rfase", "Hreq"),
             "E4B": ("A", "N"), "E4C": ("A1", "M")}

# Sección 9: el indicador de cada escenario y los pilares a los que se vincula
PILLARS = {"D": "Descomposición", "TD": "Toma de decisiones", "PA": "Pensamiento algorítmico",
           "RP": "Reconocimiento de patrones"}
PILLAR_INDICATORS = {
    1: ("IPA1", "E1B", ("PA",), "Acierto de las ejecuciones (PA de E1B)"),
    2: ("ITD2", "E2B", ("TD",), "Acierto de las selecciones efectivas (PA de E2B)"),
    3: ("IPA3", "E3Q", ("PA",), "Calidad de la primera ejecución editable (Q de E3Q)"),
    4: ("IC4", "E4B", ("TD", "RP"), "Acierto de las colocaciones (PA de E4B), un único indicador compartido"),
}

FAIL_REASONS = {"collision": "Colisión", "invalidUse": "Uso inválido", "incompleteSequence": "Secuencia incompleta",
                "other": "Otro"}

# Avisos del cronómetro. Desde el documento del 01/12/2026 no corrigen MC2: se enseñan como contexto
TIME_ISSUES = {
    "evento_antes": "un evento anterior al inicio del reto",
    "evento_despues": "un evento posterior al fin del escenario",
    "tiempo_distinto": "totalSeconds supera al reloj",
    "tiempo_incoherente": "totalSeconds no cuadra con inicio del reto, fin y pausas",
    "duracion_mayor": "un evento dura más que el escenario",
    "pausa_abierta": "se guardó con una pausa sin cerrar",
}

NA, NM, NC = "NA", "NM", "NC"


def percent(part, whole):
    """part / whole × 100 con un decimal, o None sin denominador."""
    return round(100 * part / whole, 1) if whole else None


def outcome(event, key):
    """1 o 0 si key es true/false o 1/0 (regla 2); None en cualquier otro caso."""
    value = event.get(key)
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, float)) and value in (0, 1):
        return int(value)
    return None


def fraction(part, whole, why=""):
    """Una fracción: numerador, denominador, porcentaje y, si no hay porcentaje, por qué."""
    if why:
        return {"part": None, "whole": None, "pct": None, "why": why}
    if not whole:
        return {"part": part, "whole": whole, "pct": None, "why": f"{NC}: denominador cero"}
    return {"part": part, "whole": whole, "pct": percent(part, whole), "why": ""}


def status(why):
    """NA, NM o NC de un motivo, o vacío."""
    head = why.split(":")[0] if why else ""
    return head if head in (NA, NM, NC) else ""


# ── Flujos: identidad y orden de los eventos (reglas 3 y 4) ───────────────────

@dataclass
class Flow:
    events: list  # sin copias, en el orden en que se cuentan
    by_seq: list | None  # los mismos, por seq, para comprobar las primeras respuestas
    duplicates: int
    conflicts: set
    original: dict  # id(evento) → posición en el JSON, desde 1
    copies: list  # las entradas que no cuentan: copias y conflictos

    @property
    def why(self):
        return f"{NC}: seq repetido con otro contenido ({', '.join(map(str, sorted(self.conflicts)))})" \
            if self.conflicts else ""


def flow(events):
    events = [e for e in events if isinstance(e, dict)] if isinstance(events, list) else []
    original = {id(e): i for i, e in enumerate(events, start=1)}
    seqs = [seq_of(e) for e in events]
    with_seq = bool(events) and all(seq is not None for seq in seqs)
    unique, copies, duplicates, conflicts, seen = [], [], 0, set(), {}
    for event in events:
        seq = seq_of(event) if with_seq else None
        if seq is not None and seq in seen:
            if seen[seq] == event:
                duplicates += 1
            else:
                conflicts.add(seq)
            copies.append(event)
            continue
        if seq is not None:
            seen[seq] = event
        unique.append(event)
    stamps = {id(e): parse_utc(e.get("timestamp")) for e in unique}
    if unique and all(stamps.values()):
        ordered_events = sorted(unique, key=lambda e: (stamps[id(e)], seq_of(e) or 0, original[id(e)]))
    elif with_seq:
        ordered_events = sorted(unique, key=lambda e: (seq_of(e), original[id(e)]))
    else:
        ordered_events = unique
    by_seq = sorted(unique, key=lambda e: (seq_of(e), original[id(e)])) if with_seq else None
    return Flow(ordered_events, by_seq, duplicates, conflicts, original, copies)


def ordered(events):
    """Los eventos sin copias y en el orden en que se cuentan."""
    return flow(events).events


def first_response(compute, data):
    """compute(eventos) con el orden de conteo; NC si el orden por seq daría otro resultado (regla 4)."""
    value = compute(data.events)
    if data.by_seq is not None and compute(data.by_seq) != value:
        return None, f"{NC}: el orden por timestamp y el orden por seq no coinciden en la primera respuesta"
    return value, ""


# ── Piezas de cálculo ─────────────────────────────────────────────────────────

def _first_solved(events):
    """(K,) con la posición de la primera ejecución resuelta, o ("missing",) si falta un resultado antes."""
    position = 0
    for event in events:
        result = outcome(event, "solved")
        if result is None:
            return ("missing",)
        position += 1
        if result == 1:
            return (position,)
    return (None,)


def first_by_unit(events, unit_key, result_key):
    """{unidad: 1 o 0} con la primera acción de cada módulo o receptáculo. Si a esa primera le falta
    el resultado, la unidad queda sin puntuación inicial: no se busca una posterior."""
    first, seen = {}, set()
    for event in events:
        unit = str(event.get(unit_key) or "").strip()
        if not unit or unit in seen:
            continue
        seen.add(unit)
        result = outcome(event, result_key)
        if result is not None:
            first[unit] = result
    return first


def by_unit(events, unit_key):
    """[{unit, N, F, PF, first}] por módulo o receptáculo, en orden de aparición."""
    first = first_by_unit(events, unit_key, "correct")
    units = {}
    for event in events:
        result, unit = outcome(event, "correct"), str(event.get(unit_key) or "").strip()
        if result is None or not unit:
            continue
        entry = units.setdefault(unit, {"unit": unit, "N": 0, "F": 0})
        entry["N"] += 1
        entry["F"] += 1 - result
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
    """E3B: (C, pares comparables, pares excluidos). C es None si no hay pares comparables."""
    plans = [_plan(e) for e in events]
    pairs = list(zip(plans, plans[1:]))
    evaluable = [(a, b) for a, b in pairs if a is not None and b is not None]
    changes = sum(1 for a, b in evaluable if a != b) if evaluable else None
    return changes, len(evaluable), len(pairs) - len(evaluable)


def required_ids(scenario, number, format_one):
    """Identificadores requeridos distintos y no vacíos, o None si la lista falta o está vacía."""
    listed = scenario.raw.get(REQUIRED[number])
    if not isinstance(listed, list):
        return list(MODULES) if number == 2 and not format_one else None
    ids = []
    for item in listed:
        item = str(item or "").strip()
        if item and item not in ids:
            ids.append(item)
    return ids or None


def effective(event, format_one):
    """Si una entrada de selections es una selección efectiva (regla 5)."""
    if format_one:
        return outcome(event, "selected") == 1
    return is_selected(event)  # antes del formato 1, un selected ausente era una selección


def solution_percent(event):
    """solutionPercent de 0 a 100, o None. -1 es que el nivel no tiene la solución cargada: sin dato."""
    value = as_float(event.get("solutionPercent")) if event is not None else None
    return value if value is not None and 0 <= value <= 100 else None


def _quality(event):
    if event is None:
        return "invalid"
    if as_float(event.get("solutionPercent")) == -1:
        return "unloaded"
    value = solution_percent(event)
    return "invalid" if value is None else round(value, 1)


# ── Una sesión en un escenario ────────────────────────────────────────────────

def measure(run, number):
    """Las métricas de una sesión en un escenario."""
    scenario, meta = run.scenarios[number], SCENARIOS[number]
    format_one = run.format_version is not None
    codes = {issue.code for issue in run.issues if issue.scenario == number}
    row = {"run": run, "number": number, "meta": meta, "started": scenario.started, "completed": scenario.completed,
           "timedOut": scenario.timed_out if "timedOut" in scenario.raw else None, "endReason": scenario.end_reason,
           "pausedSeconds": scenario.paused_seconds, "G": None, "G_why": "", "seconds": None,
           "time_flags": [why for code, why in TIME_ISSUES.items() if code in codes],
           "counters": {key: scenario.counter(key) for key in meta.counters}, "fr": {}, "values": {},
           "units": [], "duplicates": 0, "conflicts": 0, "foreign": [], "events": [], "format_one": format_one}

    # MC1 (sección 4.1)
    if not scenario.started:
        row["G_why"] = "no iniciado"
    elif scenario.completed:
        row["G"] = 1
    elif scenario.timed_out or scenario.end_reason in ("timedOut", "abandoned"):
        row["G"] = 0
    elif scenario.end_reason == "appClosed":
        row["G_why"] = "interrupción técnica"
    elif not format_one and run.ended_at:
        row["G"] = 0  # antes del formato 1 no hay endReason: la sesión cerrada es el resultado final
    else:
        row["G_why"] = "sin cierre confirmado"
    row["state"] = "completo" if scenario.completed else "parcial" if scenario.started else "no iniciado"

    # MC2 (sección 4.2): totalSeconds tal cual
    if scenario.started and scenario.total_seconds is not None:
        row["seconds"] = scenario.total_seconds

    if scenario.started:
        main = flow(scenario.raw.get(meta.events_key))
        row["duplicates"], row["conflicts"] = main.duplicates, len(main.conflicts)
        row["events"] = main.events
        if number in (1, 3):
            _attempts(row, main, main.why, number, run.difficulty, scenario)
        elif number == 2:
            _repair(row, main, main.why, scenario, format_one)
        else:
            _chips(row, main, main.why, scenario)
        for code, counter in CONTROL.items():
            found = row["fr"].get(code)
            if found and code[1] == str(number) and found.get("fail") is not None:
                control = row["counters"].get(counter)
                found["control"] = control
                found["matches"] = None if control is None else control == found["fail"]
    row["pillars"] = pillar_values(row)
    return row


def _attempts(row, data, blocked, number, difficulty, scenario):
    values, fr = row["values"], row["fr"]
    events = data.events
    results = [r for r in (outcome(e, "solved") for e in events) if r is not None]
    if blocked:
        values["N"] = values["K"] = None
        row["why_N"] = row["why_K"] = blocked
    else:
        values["N"] = len(results)
        k, why = first_response(_first_solved, data)
        if why:
            values["K"], row["why_K"] = None, why
        elif k[0] == "missing":
            values["K"], row["why_K"] = None, f"{NC}: falta el resultado de una ejecución anterior"
        else:
            values["K"], row["why_K"] = k[0], "" if k[0] is not None else "sin resolución"
    if number == 1:
        accurate, failed = results.count(1), results.count(0)
        fr["E1B"] = fraction(accurate, accurate + failed, blocked)
        fr["E1B"]["fail"] = None if blocked else failed
        fr["E1B"]["pf"] = None if blocked else percent(failed, accurate + failed)
        reasons = Counter(str(e.get("failReason") or "").strip() for e in events if outcome(e, "solved") == 0)
        row["fail_reasons"] = dict(reasons) if any("failReason" in e for e in events) else None
        return
    # Escenario 3 · E3A y E3B
    values["unsolved"] = None if blocked else results.count(0)
    c, pairs, excluded = plan_changes(events)
    values["C"], row["pairs"], row["pairsExcluded"] = (None, None, None) if blocked else (c, pairs, excluded)
    row["why_C"] = blocked or ("" if c is not None else f"{NC}: no hay pares comparables")
    # E3Q
    if difficulty == 1:
        values["Q"], row["why_Q"] = None, f"{NA}: en dificultad básica la parte viene prefijada"
    elif difficulty != 2:
        values["Q"], row["why_Q"] = None, f"{NC}: dificultad desconocida"
    elif blocked:
        values["Q"], row["why_Q"] = None, blocked
    elif not events:
        values["Q"], row["why_Q"] = None, f"{NC}: no hay ejecuciones"
    else:
        q, why = first_response(lambda ev: _quality(ev[0] if ev else None), data)
        if why:
            values["Q"], row["why_Q"] = None, why
        elif q == "unloaded":
            values["Q"], row["why_Q"] = None, f"{NC}: solutionPercent = -1, el nivel no tiene la solución cargada"
        elif q == "invalid":
            values["Q"], row["why_Q"] = None, f"{NC}: la primera ejecución no trae un solutionPercent de 0 a 100"
        else:
            values["Q"], row["why_Q"] = q, ""
    # E3D
    listed = scenario.raw.get("itemsRequired")
    counts, contradictory = {}, False
    for item in listed if isinstance(listed, list) else []:
        if not isinstance(item, dict):
            continue
        kind, count = str(item.get("itemType") or "").strip(), as_int(item.get("count"))
        if not kind or count is None or count <= 0:
            continue
        if kind in counts and counts[kind] != count:
            contradictory = True
        counts[kind] = count
    if blocked:
        fr["E3D"] = fraction(None, None, blocked)
    elif contradictory:
        fr["E3D"] = fraction(None, None, f"{NC}: un tipo requerido con cantidades distintas")
    elif not counts:
        fr["E3D"] = fraction(None, None, f"{NC}: el JSON no trae itemsRequired")
    else:
        done = {str(e.get("itemType") or "").strip() for e in events if outcome(e, "phaseCompleted") == 1}
        fr["E3D"] = fraction(len(done & counts.keys()), len(counts))


def _repair(row, data, blocked, scenario, format_one):
    values, fr = row["values"], row["fr"]
    entries = data.events
    chosen = [e for e in entries if effective(e, format_one)]
    row["deselections"] = sum(1 for e in entries if outcome(e, "selected") == 0)
    row["unreadable_selected"] = sum(1 for e in entries if format_one and outcome(e, "selected") is None)
    values["Nsel"] = None if blocked else len(chosen)
    row["why_Nsel"] = blocked
    results = [r for r in (outcome(e, "correct") for e in chosen) if r is not None]
    fr["E2B"] = fraction(results.count(1), len(results), blocked)
    fr["E2B"]["fail"] = None if blocked else results.count(0)
    fr["E2B"]["pf"] = None if blocked else percent(results.count(0), len(results))
    if blocked:
        fr["E2C"] = fraction(None, None, blocked)
    else:
        first, why = first_response(
            lambda ev: first_by_unit([e for e in ev if effective(e, format_one)], "module", "correct"), data)
        fr["E2C"] = fraction(sum(first.values()), len(first)) if not why else fraction(None, None, why)
    row["units"] = [] if blocked else by_unit(chosen, "module")

    required = required_ids(scenario, 2, format_one)
    _coverage(row, required, {str(e.get("module") or "").strip() for e in chosen}, blocked)

    # E2D–E2F, con los Probar
    tests = flow(scenario.raw.get("attempts"))
    row["duplicates"] += tests.duplicates
    row["conflicts"] += len(tests.conflicts)
    row["tests"] = tests.events
    if not isinstance(scenario.raw.get("attempts"), list):
        why = f"{NC}: el JSON no trae la lista de Probar (attempts)"
    else:
        why = tests.why or ("" if required else f"{NC}: el JSON no trae modulesRequired")
    if why:
        for code in ("E2D", "E2E", "E2F"):
            fr[code] = fraction(None, None, why)
        return
    valid = [t for t in tests.events if str(t.get("module") or "").strip() in required]
    solved = [r for r in (outcome(t, "solved") for t in valid) if r is not None]
    fr["E2D"] = fraction(solved.count(1), len(solved))
    fr["E2D"]["fail"] = solved.count(0)
    first, why = first_response(
        lambda ev: first_by_unit([t for t in ev if str(t.get("module") or "").strip() in required], "module",
                                 "solved"), tests)
    fr["E2E"] = fraction(sum(first.values()), len(first)) if not why else fraction(None, None, why)
    resolved = {str(t.get("module") or "").strip() for t in valid if outcome(t, "solved") == 1}
    fr["E2F"] = fraction(len(resolved), len(required))


def _chips(row, data, blocked, scenario):
    values, fr = row["values"], row["fr"]
    events = data.events
    results = [r for r in (outcome(e, "correct") for e in events) if r is not None]
    values["N"] = None if blocked else len(results)
    row["why_N"] = blocked
    fr["E4B"] = fraction(results.count(1), len(results), blocked)
    fr["E4B"]["fail"] = None if blocked else results.count(0)
    fr["E4B"]["pf"] = None if blocked else percent(results.count(0), len(results))
    if blocked:
        fr["E4C"] = fraction(None, None, blocked)
    else:
        first, why = first_response(lambda ev: first_by_unit(ev, "socket", "correct"), data)
        fr["E4C"] = fraction(sum(first.values()), len(first)) if not why else fraction(None, None, why)
    row["units"] = [] if blocked else by_unit(events, "socket")
    _coverage(row, required_ids(scenario, 4, row["format_one"]),
              {str(e.get("socket") or "").strip() for e in events}, blocked)


def _coverage(row, required, observed, blocked):
    """MC3 (sección 4.3). Un objetivo ajeno a la lista es una incidencia y no suma."""
    observed.discard("")
    if blocked:
        row["fr"]["MC3"] = fraction(None, None, blocked)
    elif not required:
        row["fr"]["MC3"] = fraction(None, None, f"{NC}: el JSON no trae la lista de requeridos")
    else:
        row["fr"]["MC3"] = fraction(len(observed & set(required)), len(required))
        row["foreign"] = sorted(observed - set(required))


def pillar_values(row):
    """Sección 9: {pilar: {code, value, why, shared}} del escenario. Lo que no se mide, NM."""
    number = row["number"]
    code, source, pillars, _ = PILLAR_INDICATORS[number]
    if not row["started"]:
        value, why = None, "no iniciado"
    elif source == "E3Q":
        value, why = row["values"].get("Q"), row.get("why_Q", "")
    else:
        found = row["fr"].get(source) or fraction(None, None, f"{NC}: sin datos")
        value, why = found["pct"], found["why"]
    result = {}
    for pillar in PILLARS:
        if pillar in pillars:
            result[pillar] = {"code": code, "value": value, "why": why, "shared": len(pillars) > 1}
        else:
            reason = "la descomposición no se mide con el JSON" if pillar == "D" else "sin indicador en este escenario"
            result[pillar] = {"code": "", "value": None, "why": f"{NM}: {reason}", "shared": False}
    return result


def event_rows(scenario, format_one=True):
    """Los eventos del escenario en el orden en que se cuentan, con lo que decide cada uno.

    Al final van las entradas que no cuentan: copias con el mismo seq (duplicate) y conflictos.
    """
    meta = scenario.meta
    key = "solved" if meta.events_key == "attempts" else "correct"
    data = flow(scenario.raw.get(meta.events_key))
    rows, seen = [], set()
    for order, event in enumerate([*data.events, *data.copies], start=1):
        duplicate = order > len(data.events)
        result = outcome(event, key)
        selected = None
        if meta.number == 2:
            selected = outcome(event, "selected") if format_one else int(is_selected(event))
        chosen = meta.number != 2 or selected == 1
        counted = scenario.started and result is not None and chosen and not duplicate
        unit = str(event.get(meta.unit_key) or "").strip() if meta.unit_key else ""
        first = None
        if unit and chosen and not duplicate:
            first = unit not in seen
            seen.add(unit)
        rows.append({"order": None if duplicate else order, "index": data.original[id(event)],
                     "at": parse_utc(event.get("timestamp")), "event": event, "result": result,
                     "selected": selected, "counted": counted, "first": first, "unit": unit,
                     "duplicate": duplicate, "conflict": duplicate and seq_of(event) in data.conflicts,
                     "seq": seq_of(event)})
    return rows


# ── Resumen de un grupo (sección 11) ──────────────────────────────────────────

def describe(values):
    """n, mediana, mínimo, máximo, media y suma de los valores que hay."""
    values = sorted(v for v in values if v is not None)
    n = len(values)
    if not n:
        return {"n": 0, "median": None, "min": None, "max": None, "mean": None, "sum": None}
    middle = n // 2
    median = values[middle] if n % 2 else (values[middle - 1] + values[middle]) / 2
    return {"n": n, "median": median, "min": values[0], "max": values[-1], "mean": sum(values) / n,
            "sum": sum(values)}


def rate(items):
    """Un porcentaje de grupo de las dos maneras: promedio de los individuales y global Σ/Σ."""
    items = [f for f in items if f]
    usable = [f for f in items if f["pct"] is not None]
    part, whole = sum(f["part"] for f in usable), sum(f["whole"] for f in usable)
    spread = describe(f["pct"] for f in usable)
    return {"sessions": len(usable), "mean": spread["mean"], "part": part, "whole": whole,
            "global": percent(part, whole), "spread": spread, "nc": len(items) - len(usable)}


def _units(rows, expected=()):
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
    """El resumen de un escenario para un grupo de sesiones de una misma dificultad y versión."""
    meta = SCENARIOS[number]
    rows = [measure(run, number) for run in runs]
    started = [r for r in rows if r["started"]]
    complete = [r for r in started if r["completed"]]
    partial = [r for r in started if not r["completed"]]
    evaluable = [r for r in rows if r["G"] is not None]
    done = sum(r["G"] for r in evaluable)
    result = {
        "meta": meta, "number": number, "rows": rows, "sessions": len(rows), "started": len(started),
        "complete": len(complete), "partial": len(partial), "codes_table": COMMON[number][2:] + OWN[number],
        "MC1": {"C": done, "S": len(evaluable), "PG": percent(done, len(evaluable)),
                "timedOut": sum(1 for r in evaluable if r["timedOut"]),
                "excluded": Counter(r["G_why"] for r in rows if r["G"] is None)},
        "MC2": {"complete": describe(r["seconds"] for r in complete),
                "partial": describe(r["seconds"] for r in partial),
                "flagged": sum(1 for r in started if r["time_flags"])},
        "values": {}, "fr": {}, "units": [],
        "counters": {key: describe(r["counters"].get(key) for r in started) for key in meta.counters},
        "duplicates": sum(r["duplicates"] for r in started), "conflicts": sum(r["conflicts"] for r in started),
    }
    for key in VALUE_KEYS[number]:
        result["values"][key] = {"complete": describe(r["values"].get(key) for r in complete),
                                 "partial": describe(r["values"].get(key) for r in partial),
                                 "without": sum(1 for r in started if r["values"].get(key) is None),
                                 "na": sum(1 for r in started if status(r.get(f"why_{key}", "")) == NA)}
    for code in (*COMMON[number], *OWN[number]):
        if code not in FRACTIONS:
            continue
        result["fr"][code] = {"complete": rate([r["fr"].get(code) for r in complete]),
                              "partial": rate([r["fr"].get(code) for r in partial])}
        if code in CONTROL:
            checked = [r["fr"][code] for r in started if r["fr"].get(code, {}).get("matches") is not None]
            result["fr"][code].update(control=CONTROL[code], checked=len(checked),
                                      match=sum(1 for f in checked if f["matches"]))
    if meta.unit_key:
        result["units"] = _units(started, MODULES if number == 2 else ())
    code, _, pillars, label = PILLAR_INDICATORS[number]
    items = [r["pillars"][pillars[0]] for r in complete]
    result["pillars"] = {"code": code, "pillars": pillars, "label": label,
                         "complete": describe(i["value"] for i in items),
                         "partial": describe(r["pillars"][pillars[0]]["value"] for r in partial),
                         "states": Counter(status(i["why"]) or "NC" for i in items if i["value"] is None)}
    return result


# ── Presentación ──────────────────────────────────────────────────────────────

NO_DATA = "sin dato"


def fmt(value, decimals=1):
    """Número con coma decimal; sin decimales si es entero. None es «sin dato»."""
    if value is None:
        return NO_DATA
    if isinstance(value, int) or (float(value).is_integer() and decimals <= 1):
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


def _fraction_card(s, code):
    names = FRACTIONS[code]
    found = s["fr"][code]
    complete, partial = found["complete"], found["partial"]
    lines = [(f"Global Σ{names[0]}/Σ{names[1]}", f"{fmt_pct(complete['global'])} ({complete['part']} de "
                                                f"{complete['whole']})"),
             ("Rango individual", _spread(complete["spread"], " %"))]
    if code in ("E1B", "E2B", "E4B") and complete["whole"]:
        lines.insert(1, ("Error global", fmt_pct(percent(complete["whole"] - complete["part"], complete["whole"]))))
    if partial["sessions"] or partial["nc"]:
        lines.append(("Parciales", f"{partial['sessions']} con valor · promedio {fmt_pct(partial['mean'])}"))
    if complete["nc"]:
        lines.append(("NC", f"{complete['nc']} sesiones completas"))
    if "control" in found:
        lines.append((f"F = {found['control']}", f"{found['match']} de {found['checked']}" if found["checked"]
                      else "el JSON no trae el contador"))
    return _card(code, fmt_pct(complete["mean"]), f"promedio de {complete['sessions']} sesiones completas", lines,
                 ratio=complete["mean"] / 100 if complete["mean"] is not None else None)


def _count_lines(stats, label):
    lines = [(f"{label} · rango", _spread(stats["complete"]))]
    if stats["partial"]["n"]:
        lines.append((f"{label} · parciales", f"mediana {fmt(stats['partial']['median'])} en {stats['partial']['n']}"))
    return lines


def _counter_lines(s, keys):
    lines = []
    for key in keys:
        stats = s["counters"].get(key)
        if stats and stats["n"]:
            lines.append((key, f"total {fmt(stats['sum'])} · mediana {fmt(stats['median'])} · {_spread(stats)}"))
    return lines or [("Contadores", "el JSON no trae ninguno")]


def cards(s):
    """Las tarjetas de un escenario: (comunes, propias), en el orden del documento."""
    number, mc1, mc2, v = s["number"], s["MC1"], s["MC2"], s["values"]
    common = [
        _card("MC1", fmt_pct(mc1["PG"]), f"{mc1['C']} de {mc1['S']} sesiones con resultado final interpretable",
              [("Tiempo agotado", f"{mc1['timedOut']} de {mc1['S']}"),
               ("Informadas aparte", _reasons(mc1["excluded"]))],
              ratio=mc1["PG"] / 100 if mc1["PG"] is not None else None),
        _card("MC2", f"{fmt(mc2['complete']['median'])} s" if mc2["complete"]["n"] else NO_DATA,
              f"mediana de {mc2['complete']['n']} escenarios completos",
              [("En minutos", f"{fmt(mc2['complete']['median'] / 60, 2)} min" if mc2["complete"]["n"]
                else NO_DATA),
               ("Rango", _spread(mc2["complete"], " s")),
               ("Parciales", f"{mc2['partial']['n']} · mediana {fmt(mc2['partial']['median'])} s"
                if mc2["partial"]["n"] else "ninguno"),
               ("Con avisos del cronómetro", str(mc2["flagged"]))]),
    ]
    if "MC3" in COMMON[number]:
        common.append(_fraction_card(s, "MC3"))
    own = []
    for code in OWN[number]:
        if code in FRACTIONS:
            own.append(_fraction_card(s, code))
        elif code in ("E1A", "E3A"):
            k, n = v["K"], v["N"]
            lines = [("Promedio de K", fmt(k["complete"]["mean"])), ("Rango de K", _spread(k["complete"])),
                     ("Sin K", f"{k['without']} de {s['started']}"),
                     ("Ejecuciones N", f"mediana {fmt(n['complete']['median'])} · {_spread(n['complete'])}")]
            if code == "E3A":
                lines.append(("Sin resolución registrada", f"mediana {fmt(v['unsolved']['complete']['median'])}"))
            own.append(_card(code, fmt(k["complete"]["median"]),
                             f"mediana de K en {k['complete']['n']} sesiones completas", lines))
        elif code == "E2A":
            own.append(_card(code, fmt(v["Nsel"]["complete"]["median"]), "mediana de selecciones efectivas",
                             _count_lines(v["Nsel"], "Nsel")))
        elif code == "E4A":
            own.append(_card(code, fmt(v["N"]["complete"]["median"]), "mediana de colocaciones evaluables",
                             _count_lines(v["N"], "N") + _counter_lines(s, ["chipsGrabbed", "chipsReleased"])))
        elif code == "E3B":
            c = v["C"]
            own.append(_card(code, fmt(c["complete"]["median"]), f"mediana de C en {c['complete']['n']} sesiones",
                             [("Rango de C", _spread(c["complete"])), ("Sin pares comparables", str(c["without"]))]))
        elif code in ("E1C", "E3C"):
            own.append(_card(code, "", "contadores de la aplicación, por separado", _counter_lines(s, ERRORS[number])))
        elif code == "E3Q":
            q = v["Q"]
            if q["complete"]["n"]:
                value, note = fmt_pct(q["complete"]["median"]), f"mediana de {q['complete']['n']} sesiones completas"
            else:
                value = NA if q["na"] else NO_DATA
                note = "dificultad básica: la parte viene prefijada" if q["na"] else "sin valores"
            own.append(_card(code, value, note, [("Rango", _spread(q["complete"], " %")),
                                                 ("Sin valor", f"{q['without']} ({q['na']} NA)")]))
    return common, own


def session_lines(m):
    """Lo que la página de una sesión enseña de cada métrica: [(código, nombre, texto, regla)]."""
    number, v, fr = m["number"], m["values"], m["fr"]
    lines = [("MC1", "Finalización", m["G"] if m["G"] is not None else f"sin dato ({m['G_why']})",
              DEFINITIONS["MC1"].rule)]
    if m["seconds"] is not None:
        extra = f" · avisos: {'; '.join(m['time_flags'])}" if m["time_flags"] else ""
        lines.append(("MC2", "Tiempo registrado", f"{fmt(m['seconds'], 2)} s · {fmt(m['seconds'] / 60, 2)} min{extra}",
                      DEFINITIONS["MC2"].rule))
    if not m["started"]:
        return lines

    def frac(code):
        f = fr.get(code)
        if not f:
            return NO_DATA
        if f["pct"] is None:
            return f["why"] or NO_DATA
        names = FRACTIONS[code]
        text = f"{names[0]} {f['part']} de {names[1]} {f['whole']} · {fmt_pct(f['pct'])}"
        if f.get("pf") is not None:
            text += f" · error {fmt_pct(f['pf'])}"
        if f.get("matches") is not None:
            text += f" · {CONTROL[code]} {'coincide' if f['matches'] else 'no coincide: vale ' + str(f['control'])}"
        return text

    def value(key, unit=""):
        found = v.get(key)
        return f"{fmt(found)}{unit}" if found is not None else (m.get(f"why_{key}") or NO_DATA)

    for code in (*COMMON[number][2:], *OWN[number]):
        if code in FRACTIONS:
            text = frac(code)
            if code == "MC3" and m["foreign"]:
                text += f" · ajenos a la lista: {', '.join(m['foreign'])}"
        elif code in ("E1A", "E3A"):
            text = f"N {value('N')} · K {value('K')}"
            if code == "E3A":
                text += f" · sin resolución registrada {value('unsolved')}"
        elif code == "E2A":
            text = f"Nsel {value('Nsel')} · deselecciones {m.get('deselections', 0)}"
            if m.get("unreadable_selected"):
                text += f" · selected ilegible {m['unreadable_selected']}"
        elif code == "E4A":
            text = f"N {value('N')}"
        elif code == "E3B":
            text = f"C {value('C')} ({m.get('pairs') or 0} pares comparables, {m.get('pairsExcluded') or 0} excluidos)"
        elif code in ("E1C", "E3C"):
            found = [f"{key} {m['counters'][key]}" for key in ERRORS[number] if m["counters"].get(key) is not None]
            text = " · ".join(found) or "el JSON no trae los contadores"
        elif code == "E3Q":
            text = value("Q", " %")
        else:
            continue
        lines.append((code, DEFINITIONS[code].name, text, DEFINITIONS[code].rule))
    return lines


def cell(m, code):
    """Una celda de la tabla sesión por sesión: (texto, valor para ordenar, ayuda)."""
    v, fr = m["values"], m["fr"]
    if not m["started"]:
        return "—", "", "no iniciado"
    if code in FRACTIONS:
        f = fr.get(code)
        if not f or f["pct"] is None:
            why = (f or {}).get("why") or NO_DATA
            return status(why) or "—", "", why
        return f"{f['part']}/{f['whole']}", f["pct"], fmt_pct(f["pct"])
    key = {"E1A": "K", "E3A": "K", "E2A": "Nsel", "E4A": "N", "E3B": "C", "E3Q": "Q"}.get(code)
    if key:
        found = v.get(key)
        if found is None:
            why = m.get(f"why_{key}") or NO_DATA
            return status(why) or "—", "", why
        text = fmt(found) + (" %" if key == "Q" else "")
        if code in ("E1A", "E3A"):
            text = f"{fmt(v.get('N'))} · K {fmt(found)}"
        return text, found, DEFINITIONS[code].name
    if code in ("E1C", "E3C"):
        found = [m["counters"].get(k) for k in ERRORS[m["number"]][:2]]
        return " · ".join("—" if x is None else str(x) for x in found), sum(x or 0 for x in found), \
            " · ".join(ERRORS[m["number"]][:2])
    return "—", "", ""
