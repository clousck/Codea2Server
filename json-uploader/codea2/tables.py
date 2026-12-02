"""Tabulación: las métricas y los eventos de cada sesión en tablas planas, listas para descargar.

Los nombres de columna son los del JSON siempre que el dato sale tal cual. Las banderas van
como 0/1 y lo que no aplica o no se puede calcular queda vacío, nunca a cero.
"""

from dataclasses import dataclass

from . import metrics, people
from .metrics import DEFINITIONS
from .model import DIFFICULTIES, SCENARIOS, ZONE, as_float, as_int

SEQUENCE_SEPARATOR = " > "


@dataclass(frozen=True)
class Column:
    name: str
    kind: str  # text | int | float | flag | utc | local | date
    description: str


@dataclass(frozen=True)
class Table:
    name: str
    title: str
    description: str
    columns: tuple
    rows: tuple


_ZONE_NAME = getattr(ZONE, "key", None) or str(ZONE)

KEYS = (
    Column("file", "text", "Archivo JSON de la sesión. Es la clave que une todas las tablas"),
    Column("formatVersion", "int", "Formato del JSON. Vacío en los anteriores al formato 1, que no entran en el "
                                   "análisis salvo con ANALYZE_OLD_FORMAT=1"),
    Column("appVersion", "text", "Versión de la aplicación del visor (formato 1)"),
    Column("pin", "text", "PIN que mandó el visor. Es texto: conserva los ceros a la izquierda"),
    Column("deviceId", "text", "Código del visor. Vacío en los JSON anteriores al 06/10/2026"),
    Column("sessionId", "int", "Contador de sesión del visor"),
    Column("difficulty", "int", "Dificultad de la sesión: 1 = básica, 2 = intermedia"),
)

PERSON = (
    Column("participant", "text", "Código del estudiante: el PIN, o el corregido en el panel si el visor recibió "
                                  "uno mal tecleado"),
    Column("pinCorrected", "flag", "1 si el PIN se corrigió en el panel: la columna pin es el que mandó el visor"),
    Column("supervisor", "text", "Código del supervisor, de la lista de estudiantes o, si el código no está, de sus "
                                 "dos primeras cifras"),
    Column("supervisorName", "text", "Nombre del supervisor, de la lista de Personas"),
    Column("note", "text", "Comentario anotado en el panel. Vacío si no se anotó"),
)

COUNTER_DOCS = {
    "failedAttempts": "fallos que registró la aplicación: ejecuciones sin resolver (escenario 1) o Probar sin "
                      "resolver (escenario 2)",
    "errorCollisionBot": "errores por colisión",
    "errorIncompleteSequence": "errores por secuencia incompleta (solo en los JSON anteriores al 06/10/2026)",
    "errorInvalidCommand": "errores por comando inválido. En el escenario 1, solo en los JSON anteriores al "
                           "06/10/2026",
    "errorInvalidUse": "errores por uso inválido: el comando inválido del escenario 1 desde el 06/10/2026",
    "wrongSelections": "selecciones incorrectas que registró la aplicación",
    "wrongPlacements": "colocaciones incorrectas que registró la aplicación",
    "chipsGrabbed": "veces que agarró un chip. Dato de interacción, no de corrección",
    "chipsReleased": "veces que soltó un chip. Dato de interacción, no de corrección",
}

COUNTER_LABELS = {
    "failedAttempts": "Intentos fallidos",
    "errorCollisionBot": "Colisiones",
    "errorIncompleteSequence": "Secuencias incompletas",
    "errorInvalidCommand": "Comandos inválidos",
    "errorInvalidUse": "Usos inválidos",
    "wrongSelections": "Selecciones incorrectas",
    "wrongPlacements": "Colocaciones incorrectas",
    "chipsGrabbed": "Chips agarrados",
    "chipsReleased": "Chips soltados",
}

_COUNTERS = []
for _meta in SCENARIOS.values():
    _COUNTERS += [c for c in _meta.counters if c not in _COUNTERS]


def _keys(run):
    return {"file": run.file.name, "formatVersion": run.format_version, "appVersion": run.app_version,
            "pin": run.pin, "deviceId": run.device_id, "sessionId": run.session_id, "difficulty": run.difficulty}


