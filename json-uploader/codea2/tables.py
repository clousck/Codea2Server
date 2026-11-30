"""Tabulación: las métricas y los eventos de cada sesión en tablas planas, listas para descargar.

Los nombres de columna son los del JSON siempre que el dato sale tal cual. Las banderas van
como 0/1 y lo que no aplica o no se puede calcular queda vacío, nunca a cero.
"""

from dataclasses import dataclass

from . import indicators, metrics, people, pillars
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
    "failedAttempts": "intentos fallidos que registró la aplicación",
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


# ── Análisis: una fila por sesión y escenario (sección 9.1) ───────────────────

_ANALYSIS = (
    Column("scenario", "int", "Escenario (1 a 4)"),
    Column("scenarioName", "text", "Actividad del escenario"),
    Column("started", "flag", "1 si llegó a iniciarse"),
    Column("completed", "flag", "1 si se completó"),
    Column("timedOut", "flag", "1 si la sala agotó su tiempo. Vacío en los JSON que no lo traen"),
    Column("endReason", "text", "Cierre del escenario (formato 1): notStarted, completed, timedOut, abandoned o "
                                "appClosed"),
    Column("pausedSeconds", "float", "Segundos de pausa del reto (formato 1). El cronómetro no los cuenta"),
    Column("G", "int", "MC1 · Logro: 1 si completó, 0 si no. Vacío si no es evaluable"),
    Column("G_excluded", "text", "MC1 · Por qué no es evaluable: no iniciado o sin cierre confirmado"),
    Column("seconds", "float", "MC2 · totalSeconds validado, en segundos. Vacío si no se puede usar"),
    Column("minutes", "float", "MC2 · El mismo tiempo en minutos (segundos / 60)"),
    Column("recordedSeconds", "float", "totalSeconds tal como lo registró la aplicación, se use o no en MC2"),
    Column("time_excluded", "text", "MC2 · Por qué el tiempo no entra: no completado, tiempo agotado o sin validar"),
    Column("N", "int", "E1A, E3A: ejecuciones con solved 0 o 1 · E2A: selecciones con selected = 1 y correct 0 o 1 · "
                       "E4A: colocaciones con correct 0 o 1"),
    Column("K", "int", "E1A, E3A: posición de la primera ejecución con solved = 1. Vacío si no la hubo"),
    Column("F", "int", "E1B: ejecuciones con solved = 0 · E2B: selecciones incorrectas · E4B: colocaciones "
                       "incorrectas. Vacío en el escenario 3"),
    Column("PF", "float", "E1B, E2B, E4B: F / N × 100, con un decimal"),
    Column("controlMatches", "flag", "1 si F coincide con el contador de la aplicación (failedAttempts, "
                                     "wrongSelections o wrongPlacements); vacío si el JSON no lo trae"),
    Column("unsolved", "int", "E3A: ejecuciones sin resolución registrada (solved = 0). No es una tasa de fallos"),
    Column("A", "int", "E2C, E4C: módulos o receptáculos cuya primera decisión fue correcta"),
    Column("M", "int", "E2C, E4C: módulos o receptáculos con una primera decisión evaluable (cobertura)"),
    Column("required", "int", "E2C, E4C: módulos o receptáculos que pide la versión (modulesRequired, "
                              "socketsRequired). En E2, 3 si el JSON no lo trae"),
    Column("P1", "float", "E2C, E4C: A / M × 100, con un decimal"),
    Column("C", "int", "E3B: pares de ejecuciones consecutivas con algún cambio de secuencia, repeticiones u objeto"),
    Column("pairsEvaluable", "int", "E3B: pares consecutivos con los tres datos completos"),
    Column("pairsExcluded", "int", "E3B: pares excluidos por algún dato vacío (p. ej. itemType)"),
    Column("adjusted", "int", "E3C: ejecuciones con repetitions = remaining (d = 0)"),
    Column("adjustEvaluable", "int", "E3C: ejecuciones con tipo de objeto y remaining válido"),
    Column("adjustPct", "float", "E3C: adjusted / adjustEvaluable × 100, con un decimal"),
    Column("adjustMedian", "float", "E3C: mediana de |repetitions − remaining|"),
    Column("optimal", "flag", "E3C: 1 si resolvió con una ejecución por tipo de itemsRequired, todas con d = 0. "
                              "Vacío sin itemsRequired o sin completar"),
    *(Column(f"fail_{key}", "int", f"E1C: ejecuciones fallidas con failReason = {key}. Vacío si el JSON no trae "
                                   "failReason") for key in (*metrics.FAIL_REASONS, "unknown")),
    *(Column(c, "int", f"E1C, E3C y contraste · {COUNTER_DOCS[c]}. Vacío si el JSON no lo trae") for c in _COUNTERS),
    *(Column(f"J2_{p}", "float", f"E1J2–E4J2 (provisional): indicador de desempeño de {name.lower()}, de 0 a 100. "
                                 "Vacío si no aplica o no hay datos: la tabla pilares lo distingue")
      for p, name in pillars.PILLARS.items()),
    Column("J2_partial", "flag", "1 si el escenario no se completó: J2 sale de lo que llegó a hacer"),
    Column("J_N", "int", "E1J–E4J: registros clasificables. El detalle está en la tabla pilares_j1"),
    *(Column(f"J_{p}", "float", f"E1J–E4J: % de registros asignados a {name.lower()}. No mide dominio ni acierto. "
                                "Vacío es NC") for p, name in pillars.PILLARS.items()),
    Column("issueCodes", "text", "Avisos de integridad de este escenario, separados por espacios"),
)


