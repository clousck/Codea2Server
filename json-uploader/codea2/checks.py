"""Avisos de integridad: las verificaciones técnicas de la sección 8 del documento de métricas.

Esta telemetría no falla reventando: falla saliendo a cero. Un escenario que nunca
arrancó o un contador que nadie incrementó dan un JSON válido y vacío. Aquí se busca
lo que huele a cable olvidado. Son avisos y no errores: nada se corrige por suposición.
Los del cronómetro acompañan a MC2 como contexto (metrics.TIME_ISSUES), sin corregirlo.
"""

from collections import defaultdict
from datetime import timedelta

from .model import END_REASONS, FORMAT, Issue, as_flag, as_float, as_int, is_selected, parse_utc

# Margen para dar un evento por posterior al fin de su escenario. Hacia el inicio no hay
# margen: el reto se abre antes de la narración, así que un evento anterior, aunque sea
# por milésimas, es un reto que se abrió tarde.
_SLACK = timedelta(seconds=1)

# Diferencia entre totalSeconds y el reloj a partir de la cual se avisa
_CLOCK_TOLERANCE = 2.0

# Visor parado: la sesión duró en el reloj más de esto por encima de su totalSeconds
_IDLE_TOLERANCE = 60.0

# Dos eventos idénticos más juntos que esto son con toda probabilidad un doble registro
_DOUBLE = timedelta(seconds=0.5)

# Formato 1: margen para totalSeconds = endedUtc − challengeStartedUtc − pausedSeconds
_BALANCE_TOLERANCE = 1.0

# Formato 1: un evento cuya hora retrocede más que esto respecto al anterior en orden de seq
_ORDER_TOLERANCE = timedelta(seconds=0.5)


def seq_of(event):
    """El seq de un evento (formato 1), o None si no trae uno válido."""
    value = event.get("seq")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def check_run(run):
    issues = []

    def add(code, message, scenario=None):
        issues.append(Issue(code, scenario, message))

    if run.file.status == "repaired":
        add("json_cortado", "El JSON estaba cortado y se recuperó cerrando las estructuras abiertas: "
                            "puede faltar el final de la sesión.")
    if run.pin and run.session_id is not None and run.file.name != run.expected_name:
        add("nombre_distinto", f"El nombre del archivo no coincide con su contenido: sería {run.expected_name}.")
    if run.format_version is not None and run.format_version != FORMAT:
        add("formato", f"formatVersion {run.format_version}: este servidor lee el formato {FORMAT}. Lo que "
                       "haya cambiado puede quedar sin leer.")
    if run.format_version is not None and run.end_reason not in ("completed", "quit", "appClosed"):
        add("sin_motivo_cierre", "La sesión no trae endReason: la app se cerró sin cerrar la sesión o el "
                                 "archivo se subió a mitad de partida.")
    if run.difficulty not in (1, 2):
        add("dificultad", f"Dificultad desconocida ({run.raw.get('difficulty')!r}): se esperaba 1 o 2.")
    if run.started_at is None:
        add("sin_inicio", "La sesión no tiene un startedUtc válido.")
    if run.ended_at is None:
        add("sin_cierre", "La sesión no se cerró (endedUtc vacío): la app terminó antes de cerrar "
                          "la run o el archivo se subió a mitad de partida.")
    elif run.started_at and run.ended_at < run.started_at:
        add("reloj", "endedUtc es anterior a startedUtc.")
    else:
        total = as_float(run.raw.get("totalSeconds"))
        clock = (run.ended_at - run.started_at).total_seconds() if run.started_at else None
        if total is not None and clock is not None and clock - total > _IDLE_TOLERANCE:
            add("visor_parado", f"Entre startedUtc y endedUtc pasaron {clock / 60:.0f} min, pero la sesión registró "
                                f"{total / 60:.0f} min: el visor estuvo parado (en Setup, en el tutorial o en "
                                "pausa). La duración de la sesión usa totalSeconds.")

    for number, scenario in run.scenarios.items():
        _check_scenario(run, number, scenario, add)
    return issues