def _person(run):
    return {"participant": run.person.get("participant", ""), "pinCorrected": run.person.get("pinCorrected"),
            "supervisor": run.person.get("supervisor", ""), "supervisorName": run.person.get("supervisorName", ""),
            "note": run.note}


def _local(moment):
    """Hora local sin zona ni fracción de segundo: así Excel la entiende como fecha."""
    return moment.astimezone(ZONE).replace(tzinfo=None, microsecond=0) if moment else None


def _count(value):
    """Un entero del JSON; -1 es «sin dato»."""
    number = as_int(value)
    return number if number is not None and number >= 0 else None


def _sequence(event):
    blocks = event.get("sequence")
    return SEQUENCE_SEPARATOR.join(str(b) for b in blocks) if isinstance(blocks, list) else None


# ── Sesiones: una fila por sesión ─────────────────────────────────────────────

def sessions_table(runs):
    columns = (
        *KEYS, *PERSON,
        Column("startedUtc", "utc", "Inicio de la sesión (UTC), tal como viene en el JSON"),
        Column("endedUtc", "utc", "Fin de la sesión (UTC). Vacío si no se cerró"),
        Column("startedLocal", "local", f"Inicio de la sesión en hora local ({_ZONE_NAME})"),
        Column("date", "date", "Fecha local de la sesión"),
        Column("totalSeconds", "float", "Duración de la sesión según el visor (totalSeconds de la raíz)"),
        Column("endReason", "text", "Cierre de la sesión (formato 1): completed, quit o appClosed. Vacío si la app no "
                                    "llegó a cerrarla"),
        Column("scenariosStarted", "int", "Escenarios iniciados (0 a 4)"),
        Column("scenariosCompleted", "int", "Escenarios completados (0 a 4)"),
        Column("issues", "int", "Avisos de integridad de la sesión. El detalle está en la tabla avisos"),
        Column("excluded", "flag", "1 si la sesión está excluida del análisis en el panel"),
    )
    rows = []
    for run in runs:
        rows.append({
            **_keys(run), **_person(run),
            "startedUtc": run.raw.get("startedUtc"),
            "endedUtc": run.raw.get("endedUtc"),
            "startedLocal": _local(run.started_at),
            "date": run.local_date,
            "totalSeconds": run.seconds,
            "endReason": run.end_reason,
            "scenariosStarted": run.scenarios_started,
            "scenariosCompleted": run.scenarios_completed,
            "issues": len(run.issues),
            "excluded": run.excluded,
        })
    return Table("sesiones", "Sesiones", "Una fila por sesión: quién la jugó, quién la supervisó y su comentario.",
                 columns, tuple(rows))


# ── Análisis: una fila por sesión y escenario (sección 11) ────────────────────

def _fraction_columns(code, part, whole, extra=""):
    name = DEFINITIONS[code].name
    return (Column(f"{code}_{part}", "int", f"{code} · {name}: numerador {part}{extra}"),
            Column(f"{code}_{whole}", "int", f"{code}: denominador {whole}"),
            Column(f"{code}_pct", "float", f"{code}: 100 × {part} / {whole}, con un decimal. Vacío si NC"),
            Column(f"{code}_status", "text", f"{code}: NA, NM o NC y el motivo si no hay porcentaje"))