def _pillar_shares(found):
    shares = (found or {}).get("P") or {}
    return {f"J_{p}": shares.get(p) for p in pillars.PILLARS}


def _performance(found):
    values = (found or {}).get("values") or {}
    return {f"J2_{p}": values.get(p) for p in pillars.PILLARS}


def analysis_table(runs):
    rows = []
    for run in runs:
        for number in SCENARIOS:
            m = metrics.measure(run, number)
            seconds = m["seconds"]
            rows.append({
                **_keys(run), **_person(run),
                "scenario": number,
                "scenarioName": m["meta"].name,
                "started": m["started"],
                "completed": m["completed"],
                "timedOut": m["timedOut"],
                "endReason": m["endReason"],
                "pausedSeconds": m["pausedSeconds"],
                "G": m["G"],
                "G_excluded": m["G_why"],
                "seconds": seconds,
                "minutes": seconds / 60 if seconds is not None else None,
                "recordedSeconds": m["recorded"],
                "time_excluded": m["time_why"],
                **{key: m[key] for key in ("N", "K", "F", "PF", "unsolved", "A", "M", "P1", "C")},
                "controlMatches": m["consistent"],
                "pairsEvaluable": m["pairs"],
                "pairsExcluded": m["pairsExcluded"],
                "required": m["required"],
                "adjusted": m["adjusted"],
                "adjustEvaluable": m["adjustEvaluable"],
                "adjustPct": m["adjustShare"],
                "adjustMedian": m["adjustMedian"],
                "optimal": m["optimal"],
                **{f"fail_{key}": (m["reasons"] or {}).get(key) for key in (*metrics.FAIL_REASONS, "unknown")},
                **m["counters"],
                **_performance(m["performance"]),
                "J2_partial": m["performance"]["partial"] if m["performance"] else None,
                "J_N": (m["pillars"] or {}).get("N"),
                **_pillar_shares(m["pillars"]),
                "issueCodes": " ".join(i.code for i in run.issues if i.scenario == number),
            })
    return Table("analisis", "Análisis",
                 "Una fila por sesión y escenario con todas las métricas del documento (sección 9.1).",
                 (*KEYS, *PERSON, *_ANALYSIS), tuple(rows))


# ── Resumen: una fila por dificultad, escenario e indicador (sección 9.2) ─────

