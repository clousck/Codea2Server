"""Quién jugó cada sesión y quién la supervisó, a partir del PIN y de las listas de Personas.

La ficha de observación ya no vive en el panel: se lleva por fuera. Aquí solo queda lo que
hace falta para unir cada JSON con una persona y la calificación que se anota por sesión.

- El participante es el PIN de 4 cifras. Si el visor recibió uno mal tecleado, se corrige en el
  panel (pinFix) sin tocar el JSON.
- El supervisor es el que la lista de estudiantes asigna a ese código. Un código que no está en
  la lista toma como supervisor sus dos primeras cifras (los bloques 07 → 0701, 0702…).
"""

import re

_GRADE = re.compile(r"^\d{1,3}(?:[.,]\d{1,2})?$")
GRADE_MAX = 100


def valid_code(value):
    """Un código de estudiante: el PIN de 4 cifras."""
    value = str(value or "")
    return len(value) == 4 and value.isdigit()


def supervisor_code(pin):
    """Los dos primeros dígitos del PIN: 0701 → 07. Vacío si el PIN no tiene esa forma."""
    pin = str(pin or "")
    return pin[:2] if len(pin) >= 3 and pin[:2].isdigit() else ""


def resolve(entry, pin, supervisors, students):
    """La identidad de una sesión con lo guardado en el panel (entry) y las listas.

    - participant: el PIN corregido en el panel o, si no, el del visor.
    - participantName: su nombre en la lista. No se descarga: son datos de menores.
    - supervisor / supervisorName: los de la lista de estudiantes o, si el código no está, los de
      sus dos primeras cifras.
    """
    pin = str(pin or "")
    fixed = str(entry.get("pinFix") or "")
    code = fixed if valid_code(fixed) else pin
    student = students.get(code)
    supervisor = student["supervisor"] if student else supervisor_code(code)
    return {
        "participant": code,
        "visorPin": pin,
        "pinCorrected": valid_code(fixed) and fixed != pin,
        "participantName": student["name"] if student else "",
        "listed": student is not None,
        "retired": bool(student and student.get("retired")),
        "supervisor": supervisor,
        "supervisorName": supervisors.get(supervisor, ""),
        "supervisorListed": supervisor in supervisors,
    }


def parse_grade(text):
    """La calificación escrita en el panel: (valor normalizado, error).

    Vacía borra la calificación. Admite coma o punto decimal, hasta dos decimales, de 0 a 100.
    """
    text = str(text or "").strip()
    if not text:
        return "", None
    if not _GRADE.match(text) or float(text.replace(",", ".")) > GRADE_MAX:
        return None, f"La calificación tiene que ser un número de 0 a {GRADE_MAX}: «{text}» no se guardó."
    return text.replace(",", "."), None


def grade_value(text):
    """La calificación guardada como número, o None."""
    try:
        return float(text) if text else None
    except ValueError:
        return None