_ANALYSIS = (
    Column("scenario", "int", "Escenario (1 a 4)"),
    Column("scenarioName", "text", "Actividad del escenario"),
    Column("state", "text", "completo, parcial o no iniciado (regla 7)"),
    Column("started", "flag", "1 si llegó a iniciarse"),
    Column("completed", "flag", "1 si se completó"),
    Column("timedOut", "flag", "1 si la sala agotó su tiempo. Vacío en los JSON que no lo traen"),
    Column("endReason", "text", "Cierre del escenario: notStarted, completed, timedOut, abandoned o appClosed"),
    Column("G", "int", "MC1 · Logro: 1 si completó, 0 si terminó válidamente sin completar. Vacío si no es interpretable"),
    Column("G_status", "text", "MC1: por qué no hay logro (no iniciado, interrupción técnica, sin cierre confirmado)"),
    Column("seconds", "float", "MC2 · totalSeconds del escenario, en segundos"),
    Column("minutes", "float", "MC2 · Tmin = seconds / 60"),
    Column("pausedSeconds", "float", "Segundos de pausa registrados. No se restan de totalSeconds"),
    Column("timeFlags", "text", "Avisos del cronómetro: contexto de MC2, no lo corrigen"),
    *_fraction_columns("MC3", "Mobs", "Mreq"),
    Column("foreign", "text", "MC3: módulos o receptáculos ajenos a la lista de requeridos (incidencia)"),
    Column("N", "int", "E1A, E3A: ejecuciones con solved 0 o 1 · E4A: colocaciones con correct 0 o 1"),
    Column("K", "int", "E1A, E3A: posición de la primera ejecución resuelta. Vacío si no la hubo o es NC"),
    Column("K_status", "text", "E1A, E3A: sin resolución o NC y su motivo"),
    *_fraction_columns("E1B", "A", "N", " (ejecuciones resueltas)"),
    Column("E1B_F", "int", "E1B: ejecuciones no resueltas"),
    Column("E1B_PF", "float", "E1B: porcentaje de fallos, 100 × F / N"),
    Column("Nsel", "int", "E2A: selecciones efectivas (selected = 1)"),
    Column("deselections", "int", "E2: desmarcaciones (selected = 0). Contexto, no cuentan"),
    Column("unreadableSelected", "int", "E2: entradas con selected ausente o inválido. No cuentan"),
    *_fraction_columns("E2B", "A", "N", " (selecciones efectivas correctas)"),
    Column("E2B_F", "int", "E2B: selecciones efectivas incorrectas"),
    Column("E2B_PF", "float", "E2B: porcentaje de error"),
    *_fraction_columns("E2C", "A1", "M"),
    *_fraction_columns("E2D", "Apr", "Npr"),
    Column("E2D_F", "int", "E2D: Probar no resueltos (Fpr)"),
    *_fraction_columns("E2E", "Apr1", "Mpr"),
    *_fraction_columns("E2F", "Rmod", "Mreq"),
    Column("unsolved", "int", "E3A: ejecuciones sin resolución registrada (solved = 0). No es una tasa de fallos"),
    Column("C", "int", "E3B: pares consecutivos comparables con algún cambio de plan"),
    Column("C_status", "text", "E3B: NC si no hay pares comparables"),
    Column("pairsEvaluable", "int", "E3B: pares consecutivos comparables"),
    Column("pairsExcluded", "int", "E3B: pares con algún dato vacío"),
    Column("Q", "float", "E3Q: solutionPercent de la primera ejecución editable (0 a 100)"),
    Column("Q_status", "text", "E3Q: NA en dificultad básica (parte prefijada); NC y el motivo"),
    *_fraction_columns("E3D", "Rfase", "Hreq"),
    *_fraction_columns("E4B", "A", "N", " (colocaciones correctas)"),
    Column("E4B_F", "int", "E4B: colocaciones incorrectas"),
    Column("E4B_PF", "float", "E4B: porcentaje de error"),
    *_fraction_columns("E4C", "A1", "M"),
    Column("controlMatches", "flag", "1 si F coincide con el contador de la aplicación (failedAttempts, wrongSelections "
                                     "o wrongPlacements); vacío si el JSON no lo trae"),
    Column("testsControlMatches", "flag", "E2D: 1 si Fpr coincide con failedAttempts del escenario 2"),
    *(Column(c, "int", f"Contador de la aplicación · {COUNTER_DOCS[c]}. Vacío si el JSON no lo trae") for c in _COUNTERS),
    Column("duplicates", "int", "Copias con el mismo seq y contenido: cuentan una vez"),
    Column("conflicts", "int", "seq repetidos con otro contenido: las métricas de esa lista quedan NC"),
    Column("issueCodes", "text", "Avisos de integridad de este escenario, separados por espacios"),
)

_BLOCK = {1: "E1", 2: "E2", 3: "E3", 4: "E4"}


def _fraction_values(m, code):
    found = m["fr"].get(code)
    if not found or code[:2] not in ("MC", _BLOCK[m["number"]]):
        return {}
    part, whole = metrics.FRACTIONS[code]
    return {f"{code}_{part}": found["part"], f"{code}_{whole}": found["whole"], f"{code}_pct": found["pct"],
            f"{code}_status": found["why"]}