def _stat_rows(add, code, label, stats, unit=""):
    for key, name in (("median", "mediana"), ("min", "mínimo"), ("max", "máximo")):
        add(code, f"{label} · {name}", stats[key], sessions=stats["n"], unit=unit)


def summary_rows(runs):
    """El resumen de cada escenario por dificultad, en formato largo."""
    rows = []
    for difficulty in sorted({r.difficulty for r in runs if r.difficulty in DIFFICULTIES}):
        group = [r for r in runs if r.difficulty == difficulty]
        versions = ", ".join(sorted({r.app_version or "sin versión" for r in group}))
        for number in SCENARIOS:
            s = metrics.summary(group, number)

            def add(code, indicator, value, part=None, whole=None, sessions=None, unit=""):
                rows.append({"difficulty": difficulty, "scenario": number, "scenarioName": s["meta"].name,
                             "code": code, "indicator": indicator, "value": value, "numerator": part,
                             "denominator": whole, "sessions": sessions, "unit": unit, "appVersions": versions})

            mc1 = s["MC1"]
            add("MC1", "Porcentaje de finalización (PG)", mc1["PG"], mc1["C"], mc1["n"], mc1["n"], "%")
            add("MC1", "Sesiones excluidas", sum(mc1["excluded"].values()), sessions=s["sessions"])
            _stat_rows(add, "MC2", "Tiempo validado", s["MC2"], "s")
            first = s["codes"][2]
            _stat_rows(add, first, "N", s["N"])
            if "K" in s:
                _stat_rows(add, first, "K", s["K"])
                add(first, "K · promedio de los disponibles", s["K"]["mean"], sessions=s["K"]["n"])
                add(first, "Sesiones sin K", s["K"]["without"], sessions=s["started"])
            if "F" in s:
                code = s["codes"][3]
                add(code, "PF · promedio de los individuales", s["F"]["mean"], sessions=s["F"]["sessions"], unit="%")
                add(code, "PF · global ΣF/ΣN", s["F"]["global"], s["F"]["part"], s["F"]["whole"],
                    s["F"]["sessions"], "%")
                c = s["consistency"]
                add(code, f"F coincide con {c['control']}", c["match"], whole=c["checked"], sessions=c["checked"])
            if "P1" in s:
                code = s["codes"][4]
                add(code, "P1 · promedio de los individuales", s["P1"]["mean"], sessions=s["P1"]["sessions"], unit="%")
                add(code, "P1 · global ΣA/ΣM", s["P1"]["global"], s["P1"]["part"], s["P1"]["whole"],
                    s["P1"]["sessions"], "%")
                add(code, "Sesiones con cobertura completa", s["P1"]["full"], whole=s["started"],
                    sessions=s["started"])
            if "reasons" in s and s["reasons"]["sessions"]:
                for key, label in (*metrics.FAIL_REASONS.items(), ("unknown", "Sin motivo")):
                    add("E1C", f"Ejecuciones fallidas · {label}", s["reasons"][key], sessions=s["reasons"]["sessions"])
            if "E3C" in s:
                e3c = s["E3C"]
                if e3c["share"]:
                    add("E3C", "Ajustadas · promedio de los individuales", e3c["share"]["mean"],
                        sessions=e3c["sessions"], unit="%")
                    add("E3C", "Ajustadas · global", e3c["share"]["global"], e3c["adjusted"], e3c["evaluable"],
                        e3c["sessions"], "%")
                _stat_rows(add, "E3C", "Mediana de |d|", e3c["median"])
                add("E3C", "Resoluciones óptimas", e3c["optimal"], whole=e3c["valued"], sessions=e3c["valued"])
            if "C" in s:
                _stat_rows(add, "E3B", "C", s["C"])
                add("E3B", "Pares evaluables", s["C"]["pairs"], sessions=s["started"])
                add("E3B", "Pares excluidos", s["C"]["excluded"], sessions=s["started"])
                _stat_rows(add, "E3A", "Ejecuciones sin resolución registrada", s["unsolved"])
            for p, j2 in s["performance"]["pillars"].items():
                if j2 is None:
                    continue  # no aplica
                name, code = pillars.PILLARS[p], f"E{number}J2"
                add(code, f"{name} · promedio de los individuales", j2["mean"], sessions=j2["sessions"], unit="%")
                add(code, f"{name} · global", j2["global"], j2["part"], j2["whole"], j2["sessions"], "%")
            add(f"E{number}J2", "Sesiones parciales", s["performance"]["partial"],
                whole=s["performance"]["sessions"], sessions=s["performance"]["sessions"])
            j, code = s["pillars"], f"E{number}J"
            for p, name in pillars.PILLARS.items():
                add(code, f"{name} · promedio de los individuales", (j["mean"] or {}).get(p),
                    sessions=j["sessions"], unit="%")
                add(code, f"{name} · global ΣS/ΣN", (j["global"] or {}).get(p), float(j["S"][p]), j["N"],
                    j["sessions"], "%")
            add(code, "Cobertura de clasificación", j["coverage"], j["N"], j["candidates"],
                j["sessions"] + j["without"], "%")
            for key, stats in s["counters"].items():
                if stats["n"]:
                    code = ("interacción" if key.startswith("chips") else "contexto" if number == 3
                            else s["codes"][4 if number == 1 else 3])
                    _stat_rows(add, code, key, stats)
                    add(code, f"{key} · total", stats["sum"], sessions=stats["n"])
    return rows


