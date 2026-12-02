"""Servidor de CODEA 2: recibe los JSON de sesión del visor y los muestra en un panel."""

import csv
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import time
from collections import Counter
from dataclasses import replace
from datetime import datetime, timedelta
from functools import wraps
from urllib.parse import urlsplit

from flask import (Flask, Response, abort, flash, redirect, render_template, request,
                   send_from_directory, session, url_for)
from flask.sessions import SecureCookieSessionInterface
from werkzeug.utils import secure_filename

from codea2 import exports, metrics, people, tables
from codea2.dataset import Dataset
from codea2.model import DIFFICULTIES, SCENARIOS, ZONE, Filters
from codea2.store import ALLOWED_EXTENSIONS, Store

app = Flask(__name__)

UPLOAD_DIR = os.environ.get("UPLOAD_DIR", "/data/uploads")
API_KEY = os.environ.get("UPLOAD_API_KEY", "cambia-esto-por-algo-random")

# Sin contraseña propia, el panel se abre con la clave de subida: los datos de los niños
# no quedan a la vista de cualquiera por un despliegue sin configurar.
DASHBOARD_PASSWORD = os.environ.get("DASHBOARD_PASSWORD") or API_KEY
# Con DASHBOARD_PUBLIC=1 se puede mirar y descargar sin entrar; editar sigue pidiendo contraseña
DASHBOARD_PUBLIC = os.environ.get("DASHBOARD_PUBLIC", "").strip().lower() in ("1", "true", "si", "sí")

store = Store(UPLOAD_DIR)
dataset = Dataset(store)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%Y-%m-%d %H:%M:%S")
log = logging.getLogger("codea2")

# La clave de la cookie sale de la contraseña: cambiarla cierra todas las sesiones abiertas
app.secret_key = os.environ.get("SECRET_KEY") or hashlib.sha256(
    f"codea2-panel:{DASHBOARD_PASSWORD}".encode()).hexdigest()
app.config.update(
    MAX_CONTENT_LENGTH=16 * 1024 * 1024,
    SESSION_COOKIE_NAME="codea2_panel",
    SESSION_COOKIE_SAMESITE="Lax",
    PERMANENT_SESSION_LIFETIME=timedelta(days=30),
)

app.jinja_env.trim_blocks = True
app.jinja_env.lstrip_blocks = True


class _SessionInterface(SecureCookieSessionInterface):
    def get_cookie_secure(self, app):
        # Por el túnel la cookie viaja solo por HTTPS; en la red local, por http://raspberrypi, también sirve
        return request.is_secure


app.session_interface = _SessionInterface()


# ── Subida desde el visor ─────────────────────────────────────────────────────

def _same(given, expected):
    """Comparación en tiempo constante. Un valor vacío nunca coincide con nada."""
    if not given or not expected:
        return False
    return hmac.compare_digest(given.encode(), expected.encode())