def analysis_table(runs):
    rows = []
    for run in runs:
        for number in SCENARIOS:
            m = metrics.measure(run, number)
            v, fr = m["values"], m["fr"]
            row = {
                **_keys(run), **_person(run),
                "scenario": number, "scenarioName": m["meta"].name, "state": m["state"],
                "started": m["started"], "completed": m["completed"], "timedOut": m["timedOut"],
                "endReason": m["endReason"], "G": m["G"], "G_status": m["G_why"],
                "seconds": m["seconds"], "minutes": m["seconds"] / 60 if m["seconds"] is not None else None,
                "pausedSeconds": m["pausedSeconds"], "timeFlags": "; ".join(m["time_flags"]),
                "foreign": " ".join(m["foreign"]),
                "N": v.get("N"), "K": v.get("K"), "K_status": m.get("why_K", ""),
                "Nsel": v.get("Nsel"), "deselections": m.get("deselections"),
                "unreadableSelected": m.get("unreadable_selected"),
                "unsolved": v.get("unsolved"), "C": v.get("C"), "C_status": m.get("why_C", ""),
                "pairsEvaluable": m.get("pairs"), "pairsExcluded": m.get("pairsExcluded"),
                "Q": v.get("Q"), "Q_status": m.get("why_Q", ""),
                **m["counters"],
                "duplicates": m["duplicates"], "conflicts": m["conflicts"],
                "issueCodes": " ".join(i.code for i in run.issues if i.scenario == number),
            }
            for code in metrics.FRACTIONS:
                row.update(_fraction_values(m, code))
            for code in ("E1B", "E2B", "E4B"):
                if code in fr and code[:2] == _BLOCK[number]:
                    row[f"{code}_F"], row[f"{code}_PF"] = fr[code].get("fail"), fr[code].get("pf")
                    row["controlMatches"] = fr[code].get("matches")
            if "E2D" in fr and number == 2:
                row["E2D_F"], row["testsControlMatches"] = fr["E2D"].get("fail"), fr["E2D"].get("matches")
            rows.append(row)
    return Table("analisis", "Análisis",
                 "Una fila por sesión y escenario con todas las métricas del documento del 01/12/2026: conteos, "
                 "numeradores, denominadores, porcentajes y el estado NA, NM o NC de lo que no tiene valor.",
                 (*KEYS, *PERSON, *_ANALYSIS), tuple(rows))


# ── Pilares: una fila por sesión, escenario y pilar (sección 9) ───────────────

def pillars_table(runs):
    columns = (
        *KEYS,
        Column("participant", "text", "Código del estudiante"),
        Column("scenario", "int", "Escenario (1 a 4)"),
        Column("scenarioName", "text", "Actividad del escenario"),
        Column("state", "text", "completo, parcial o no iniciado"),
        Column("pillar", "text", "D, TD, PA o RP"),
        Column("pillarName", "text", "Nombre del pilar"),
        Column("indicator", "text", "IPA1, ITD2, IPA3 o IC4. Vacío si el pilar no tiene indicador en el escenario"),
        Column("source", "text", "La métrica de la que sale el indicador (E1B, E2B, E3Q o E4B)"),
        Column("value", "float", "Porcentaje de 0 a 100. Vacío si NA, NM o NC"),
        Column("status", "text", "NA, NM o NC y el motivo"),
        Column("shared", "flag", "1 si es el indicador compartido de E4 (IC4): un único dato, no dos puntuaciones"),
    )
    rows = []
    for run in runs:
        for number in SCENARIOS:
            m = metrics.measure(run, number)
            code, source, _, _ = metrics.PILLAR_INDICATORS[number]
            for pillar, name in metrics.PILLARS.items():
                found = m["pillars"][pillar]
                rows.append({**_keys(run), "participant": run.person.get("participant", ""), "scenario": number,
                             "scenarioName": m["meta"].name, "state": m["state"], "pillar": pillar, "pillarName": name,
                             "indicator": found["code"], "source": source if found["code"] else "",
                             "value": found["value"], "status": found["why"], "shared": found["shared"]})
    return Table("pilares", "Pilares",
                 "Los porcentajes de desempeño vinculados a los pilares (sección 9): IPA1 = PA de E1B, ITD2 = PA de "
                 "E2B, IPA3 = Q de E3Q, IC4 = PA de E4B. La descomposición es NM. No se suman ni se promedian entre "
                 "escenarios.", columns, tuple(rows))