def summary_table(runs):
    columns = (
        Column("difficulty", "int", "Dificultad: 1 = básica, 2 = intermedia. Las dificultades no se mezclan"),
        Column("scenario", "int", "Escenario (1 a 4)"),
        Column("scenarioName", "text", "Actividad del escenario"),
        Column("code", "text", "Métrica del documento"),
        Column("indicator", "text", "Indicador del resumen"),
        Column("value", "float", "Valor. Vacío si no hay datos para calcularlo"),
        Column("numerator", "float", "Numerador del porcentaje, si lo es. En E1J–E4J y E1J2–E4J2 puede llevar fracciones"),
        Column("denominator", "int", "Denominador del porcentaje, si lo es"),
        Column("sessions", "int", "Sesiones que entran en el indicador"),
        Column("unit", "text", "Unidad del valor: %, s o vacía para conteos"),
        Column("appVersions", "text", "Versiones de la aplicación que entran en el grupo. Más de una: el resumen las "
                                      "mezcla"),
    )
    return Table("resumen", "Resumen", "El resumen por escenario y dificultad (sección 9.2): finalización, medianas "
                                       "y rangos, y los porcentajes de grupo de las dos maneras.",
                 columns, tuple(summary_rows(runs)))


# ── Eventos: una fila por evento de las listas que cuentan las métricas ───────