def _check_scenario(run, number, scenario, add):
    if not scenario.present:
        add("sin_registro", "El JSON no trae este escenario.", number)
        return

    events = scenario.events
    later_started = any(s.started for n, s in run.scenarios.items() if n > number)

    if not scenario.started:
        if events:
            add("eventos_sin_inicio", f"Tiene {len(events)} evento(s) pero figura como no iniciado: "
                                      "el reto no llegó a abrirse.", number)
        elif later_started:
            add("no_iniciado", "No se inició, pero un escenario posterior sí.", number)
        return

    if scenario.started_at is None:
        add("sin_inicio", "Figura como iniciado, pero sin startedUtc.", number)

    solved = [e for e in events if scenario.meta.events_key == "attempts" and as_flag(e.get("solved"))]
    if scenario.completed:
        if not events:
            add("sin_eventos", "Completado sin ningún evento registrado.", number)
        elif scenario.meta.events_key == "attempts" and not solved:
            add("sin_resuelto", "Completado, pero ninguna ejecución quedó marcada como resuelta.", number)
    else:
        if solved:
            add("resuelto_sin_completar", "Hay un intento resuelto, pero el escenario no figura "
                                          "como completado.", number)
        # Una sala que agota su tiempo cede el paso a la siguiente: ahí no hay nada raro
        if later_started and not scenario.timed_out:
            add("sin_completar", "Quedó sin completar, pero un escenario posterior sí se inició.", number)

    if scenario.completed and scenario.timed_out:
        add("agotado_y_completado", "Figura a la vez como completado y con el tiempo agotado.", number)

    if run.format_version is not None and scenario.end_reason not in END_REASONS:
        add("sin_motivo_cierre", f"endReason {scenario.end_reason!r}: se esperaba uno de "
                                 f"{', '.join(END_REASONS)}.", number)

    stamps = [parse_utc(e.get("timestamp")) for e in events]
    start = scenario.challenge_start
    if start:
        early = sum(1 for t in stamps if t and t < start)
        if early:
            since = "del reto (challengeStartedUtc)" if scenario.challenge_started_at else "del escenario"
            add("evento_antes", f"{early} evento(s) con hora anterior al inicio {since}: el reto se abrió "
                                "después de que el niño empezara, y totalSeconds se queda corto.", number)
    if scenario.ended_at:
        late = sum(1 for t in stamps if t and t > scenario.ended_at + _SLACK)
        if late:
            add("evento_despues", f"{late} evento(s) con hora posterior al fin del escenario.", number)

    clock, total = scenario.clock_seconds, scenario.total_seconds
    if scenario.challenge_started_at:
        _check_balance(scenario, number, add)
    elif scenario.completed and clock is not None and total is not None:
        if clock - total > _CLOCK_TOLERANCE:
            # El cronómetro del juego se para con el visor en pausa: totalSeconds es el tiempo de
            # juego y sigue valiendo para MC2. Se avisa solo para que conste
            add("pausa", f"El visor estuvo en pausa {clock - total:.1f} s (reloj {clock:.1f} s, "
                         f"cronómetro {total:.1f} s). El cronómetro ya no cuenta la pausa: el tiempo vale "
                         "para MC2.", number)
        elif total - clock > _CLOCK_TOLERANCE:
            add("tiempo_distinto", f"totalSeconds ({total:.1f} s) supera en {total - clock:.1f} s al reloj "
                                   f"entre startedUtc y endedUtc ({clock:.1f} s): el cronómetro contó tiempo "
                                   "que no pasó.", number)

    # Una ejecución que dura más que el escenario entero: el cronómetro o la duración traen otra fase
    if total:
        longer = [d for d in (as_float(e.get("durationSeconds")) for e in events) if d is not None and d > total]
        if longer:
            add("duracion_mayor", f"{len(longer)} evento(s) con durationSeconds mayor que totalSeconds "
                                  f"({max(longer):.2f} s frente a {total:.2f} s): hay que comprobar qué mide cada "
                                  "cronómetro antes de usar el tiempo.", number)

    _check_counters(scenario, number, events, add)
    if events and all(seq_of(e) is not None for e in events):
        _check_seq(scenario, number, add)
    else:
        _check_doubles(scenario, number, add)