# ── Resumen: una fila por dificultad, versión, escenario e indicador ──────────

def _stat_rows(add, code, label, stats, unit="", state="completos"):
    for key, name in (("median", "mediana"), ("min", "mínimo"), ("max", "máximo")):
        add(code, f"{label} · {name}", stats[key], sessions=stats["n"], unit=unit, state=state)


def summary_rows(runs):
    """El resumen de cada escenario por dificultad y versión, en formato largo (sección 11)."""
    rows = []
    groups = sorted({(r.difficulty, r.app_version) for r in runs if r.difficulty in DIFFICULTIES})
    for difficulty, version in groups:
        group = [r for r in runs if r.difficulty == difficulty and r.app_version == version]
        for number in SCENARIOS:
            s = metrics.summary(group, number)

            def add(code, indicator, value, part=None, whole=None, sessions=None, unit="", state="completos"):
                rows.append({"difficulty": difficulty, "appVersion": version, "scenario": number,
                             "scenarioName": s["meta"].name, "state": state, "code": code, "indicator": indicator,
                             "value": value, "numerator": part, "denominator": whole, "sessions": sessions,
                             "unit": unit})

            mc1 = s["MC1"]
            add("MC1", "Finalización (PG)", mc1["PG"], mc1["C"], mc1["S"], mc1["S"], "%", "todos")
            for why, n in mc1["excluded"].items():
                add("MC1", f"Informadas aparte · {why}", n, sessions=s["sessions"], state="todos")
            add("MC1", "Escenarios parciales", s["partial"], sessions=s["started"], state="todos")
            for state, key in (("completos", "complete"), ("parciales", "partial")):
                _stat_rows(add, "MC2", "Tiempo registrado", s["MC2"][key], "s", state)
                for code, found in s["fr"].items():
                    r = found[key]
                    names = metrics.FRACTIONS[code]
                    add(code, f"{code} · promedio de los individuales", r["mean"], sessions=r["sessions"],
                        unit="%", state=state)
                    add(code, f"{code} · global Σ{names[0]}/Σ{names[1]}", r["global"], r["part"], r["whole"],
                        r["sessions"], "%", state)
                    if r["nc"]:
                        add(code, f"{code} · sesiones NC", r["nc"], state=state)
                for key_name, stats in s["values"].items():
                    code = {"Nsel": "E2A", "C": "E3B", "Q": "E3Q", "unsolved": f"E{number}A"}.get(
                        key_name, f"E{number}A")
                    _stat_rows(add, code, key_name, stats[key], "%" if key_name == "Q" else "", state)
            for code, found in s["fr"].items():
                if "control" in found:
                    add(code, f"F coincide con {found['control']}", found["match"], whole=found["checked"],
                        sessions=found["checked"], state="todos")
            for key, stats in s["counters"].items():
                if stats["n"]:
                    _stat_rows(add, "contador", key, stats, state="iniciados")
                    add("contador", f"{key} · total", stats["sum"], sessions=stats["n"], state="iniciados")
            p = s["pillars"]
            for state, key in (("completos", "complete"), ("parciales", "partial")):
                add(p["code"], f"{p['code']} ({'/'.join(p['pillars'])}) · promedio", p[key]["mean"],
                    sessions=p[key]["n"], unit="%", state=state)
                _stat_rows(add, p["code"], f"{p['code']}", p[key], "%", state)
            for code, n in p["states"].items():
                add(p["code"], f"{p['code']} · sesiones {code}", n, state="completos")
    return rows