def events_table(runs):
    columns = (
        *KEYS,
        Column("participant", "text", "Código del estudiante"),
        Column("scenario", "int", "Escenario del evento"),
        Column("list", "text", "Lista del JSON: attempts, selections o placements"),
        Column("order", "int", "Orden en que se cuenta, desde 1: por seq (formato 1) o, sin él, por timestamp"),
        Column("index", "int", "Posición en la lista del JSON, desde 1: el desempate al ordenar"),
        Column("seq", "int", "Número del evento en la sesión (formato 1)"),
        Column("duplicate", "flag", "1 si repite el seq de otro evento: duplicado técnico, no cuenta"),
        Column("timestamp", "utc", "Momento del evento (UTC)"),
        Column("secondsFromScenarioStart", "float", "Segundos desde el inicio del escenario"),
        Column("durationSeconds", "float", "durationSeconds del evento, tal como viene"),
        Column("unit", "text", "Módulo (escenario 2) o receptáculo (escenario 4)"),
        Column("sequence", "text", f"Bloques de la ejecución, separados por '{SEQUENCE_SEPARATOR.strip()}'"),
        Column("repetitions", "int", "Repeticiones de la ejecución (escenario 3)"),
        Column("itemType", "text", "Tipo de objeto de la ejecución (escenario 3). Vacío si no se informó"),
        Column("remaining", "int", "Objetos de ese tipo que quedaban antes de ejecutar (escenario 3)"),
        Column("moved", "int", "Objetos que trasladó la ejecución (escenario 3, formato 1)"),
        Column("phaseCompleted", "flag", "1 si la ejecución dejó ese tipo de objeto en 0 (escenario 3, formato 1)"),
        Column("deviation", "int", "E3C: repetitions − remaining. 0 es una ejecución ajustada"),
        Column("failReason", "text", "Motivo del fallo de la ejecución (escenario 1, formato 1)"),
        Column("option", "text", "Opción elegida (escenario 2)"),
        Column("chip", "text", "Chip colocado (escenario 4)"),
        Column("selected", "flag", "1 si marcó la opción, 0 si la quitó (escenario 2)"),
        Column("result", "flag", "solved (escenarios 1 y 3) o correct (2 y 4), tal como lo etiqueta la aplicación"),
        Column("counted", "flag", "1 si el evento entra en N"),
        Column("firstOfUnit", "flag", "1 si es la primera decisión evaluable de su módulo o receptáculo (E2C, E4C)"),
    )
    rows = []
    for run in runs:
        for number, scenario in run.scenarios.items():
            for item in metrics.event_rows(scenario):
                event = item["event"]
                rows.append({
                    **_keys(run), "participant": run.person.get("participant", ""),
                    "scenario": number, "list": scenario.meta.events_key, "order": item["order"], "seq": item["seq"],
                    "duplicate": item["duplicate"],
                    "index": item["index"],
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
                    "deviation": item["deviation"],
                    "failReason": event.get("failReason") if number == 1 else None,
                    "option": event.get("option"),
                    "chip": event.get("chip"),
                    "selected": item["selected"],
                    "result": item["result"],
                    "counted": item["counted"],
                    "firstOfUnit": item["first"],
                })
    return Table("eventos", "Eventos",
                 "Una fila por ejecución, selección o colocación, en el orden en que se cuentan.",
                 columns, tuple(rows))