def require_api_key(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not _same(request.headers.get("X-API-Key"), API_KEY):
            abort(401, description="invalid or missing API key")
        return f(*args, **kwargs)
    return decorated


def _save(file):
    """Valida y guarda un archivo subido. Devuelve (nombre guardado, error)."""
    # secure_filename neutraliza rutas tipo ../../ en el nombre que llega del cliente
    filename = secure_filename(file.filename or "")
    if not filename:
        return None, "empty filename"
    if not filename.lower().endswith(ALLOWED_EXTENSIONS):
        return None, "must be .json or .csv"
    saved_as = store.save_upload(filename, file)
    log.info("subida %s guardada como %s desde %s", filename, saved_as, request.remote_addr)
    return saved_as, None


@app.route('/upload', methods=['POST'])
@require_api_key
def upload_telemetry():
    if 'file' not in request.files:
        return {"error": "no file field"}, 400

    saved_as, error = _save(request.files['file'])
    if error:
        return {"error": error}, 400
    return {"status": "ok", "saved_as": saved_as}, 200


@app.route('/health', methods=['GET'])
def health():
    return {"status": "alive"}, 200


# ── Acceso al panel ───────────────────────────────────────────────────────────

_FAILED_LOGINS = {}
_MAX_FAILURES, _LOCKOUT = 8, 600


def _logged_in():
    if session.get("auth"):
        return True
    # Para descargar desde un script: autenticación básica, con cualquier usuario
    basic = request.authorization
    return bool(basic and basic.password and _same(basic.password, DASHBOARD_PASSWORD))


def _deny():
    if "text/html" in request.headers.get("Accept", "") and not request.authorization:
        # Tras entrar se vuelve a donde se iba; a un formulario enviado no se puede volver
        back = request.full_path.rstrip("?") if request.method == "GET" else None
        return redirect(url_for("login", next=back))
    return Response("Hace falta la contraseña del panel.\n", 401,
                    {"WWW-Authenticate": 'Basic realm="CODEA 2"', "Content-Type": "text/plain; charset=utf-8"})


def viewer(view):
    """Páginas y descargas de solo lectura."""
    @wraps(view)
    def decorated(*args, **kwargs):
        if DASHBOARD_PUBLIC or _logged_in():
            return view(*args, **kwargs)
        return _deny()
    return decorated


def editor(view):
    """Lo que cambia algo: excluir sesiones, notas, subir archivos. Siempre con contraseña."""
    @wraps(view)
    def decorated(*args, **kwargs):
        if not session.get("auth"):
            return _deny()
        if not _same(request.form.get("csrf") or request.headers.get("X-CSRF-Token"), session.get("csrf")):
            abort(400, description="Formulario caducado: recarga la página y vuelve a intentarlo.")
        return view(*args, **kwargs)
    return decorated


def _csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return session["csrf"]


def _safe_next(target):
    """Solo rutas de este mismo sitio: nunca redirigir a donde diga un enlace ajeno."""
    parts = urlsplit(target or "")
    if parts.scheme or parts.netloc or not parts.path.startswith("/") or parts.path.startswith("//"):
        return url_for("metricas")
    return target


@app.route("/login", methods=["GET", "POST"])
def login():
    target = _safe_next(request.values.get("next"))
    if session.get("auth"):
        return redirect(target)

    error = None
    if request.method == "POST":
        now = time.time()
        if len(_FAILED_LOGINS) > 2000:
            _FAILED_LOGINS.clear()
        failures = [t for t in _FAILED_LOGINS.get(request.remote_addr, []) if now - t < _LOCKOUT]
        if len(failures) >= _MAX_FAILURES:
            error = "Demasiados intentos. Espera unos minutos."
        elif _same(request.form.get("password"), DASHBOARD_PASSWORD):
            _FAILED_LOGINS.pop(request.remote_addr, None)
            session.clear()
            session["auth"] = True
            session.permanent = True
            return redirect(target)
        else:
            _FAILED_LOGINS[request.remote_addr] = failures + [now]
            log.warning("contraseña incorrecta desde %s", request.remote_addr)
            error = "Contraseña incorrecta."
    return render_template("login.html", error=error, target=target), 401 if error else 200


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ── Páginas ───────────────────────────────────────────────────────────────────

def _scope():
    """El recorte de la URL y las sesiones que deja: lo que comparten páginas y descargas."""
    filters = Filters.from_args(request.args)
    runs = dataset.runs()
    matching = filters.apply(runs, with_excluded=True)
    included = [r for r in matching if not r.left_out]
    # Las versiones que hay con el resto del recorte, para elegir una
    others = replace(filters, version=None).apply(runs)
    return {
        "filters": filters,
        "matching": matching,
        "runs": included,
        "excluded_count": len(matching) - len(included),
        "app_versions": sorted({r.app_version for r in others}),
    }


@app.route("/")
@viewer
def metricas():
    scope = _scope()
    filters, runs = scope["filters"], scope["runs"]
    if filters.difficulty is None:
        # Las dificultades no se mezclan: sin elegir, se entra por la que más sesiones tiene
        counts = [sum(1 for r in runs if r.difficulty == d) for d in DIFFICULTIES]
        busiest = list(DIFFICULTIES)[counts.index(max(counts))]
        return redirect(url_for("metricas", **filters.query(difficulty=busiest)))
    versions = Counter(r.app_version for r in runs)
    if filters.version is None and len(versions) > 1:
        # Las versiones tampoco se mezclan (sección 11): sin elegir, la que más sesiones tiene
        return redirect(url_for("metricas", **filters.query(version=versions.most_common(1)[0][0])))
    return render_template(
        "metricas.html", **scope,
        summaries=[metrics.summary(runs, number) for number in SCENARIOS],
        legacy_count=sum(1 for r in scope["matching"] if r.legacy and not r.excluded and r.left_out),
    )


@app.route("/sesiones")
@viewer
def sesiones():
    scope = _scope()
    return render_template("sesiones.html", **scope, rows=list(reversed(scope["matching"])))


@app.route("/sesiones/<run_id>")
@viewer
def sesion(run_id):
    runs = dataset.runs()
    run = next((r for r in runs if r.id == run_id), None)
    if run is None:
        abort(404, description="No hay ninguna sesión con ese nombre.")
    index = runs.index(run)
    return render_template(
        "sesion.html", run=run,
        measures={n: metrics.measure(run, n) for n in run.scenarios},
        events={n: metrics.event_rows(s, run.format_version is not None) for n, s in run.scenarios.items()},
        previous=runs[index - 1] if index else None,
        following=runs[index + 1] if index + 1 < len(runs) else None,
        raw=json.dumps(run.raw, ensure_ascii=False, indent=2),
    )


@app.route("/sesiones/<run_id>/estado", methods=["POST"])
@editor
def sesion_estado(run_id):
    run = dataset.get(run_id)
    if run is None:
        abort(404)
    fields = {}
    # El formulario manda un "0" oculto y, si la casilla está marcada, un "1" detrás: vale el último
    excluded = request.form.getlist("excluded")
    if excluded:
        fields["excluded"] = excluded[-1] == "1"
    if "pinFix" in request.form:
        pin_fix = request.form["pinFix"].strip()
        if pin_fix and not people.valid_code(pin_fix):
            flash(f"El PIN corregido tiene que ser de 4 cifras: «{pin_fix}» no se guardó.", "error")
        else:
            fields["pinFix"] = pin_fix
    if "note" in request.form:
        fields["note"] = people.clean_note(request.form["note"])
    store.set_state(run.file.name, **fields)
    if request.headers.get("X-Requested-With") == "fetch":
        return {"status": "ok"}
    target = request.form.get("next")
    return redirect(_safe_next(target) if target else url_for("sesion", run_id=run_id))


@app.route("/datos")
@viewer
def datos():
    scope = _scope()
    runs = scope["matching"] if scope["filters"].with_excluded else scope["runs"]
    return render_template("datos.html", **scope, tables=tables.build_tables(runs), preview=25,
                           cell=exports.plain)


# ── Personas: supervisores y participantes ────────────────────────────────────

def signed_in(view):
    """Solo con contraseña, también con el panel público: aquí hay nombres de niños."""
    @wraps(view)
    def decorated(*args, **kwargs):
        return view(*args, **kwargs) if session.get("auth") else _deny()
    return decorated


def _clean_name(value):
    return " ".join(str(value or "").split())[:80]


@app.route("/personas")
@signed_in
def personas():
    supervisors, students = store.supervisors(), store.students()
    runs = dataset.runs()
    sessions_of = {}
    for run in runs:
        if not run.excluded:
            sessions_of.setdefault(run.person["participant"], []).append(run)
    by_supervisor = {}
    for code, student in students.items():
        by_supervisor[student["supervisor"]] = by_supervisor.get(student["supervisor"], 0) + 1
    # Lo que aún no cuadra con las listas
    unknown = [r for r in runs if not r.excluded and students and not r.person["listed"]]
    missing = sorted({s["supervisor"] for s in students.values()} - set(supervisors))
    chosen = request.args.get("supervisor", "")
    shown = {c: s for c, s in students.items() if not chosen or s["supervisor"] == chosen}
    return render_template("personas.html", supervisors=supervisors, students=shown, all_students=students,
                           sessions_of=sessions_of, by_supervisor=by_supervisor, unknown=unknown, missing=missing,
                           chosen=chosen, suggested=request.args.get("codigo", ""))


@app.route("/personas/supervisores", methods=["POST"])
@editor
def personas_supervisor():
    code, name = request.form.get("code", "").strip(), _clean_name(request.form.get("name"))
    if not (len(code) == 2 and code.isdigit()):
        flash("El código del supervisor son dos cifras: las dos primeras de los códigos de sus estudiantes "
              "(07 para 0701, 0702…).", "error")
    elif not name:
        flash("Falta el nombre del supervisor.", "error")
    else:
        existed = code in store.supervisors()
        store.set_supervisor(code, name)
        flash(f"Supervisor {code} {'renombrado' if existed else 'añadido'}: {name}.", "ok")
    return redirect(url_for("personas"))


@app.route("/personas/supervisores/<code>/quitar", methods=["POST"])
@editor
def personas_supervisor_quitar(code):
    used = sum(1 for s in store.students().values() if s["supervisor"] == code)
    if used:
        flash(f"El supervisor {code} tiene {used} estudiante(s) en la lista: pásalos a otro supervisor antes de "
              "quitarlo, o cámbiale el nombre.", "error")
    elif code in store.supervisors():
        store.set_supervisor(code, "")
        flash(f"Supervisor {code} quitado de la lista.", "ok")
    return redirect(url_for("personas"))


@app.route("/personas/estudiantes", methods=["POST"])
@editor
def personas_estudiantes():
    supervisor = request.form.get("supervisor", "").strip()
    if supervisor not in store.supervisors():
        flash("Elige primero el supervisor de estos estudiantes (y añádelo si no está).", "error")
        return redirect(url_for("personas"))
    lines = request.form.get("names", "").splitlines()
    added, errors = store.add_students(supervisor, lines)
    for error in errors:
        flash(error, "error")
    if errors:
        flash("No se añadió ninguno: corrige esas líneas y vuelve a enviarlas todas.", "error")
    elif added:
        codes = sorted(code for code, _ in added)
        codes = ", ".join(codes) if len(codes) <= 6 else f"{codes[0]} … {codes[-1]}"
        flash(f"{len(added)} estudiante(s) añadido(s) al supervisor {supervisor}: {codes}.", "ok")
    else:
        flash("No había ningún nombre: escribe uno por línea.", "error")
    return redirect(url_for("personas", supervisor=supervisor))


@app.route("/personas/estudiantes/<code>", methods=["POST"])
@editor
def personas_estudiante(code):
    if code not in store.students():
        abort(404)
    supervisor = request.form.get("supervisor", "").strip()
    if supervisor and supervisor not in store.supervisors():
        flash(f"El supervisor {supervisor} no está en la lista.", "error")
        return redirect(url_for("personas"))
    action = request.form.get("action")
    store.set_student(code, name=_clean_name(request.form.get("name")) or None, supervisor=supervisor or None,
                      retired=True if action == "retirar" else False if action == "reactivar" else None)
    flash(f"Estudiante {code} {'retirado' if action == 'retirar' else 'actualizado'}.", "ok")
    return redirect(url_for("personas", supervisor=request.form.get("back", "")))


@app.route("/personas/lista")
@signed_in
def personas_lista():
    """La lista para imprimir: lo impreso y lo del panel no pueden diferir."""
    supervisors, students = store.supervisors(), store.students()
    chosen = request.args.get("supervisor", "")
    groups = {}
    for code, student in students.items():
        if student["retired"] or (chosen and student["supervisor"] != chosen):
            continue
        groups.setdefault(student["supervisor"], []).append((code, student["name"]))
    return render_template("personas_lista.html", groups=dict(sorted(groups.items())), supervisors=supervisors)


@app.route("/personas/estudiantes.csv")
@signed_in
def personas_csv():
    supervisors = store.supervisors()
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["codigo", "nombre", "supervisor", "supervisorNombre", "retirado"])
    for code, student in store.students().items():
        writer.writerow([code, student["name"], student["supervisor"], supervisors.get(student["supervisor"], ""),
                         1 if student["retired"] else 0])
    # Con BOM: Excel lo abre en UTF-8 con las tildes bien. Ojo: al abrirlo, Excel quita el 0 de 0701
    return Response("﻿" + out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=codea2_estudiantes.csv"})


@app.route("/archivos")
@viewer
def archivos():
    files = sorted(store.files(), key=lambda f: f.mtime, reverse=True)
    return render_template("archivos.html", files=files, total_size=sum(f.size for f in files))


@app.route("/archivos/subir", methods=["POST"])
@editor
def archivos_subir():
    saved = 0
    for file in request.files.getlist("files"):
        if not file.filename:
            continue
        saved_as, error = _save(file)
        if error:
            flash(f"{file.filename}: solo se aceptan archivos .json o .csv.", "error")
        else:
            saved += 1
            if saved_as != secure_filename(file.filename):
                flash(f"{file.filename} se guardó como {saved_as}: ya había otra sesión con ese nombre.", "info")
    if saved:
        flash(f"{saved} archivo(s) guardado(s).", "ok")
    return redirect(url_for("archivos"))


@app.route("/archivos/<name>")
@viewer
def archivo(name):
    if name not in {f.name for f in store.files()}:
        abort(404)
    return send_from_directory(store.directory, name, as_attachment=True, max_age=0)


# ── Descargas ─────────────────────────────────────────────────────────────────

def _export_tables():
    filters = Filters.from_args(request.args)
    return tables.build_tables(filters.apply(dataset.runs()))


def _download(body, mimetype, filename):
    stamp = datetime.now(ZONE).strftime("%Y%m%d")
    name, ext = os.path.splitext(filename)
    return Response(body, mimetype=mimetype, headers={
        "Content-Disposition": f'attachment; filename="{name}_{stamp}{ext}"'})


_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@app.route("/exportar/<name>.<fmt>")
@viewer
def exportar(name, fmt):
    table = next((t for t in _export_tables() if t.name == name), None)
    if table is None:
        abort(404, description="No existe esa tabla.")
    if fmt == "csv":
        return _download(exports.to_csv(table), "text/csv", f"codea2_{name}.csv")
    if fmt == "json":
        return _download(exports.to_json(table), "application/json", f"codea2_{name}.json")
    if fmt == "xlsx":
        return _download(exports.to_xlsx([table]), _XLSX, f"codea2_{name}.xlsx")
    abort(404, description="Formatos disponibles: csv, json y xlsx.")


@app.route("/exportar/todo.xlsx")
@viewer
def exportar_libro():
    return _download(exports.to_xlsx(_export_tables()), _XLSX, "codea2_datos.xlsx")


@app.route("/exportar/todo-csv.zip")
@viewer
def exportar_csv():
    return _download(exports.csv_zip(_export_tables()), "application/zip", "codea2_csv.zip")


@app.route("/exportar/originales.zip")
@viewer
def exportar_originales():
    return _download(exports.originals_zip(store), "application/zip", "codea2_json_originales.zip")


# ── Plantillas ────────────────────────────────────────────────────────────────

def _local(moment):
    if isinstance(moment, (int, float)):
        return datetime.fromtimestamp(moment, ZONE)
    return moment.astimezone(ZONE) if moment.tzinfo else moment


@app.template_filter("clock")
def fmt_clock(seconds):
    """Segundos como m:ss, o h:mm:ss si pasa de la hora."""
    if seconds is None:
        return "—"
    minutes, rest = divmod(int(round(seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{rest:02d}" if hours else f"{minutes}:{rest:02d}"


@app.template_filter("num")
def fmt_num(value, decimals=1):
    """Número con coma decimal."""
    if value is None:
        return "—"
    return f"{value:,.{decimals}f}".replace(",", "\u202f").replace(".", ",")


@app.template_filter("secs")
def fmt_secs(value):
    return "—" if value is None else f"{fmt_num(value)}\u00a0s"


@app.template_filter("pct")
def fmt_pct(ratio):
    return "—" if ratio is None else f"{ratio * 100:.0f}\u00a0%"


@app.template_filter("css")
def fmt_css(ratio):
    """Fracción 0–1 como porcentaje para una propiedad CSS."""
    return f"{max(ratio or 0, 0) * 100:.3f}%"


@app.template_filter("dt")
def fmt_dt(moment, pattern="%d/%m/%Y %H:%M"):
    """Fecha y hora en la zona local."""
    return "—" if moment is None else _local(moment).strftime(pattern)


@app.template_filter("day")
def fmt_day(day, pattern="%d/%m/%Y"):
    return "—" if day is None else day.strftime(pattern)


@app.template_filter("size")
def fmt_size(size):
    return f"{fmt_num(size / 1024)}\u00a0kB" if size >= 1024 else f"{size}\u00a0B"


def _asset_version():
    """Cambia con cada despliegue: el navegador y Cloudflare no sirven un CSS viejo tras un git pull."""
    digest = hashlib.sha256()
    folder = app.static_folder
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name), "rb") as handle:
            digest.update(handle.read())
    return digest.hexdigest()[:10]


ASSET_VERSION = _asset_version()


@app.context_processor
def _template_globals():
    return {
        "csrf_token": _csrf_token,
        "asset": lambda name: url_for("static", filename=name, v=ASSET_VERSION),
        "can_edit": bool(session.get("auth")),
        "is_public": DASHBOARD_PUBLIC,
        "SCENARIOS": SCENARIOS,
        "DIFFICULTIES": DIFFICULTIES,
        "COUNTER_LABELS": tables.COUNTER_LABELS,
        "COUNTER_DOCS": tables.COUNTER_DOCS,
        "DEFINITIONS": metrics.DEFINITIONS,
        "metric_cards": metrics.cards,
        "FAIL_REASONS": metrics.FAIL_REASONS,
        "PILLARS": metrics.PILLARS,
        "session_lines": metrics.session_lines,
        "metric_cell": metrics.cell,
        "zone_name": getattr(ZONE, "key", None) or str(ZONE),
        # El recorte viaja en la URL: las páginas sin recorte propio lo conservan en los enlaces
        "filters": Filters.from_args(request.args),
    }


@app.errorhandler(404)
@app.errorhandler(400)
@app.errorhandler(413)
def _error_page(error):
    if "text/html" not in request.headers.get("Accept", ""):
        return {"error": error.description}, error.code
    return render_template("error.html", error=error), error.code


@app.after_request
def _finish(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("X-Robots-Tag", "noindex, nofollow")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    if request.endpoint == "static":
        return response
    response.headers.setdefault("Cache-Control", "no-store")
    # El healthcheck del contenedor llama cada pocos segundos: no se registra
    if not (request.path == "/health" and request.remote_addr in ("127.0.0.1", "::1")):
        log.info("%s %s %s %s", request.remote_addr, request.method, request.path, response.status_code)
    return response


@app.route("/robots.txt")
def robots():
    return Response("User-agent: *\nDisallow: /\n", mimetype="text/plain")


if __name__ == '__main__':
    port = int(os.environ.get("PORT", "8080"))
    try:
        from waitress import serve
    except ImportError:
        app.run(host='0.0.0.0', port=port)
    else:
        log.info("CODEA 2 escuchando en el puerto %s · subidas en %s", port, UPLOAD_DIR)
        # Un proxy delante (el túnel de Cloudflare, Caddy) llega por HTTP y dice en cabeceras quién
        # pidió qué y si fue por HTTPS. Expuesto sin proxy, esas cabeceras las inventa el cliente
        # (y con ellas se saltaría el bloqueo de contraseñas): TRUSTED_PROXY=no las ignora.
        trusted = os.environ.get("TRUSTED_PROXY", "*").strip()
        if trusted.lower() in ("", "0", "no", "ninguno"):
            serve(app, host='0.0.0.0', port=port, threads=8)
        else:
            serve(app, host='0.0.0.0', port=port, threads=8, trusted_proxy=trusted,
                  trusted_proxy_headers="x-forwarded-for x-forwarded-proto x-forwarded-host")