def summary_table(runs):
    columns = (
        Column("difficulty", "int", "Dificultad: 1 = básica, 2 = intermedia. Las dificultades no se mezclan"),
        Column("appVersion", "text", "Versión de la aplicación. Las versiones no se mezclan"),
        Column("scenario", "int", "Escenario (1 a 4)"),
        Column("scenarioName", "text", "Actividad del escenario"),
        Column("state", "text", "Sesiones que entran: completos, parciales, iniciados o todos"),
        Column("code", "text", "Métrica del documento"),
        Column("indicator", "text", "Indicador del resumen"),
        Column("value", "float", "Valor. Vacío si no hay datos para calcularlo"),
        Column("numerator", "int", "Numerador del porcentaje, si lo es"),
        Column("denominator", "int", "Denominador del porcentaje, si lo es"),
        Column("sessions", "int", "Sesiones que entran en el indicador"),
        Column("unit", "text", "Unidad del valor: %, s o vacía para conteos"),
    )
    return Table("resumen", "Resumen", "El resumen por escenario, dificultad y versión (sección 11): completos y "
                                       "parciales por separado, medianas y rangos, y los porcentajes de grupo de las "
                                       "dos maneras.", columns, tuple(summary_rows(runs)))


# ── Eventos y unidades ────────────────────────────────────────────────────────

def events_table(runs):
    columns = (
        *KEYS,
        Column("participant", "text", "Código del estudiante"),
        Column("scenario", "int", "Escenario del evento"),
        Column("list", "text", "Lista del JSON: attempts, selections o placements"),
        Column("order", "int", "Orden en que se cuenta (por timestamp), desde 1. Vacío en las copias"),
        Column("index", "int", "Posición en la lista del JSON, desde 1"),
        Column("seq", "int", "Identificador del evento en la sesión (formato 1)"),
        Column("duplicate", "flag", "1 si repite el seq de otro evento: no cuenta"),
        Column("conflict", "flag", "1 si repite el seq con otro contenido: la lista queda NC"),
        Column("timestamp", "utc", "Momento del evento (UTC)"),
        Column("secondsFromScenarioStart", "float", "Segundos desde el inicio del reto"),
        Column("durationSeconds", "float", "durationSeconds del evento, tal como viene"),
        Column("unit", "text", "Módulo (escenario 2) o receptáculo (escenario 4)"),
        Column("sequence", "text", f"Bloques de la ejecución, separados por '{SEQUENCE_SEPARATOR.strip()}'"),
        Column("repetitions", "int", "Repeticiones de la ejecución (escenario 3)"),
        Column("itemType", "text", "Tipo de objeto de la ejecución (escenario 3). Vacío si no se informó"),
        Column("remaining", "int", "remaining tal como se registra (escenario 3). Vacío si vale -1 (sin itemType)"),
        Column("moved", "int", "Objetos que trasladó la ejecución (escenario 3). Vacío si vale -1 (sin itemType)"),
        Column("phaseCompleted", "flag", "1 si la ejecución completó una fase (escenario 3, E3D)"),
        Column("solutionPercent", "float", "Puntuación de la aplicación, de 0 a 100 (E3Q en el escenario 3). Vacía si "
                                           "vale -1: el nivel no tiene la solución cargada"),
        Column("failReason", "text", "Motivo del fallo de la ejecución (escenario 1). Detalle, no métrica"),
        Column("option", "text", "Opción elegida (escenario 2)"),
        Column("chip", "text", "Chip colocado (escenario 4)"),
        Column("selected", "flag", "1 si marcó la opción, 0 si la quitó (escenario 2). Vacío si es ilegible"),
        Column("result", "flag", "solved (escenarios 1 y 3) o correct (2 y 4), tal como lo etiqueta la aplicación"),
        Column("counted", "flag", "1 si el evento entra en N"),
        Column("firstOfUnit", "flag", "1 si es la primera decisión de su módulo o receptáculo (E2C, E4C)"),
    )
    rows = []
    for run in runs:
        format_one = run.format_version is not None
        for number, scenario in run.scenarios.items():
            for item in metrics.event_rows(scenario, format_one):
                event = item["event"]
                rows.append({
                    **_keys(run), "participant": run.person.get("participant", ""),
                    "scenario": number, "list": scenario.meta.events_key, "order": item["order"],
                    "index": item["index"], "seq": item["seq"], "duplicate": item["duplicate"],
                    "conflict": item["conflict"],
                    "timestamp": event.get("timestamp"),
                    "secondsFromScenarioStart": scenario.offset(event),
                    "durationSeconds": as_float(event.get("durationSeconds")),
                    "unit": item["unit"] or None,
                    "sequence": _sequence(event),
                    "repetitions": as_int(event.get("repetitions")),
                    "itemType": event.get("itemType") if number == 3 else None,
                    "remaining": _count(event.get("remaining")) if number == 3 else None,
                    "moved": _count(event.get("moved")) if number == 3 else None,
                    "phaseCompleted": metrics.outcome(event, "phaseCompleted") if number == 3 else None,
                    "solutionPercent": metrics.solution_percent(event),
                    "failReason": event.get("failReason") if number == 1 else None,
                    "option": event.get("option"),
                    "chip": event.get("chip"),
                    "selected": item["selected"],
                    "result": item["result"],
                    "counted": item["counted"],
                    "firstOfUnit": item["first"],
                })
    return Table("eventos", "Eventos",
                 "Una fila por ejecución, selección o colocación, en el orden en que se cuentan; al final de cada "
                 "escenario, las copias que no cuentan.", columns, tuple(rows))