def units_table(runs):
    columns = (
        *KEYS,
        Column("participant", "text", "Código del estudiante"),
        Column("scenario", "int", "Escenario: 2 (módulos) o 4 (receptáculos)"),
        Column("unit", "text", "Módulo o receptáculo"),
        Column("N", "int", "E2A, E4A: decisiones evaluables en esta unidad"),
        Column("F", "int", "E2B, E4B: decisiones incorrectas en esta unidad"),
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


# ── Pilares: J2.0 (una fila por sesión, escenario y pilar) y J1.0 ─────────────

def pillars_table(runs):
    columns = (
        *KEYS,
        Column("participant", "text", "Código del estudiante"),
        Column("scenario", "int", "Escenario (1 a 4). No se juntan escenarios"),
        Column("scenarioName", "text", "Actividad del escenario"),
        Column("pillar", "text", "D, TD, PA o RP"),
        Column("pillarName", "text", "Nombre del pilar"),
        Column("rules", "text", "Versión de las reglas. J2.0 es provisional, pendiente de aprobación"),
        Column("state", "text", "ok; NA: las reglas no evalúan ese pilar ahí; NC: se evalúa, pero faltan datos; "
                                "notStarted: escenario no iniciado"),
        Column("value", "float", "Indicador de desempeño, de 0 a 100: part / whole × 100, con un decimal. No prueba "
                                 "por sí solo el dominio del pilar"),
        Column("part", "float", "Numerador"),
        Column("whole", "int", "Denominador"),
        Column("partial", "flag", "1 si el escenario no se completó"),
        Column("progressDone", "int", "En un parcial, lo que llegó a resolver"),
        Column("progressTotal", "int", "En un parcial, lo que pedía el escenario"),
        Column("G_excluded", "text", "Por qué no entra en los promedios de grupo (igual que MC1)"),
        Column("how", "text", "Cómo se calcula ese pilar en ese escenario"),
    )
    rows = []
    for run in runs:
        for number in SCENARIOS:
            m = metrics.measure(run, number)
            found = m["performance"]
            allowed = indicators.applies(number, run.difficulty)
            for p, name in pillars.PILLARS.items():
                row = {**_keys(run), "participant": run.person.get("participant", ""), "scenario": number,
                       "scenarioName": SCENARIOS[number].name, "pillar": p, "pillarName": name,
                       "rules": indicators.RULES, "state": "NA", "G_excluded": m["G_why"]}
                if p in allowed:
                    row["how"] = indicators.HOW[number, p]
                    row["state"] = "notStarted"
                if p in allowed and found:
                    value, (part, whole) = found["values"][p], found["parts"][p]
                    row.update(state="NC" if value is None else "ok", value=value, part=float(part), whole=whole,
                               partial=found["partial"])
                    if found["progress"]:
                        row.update(progressDone=found["progress"][0], progressTotal=found["progress"][1])
                rows.append(row)
    return Table("pilares", "Pilares", "El indicador de desempeño por pilar (E1J2 a E4J2, provisional): una fila por "
                                       "sesión, escenario y pilar.", columns, tuple(rows))


def distribution_table(runs):
    columns = (
        *KEYS,
        Column("participant", "text", "Código del estudiante"),
        Column("scenario", "int", "Escenario (1 a 4). No se juntan escenarios"),
        Column("scenarioName", "text", "Actividad del escenario"),
        Column("rules", "text", "Versión de las reglas. Se aceptan true/false como 1/0"),
        Column("started", "flag", "1 si el JSON trae started = true; si no, el escenario no se procesa"),
        Column("listMissing", "flag", "1 si falta la lista de eventos"),
        Column("received", "int", "Entradas recibidas"),
        Column("deselected", "int", "Deselecciones excluidas (E2)"),
        Column("invalid", "int", "Entradas que no se pueden clasificar"),
        Column("N", "int", "Registros clasificables"),
        Column("coverage", "float", "N / (received − deselected) × 100. Vacío es NC"),
        Column("duplicates", "int", "Entradas idénticas a otra anterior o con su mismo seq: se señalan y siguen contando"),
        Column("booleans", "int", "Registros cuyo solved o correct vino como true/false"),
        Column("R", "int", "E3J: registros con repetitions > 1"),
        *(Column(f"S_{p}", "float", f"Unidades asignadas a {name.lower()}") for p, name in pillars.PILLARS.items()),
        *(Column(f"J_{p}", "float", f"% de registros asignados a {name.lower()}: 100 × S / N, con un decimal y los "
                                    "cuatro sumando 100. No mide dominio ni acierto. Vacío es NC")
          for p, name in pillars.PILLARS.items()),
    )
    rows = []
    for run in runs:
        for number in SCENARIOS:
            found = metrics.measure(run, number)["pillars"]
            row = {**_keys(run), "participant": run.person.get("participant", ""), "scenario": number,
                   "scenarioName": SCENARIOS[number].name, "rules": pillars.RULES, "started": found is not None}
            if found is not None:
                row.update({key: found[key] for key in ("received", "deselected", "invalid", "N", "coverage",
                                                        "duplicates", "booleans")},
                           listMissing=found["missing"], R=found["repeated"] if number == 3 else None,
                           **{f"S_{p}": float(found["S"][p]) for p in pillars.PILLARS},
                           **_pillar_shares(found))
            rows.append(row)
    return Table("pilares_j1", "Pilares J1.0", "La distribución automática de registros por pilar (E1J a E4J): qué parte de "
                                       "los registros se asigna a cada uno. No mide dominio.",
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


BUILDERS = (analysis_table, summary_table, sessions_table, events_table, units_table, pillars_table,
            distribution_table, issues_table)


def build_tables(runs):
    """Todas las tablas del recorte, con el diccionario al final."""
    tables = [build(runs) for build in BUILDERS]
    return [*tables, dictionary_table(tables)]