def _check_balance(scenario, number, add):
    """Formato 1: totalSeconds = endedUtc − challengeStartedUtc − pausedSeconds (A2.4 del prompt)."""
    paused, total = scenario.paused_seconds or 0.0, scenario.total_seconds
    if scenario.open_pauses:
        # Guardado en mitad de una pausa: pausedSeconds no la incluye entera, así que no se cuadra
        add("pausa_abierta", f"{len(scenario.open_pauses)} pausa(s) sin cerrar (endUtc vacío): la sesión se guardó con "
                             "el visor en pausa. No se comprueba el cronómetro.", number)
        return
    if paused > 0:
        add("pausa", f"El reto estuvo en pausa {paused:.1f} s ({len(scenario.pauses)} pausa(s)). El cronómetro no "
                     "la cuenta: el tiempo vale para MC2.", number)
    if not scenario.completed or scenario.ended_at is None or total is None:
        return
    expected = (scenario.ended_at - scenario.challenge_started_at).total_seconds() - paused
    if abs(total - expected) > _BALANCE_TOLERANCE:
        add("tiempo_incoherente", f"totalSeconds ({total:.1f} s) no cuadra con endedUtc − challengeStartedUtc − "
                                  f"pausedSeconds ({expected:.1f} s): el cronómetro no mide lo que dice.", number)


def _check_seq(scenario, number, add):
    """Formato 1 (regla 3 del documento del 01/12/2026): una copia con el mismo seq y el mismo
    contenido cuenta una vez; el mismo seq con otro contenido es un conflicto y deja NC lo que se
    calcula con esa lista."""
    seen, copies, conflicts = {}, 0, set()
    for event in scenario.events:
        seq = seq_of(event)
        if seq in seen:
            if seen[seq] == event:
                copies += 1
            else:
                conflicts.add(seq)
        else:
            seen[seq] = event
    if copies:
        add("duplicado_tecnico", f"{copies} copia(s) de un evento con el mismo seq y el mismo contenido: cuentan una "
                                 "sola vez.", number)
    if conflicts:
        add("conflicto_seq", f"seq {', '.join(map(str, sorted(conflicts)))} repetido con otro contenido: las métricas "
                             "de esta lista quedan NC.", number)
    ordered = sorted(seen.values(), key=seq_of)
    stamps = [parse_utc(e.get("timestamp")) for e in ordered]
    backwards = sum(1 for x, y in zip(stamps, stamps[1:]) if x and y and y < x - _ORDER_TOLERANCE)
    if backwards:
        add("orden_distinto", f"En {backwards} caso(s) la hora retrocede al seguir el orden de seq. Se cuenta por "
                              "timestamp; si cambia una primera respuesta, ese indicador queda NC.", number)


def _fingerprint(event):
    """Lo que hace igual a dos eventos, sin la hora ni la duración."""
    return tuple(sorted((k, repr(v)) for k, v in event.items() if k not in ("timestamp", "durationSeconds")))


def _check_doubles(scenario, number, add):
    """Dos eventos idénticos casi a la vez. No se quitan del conteo: el documento (8.3) pide
    verificar los duplicados técnicos con la aplicación antes de descartarlos."""
    for kind, events in (("evento(s)", scenario.events),):
        doubles, previous = 0, None
        for event in events:
            moment = parse_utc(event.get("timestamp"))
            if previous and moment and previous[0] and moment - previous[0] < _DOUBLE \
                    and _fingerprint(event) == previous[1]:
                doubles += 1
            previous = (moment, _fingerprint(event))
        if doubles:
            add("duplicado_tecnico", f"{doubles} {kind} idéntico(s) al anterior con menos de 0,5 s de diferencia: "
                                     "probable doble registro. Siguen contando; exclúyase la sesión o corríjase a mano "
                                     "si se confirma.", number)