def units_table(runs):
    columns = (
        *KEYS,
        Column("participant", "text", "Código del estudiante"),
        Column("scenario", "int", "Escenario: 2 (módulos) o 4 (receptáculos)"),
        Column("unit", "text", "Módulo o receptáculo"),
        Column("N", "int", "Decisiones evaluables en esta unidad"),
        Column("F", "int", "Decisiones incorrectas en esta unidad"),
        Column("PF", "float", "F / N × 100, con un decimal"),
        Column("firstCorrect", "flag", "E2C, E4C: 1 si la primera decisión de esta unidad fue correcta"),
    )
    rows = []
    for run in runs:
        for number in (2, 4):
            for unit in metrics.measure(run, number)["units"]:
                rows.append({**_keys(run), "participant": run.person.get("participant", ""), "scenario": number,
                             "unit": unit["unit"], "N": unit["N"], "F": unit["F"], "PF": unit["PF"],
                             "firstCorrect": unit["first"]})
    return Table("unidades", "Por módulo y receptáculo",
                 "El desglose de E2A–E2C por módulo y de E4A–E4C por receptáculo: una fila por sesión y unidad.",
                 columns, tuple(rows))


# ── Avisos y diccionario ──────────────────────────────────────────────────────

def issues_table(runs):
    columns = (
        *KEYS,
        Column("scenario", "int", "Escenario afectado. Vacío si el aviso es de la sesión entera"),
        Column("code", "text", "Tipo de aviso"),
        Column("message", "text", "Explicación del aviso"),
    )
    rows = [{**_keys(run), "scenario": issue.scenario, "code": issue.code, "message": issue.message}
            for run in runs for issue in run.issues]
    return Table("avisos", "Avisos", "Las verificaciones técnicas de la sección 8: contadores que no coinciden, "
                                     "tiempos dudosos, duplicados y registros incompletos.", columns, tuple(rows))


def dictionary_table(tables):
    columns = (
        Column("table", "text", "Tabla o métrica"),
        Column("column", "text", "Columna o código"),
        Column("type", "text", "Tipo de dato"),
        Column("description", "text", "Qué mide"),
    )
    kinds = {"text": "texto", "int": "entero", "float": "decimal", "flag": "0/1",
             "utc": "fecha y hora UTC (ISO 8601)", "local": "fecha y hora local", "date": "fecha local"}
    rows = [{"table": "métricas", "column": d.code, "type": "", "description": f"{d.name}. {d.rule} Campos: {d.fields}"}
            for d in DEFINITIONS.values()]
    rows += [{"table": t.name, "column": c.name, "type": kinds[c.kind], "description": c.description}
             for t in tables for c in t.columns]
    return Table("diccionario", "Diccionario", "Qué calcula cada métrica y qué significa cada columna.",
                 columns, tuple(rows))


BUILDERS = (analysis_table, pillars_table, summary_table, sessions_table, events_table, units_table, issues_table)


def build_tables(runs):
    """Todas las tablas del recorte, con el diccionario al final."""
    tables = [build(runs) for build in BUILDERS]
    return [*tables, dictionary_table(tables)]