def _check_counters(scenario, number, events, add):
    """Lo contado en la lista frente al contador de la aplicación (sección 8.4).

    En el escenario 3, solved = 0 y failedAttempts tienen significados distintos: no se comparan.
    """
    def mismatch(key, counted, what):
        stored = as_int(scenario.raw.get(key))
        if stored is not None and stored != counted:
            add("contador", f"{key} vale {stored}, pero en la lista hay {counted} {what}. Se conservan los dos "
                            "valores.", number)

    if number == 1:
        failed = sum(1 for e in events if e.get("solved") in (0, False, "0", "false", "False"))
        mismatch("failedAttempts", failed, "ejecución(es) con solved = 0")
        unexplained = sum(1 for e in events if "failReason" in e and e.get("solved") in (0, False)
                          and not str(e.get("failReason") or "").strip())
        if unexplained:
            add("sin_motivo_fallo", f"{unexplained} ejecución(es) con solved = 0 sin failReason.", number)
    elif number == 2:
        wrong = sum(1 for e in events if is_selected(e) and not as_flag(e.get("correct")))
        mismatch("wrongSelections", wrong, "selección(es) incorrecta(s)")
    elif number == 4:
        wrong = sum(1 for e in events if not as_flag(e.get("correct")))
        mismatch("wrongPlacements", wrong, "colocación(es) incorrecta(s)")

    if number == 3:
        untyped = sum(1 for e in events if not str(e.get("itemType") or "").strip())
        if untyped:
            add("sin_tipo", f"{untyped} ejecución(es) sin itemType: esos pares quedan fuera de E3B.", number)

    # Soltar más de lo que se agarró no puede pasar: apunta a agarres atribuidos a otro escenario
    for grabbed_key, released_key in (("blocksGrabbed", "blocksReleased"), ("chipsGrabbed", "chipsReleased")):
        grabbed, released = scenario.counter(grabbed_key), scenario.counter(released_key)
        if grabbed is not None and released is not None and released > grabbed:
            add("agarres", f"{released_key} ({released}) supera a {grabbed_key} ({grabbed}).", number)


def cross_checks(runs):
    """Avisos que dependen de comparar sesiones entre sí. Devuelve {id de sesión: [avisos]}."""
    found = defaultdict(list)
    by_identity = defaultdict(list)
    for run in runs:
        if run.pin and run.session_id is not None:
            by_identity[(run.pin, run.session_id, run.device_id)].append(run)

    for group in by_identity.values():
        if len(group) < 2:
            continue
        for run in group:
            same = [o.file.name for o in group if o is not run and o.started_at == run.started_at]
            other = [o.file.name for o in group if o is not run and o.started_at != run.started_at]
            if same:
                found[run.id].append(Issue("duplicada", None, (
                    f"Es la misma sesión que {', '.join(same)} (mismo pin, sessionId e inicio): "
                    "cuenta doble mientras no se excluya una.")))
            if other:
                found[run.id].append(Issue("pin_repetido", None, (
                    f"Comparte pin y sessionId con {', '.join(other)}, pero empezó a otra hora: "
                    "dos visores usaron el mismo PIN con el mismo contador.")))
    return found


def roster_checks(runs, students):
    """pin_desconocido: el código no está en la lista de estudiantes. Devuelve {id: [avisos]}.

    Solo con lista: antes de cargarla, todas las sesiones lo darían.
    """
    found = defaultdict(list)
    for run in runs:
        code = run.person.get("participant", "")
        if students and code and code not in students:
            found[run.id].append(Issue("pin_desconocido", None, (
                f"El código {code} no está en la lista de estudiantes. Si el PIN se tecleó mal en el visor, "
                "corrígelo en la sesión; si es un estudiante nuevo, añádelo en Personas.")))
    return found
