"""Pruebas del servidor. Desde json-uploader/:  python -m unittest discover tests"""

import base64
import csv
import io
import json
import logging
import os
import re
import shutil
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from openpyxl import load_workbook

# server.py lee su configuración del entorno al importarse
UPLOADS = tempfile.mkdtemp(prefix="codea2-pruebas-")
os.environ.update(UPLOAD_DIR=UPLOADS, UPLOAD_API_KEY="clave-visor", DASHBOARD_PASSWORD="clave-panel",
                  DASHBOARD_PUBLIC="")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server  # noqa: E402
from codea2 import model  # noqa: E402

logging.disable(logging.CRITICAL)

# Sesiones con el formato anterior al 06/10/2026: uploads/ sigue lleno de ellas
SAMPLES = Path(__file__).resolve().parent / "fixtures"
CURRENT = Path(__file__).resolve().parents[2] / "JSON Samples"
# Los siete registros con que se escribió el documento de métricas del 19/10/2026
DOCUMENT = Path(__file__).resolve().parents[2] / "uploads"
DOCUMENT_FILES = {"0000_3.json", "0000_4.json", "0101_5.json", "0102_6.json", "0103_4.json", "0105_5.json", "1101_6.json"}
VISOR = {"X-API-Key": "clave-visor"}
BROWSER = {"Accept": "text/html"}


def sample(name):
    return (SAMPLES / name).read_bytes()


def other_start(content):
    """La misma sesión, como si la hubiera jugado otro visor a otra hora."""
    data = json.loads(content)
    data["startedUtc"] = "2026-10-01T10:00:00.0000000Z"
    return json.dumps(data).encode()


class ServerCase(unittest.TestCase):
    def setUp(self):
        for entry in os.scandir(UPLOADS):
            shutil.rmtree(entry.path) if entry.is_dir() else os.remove(entry.path)
        server._FAILED_LOGINS.clear()
        # Las pruebas del formato anterior lo analizan; por defecto queda fuera
        model.INCLUDE_LEGACY = True
        self.client = server.app.test_client()

    def put(self, name, content):
        Path(UPLOADS, name).write_bytes(content)

    def upload(self, name, content, headers=VISOR):
        return self.client.post("/upload", headers=headers, data={"file": (io.BytesIO(content), name)})

    def login(self):
        return self.client.post("/login", data={"password": "clave-panel"})

    def status(self, path):
        with self.client.get(path, headers=BROWSER) as response:
            return response.status_code

    def csrf(self):
        page = self.client.get("/sesiones", headers=BROWSER).get_data(as_text=True)
        return re.search(r'name="csrf" value="([^"]+)"', page).group(1)

    def rows(self, table, query=""):
        body = self.client.get(f"/exportar/{table}.csv{query}").get_data(as_text=True)
        return list(csv.DictReader(io.StringIO(body.lstrip("\ufeff"))))


class UploadTest(ServerCase):
    """El contrato con el visor: no puede cambiar sin recompilar el APK."""

    def test_needs_the_api_key(self):
        self.assertEqual(self.upload("0101_5.json", sample("0101_1.json"), headers={}).status_code, 401)
        self.assertEqual(self.upload("0101_5.json", sample("0101_1.json"), {"X-API-Key": "otra"}).status_code, 401)
        self.assertEqual(os.listdir(UPLOADS), [])

    def test_saves_with_the_name_the_headset_sends(self):
        response = self.upload("0101_5.json", sample("0101_1.json"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok", "saved_as": "0101_5.json"})
        self.assertEqual(Path(UPLOADS, "0101_5.json").read_bytes(), sample("0101_1.json"))

    def test_rejects_other_files(self):
        response = self.upload("notas.txt", b"hola")
        self.assertEqual((response.status_code, response.get_json()), (400, {"error": "must be .json or .csv"}))
        response = self.client.post("/upload", headers=VISOR, data={"otro": "1"})
        self.assertEqual((response.status_code, response.get_json()), (400, {"error": "no file field"}))

    def test_name_cannot_leave_the_folder_or_touch_panel_files(self):
        self.assertEqual(self.upload("../../fuera.json", sample("0101_1.json")).get_json()["saved_as"], "fuera.json")
        self.assertEqual(self.upload(".codea2-panel.json", b"{}").get_json()["saved_as"], "codea2-panel.json")
        self.assertEqual(sorted(os.listdir(UPLOADS)), ["codea2-panel.json", "fuera.json"])

    def test_another_session_with_the_same_name_is_kept_apart(self):
        # Dos visores con el mismo PIN y el mismo contador de sesión mandan el mismo nombre
        first, second = sample("0101_1.json"), other_start(sample("0101_1.json"))
        self.upload("0101_5.json", first)
        self.assertEqual(self.upload("0101_5.json", second).get_json()["saved_as"], "0101_5-2.json")
        self.assertEqual(self.upload("0101_5.json", second).get_json()["saved_as"], "0101_5-2.json")
        self.assertEqual(Path(UPLOADS, "0101_5.json").read_bytes(), first)
        self.assertEqual(sorted(os.listdir(UPLOADS)), ["0101_5-2.json", "0101_5.json"])

    def test_reupload_of_the_same_session_keeps_the_previous_version(self):
        first = sample("0101_1.json")
        later = first.replace(b'"blocksGrabbed": 9', b'"blocksGrabbed": 12')
        self.upload("0101_5.json", first)
        self.upload("0101_5.json", first)
        self.assertFalse(Path(UPLOADS, ".versiones").exists())

        self.assertEqual(self.upload("0101_5.json", later).get_json()["saved_as"], "0101_5.json")
        self.assertEqual(Path(UPLOADS, "0101_5.json").read_bytes(), later)
        versions = list(Path(UPLOADS, ".versiones").iterdir())
        self.assertEqual([v.read_bytes() for v in versions], [first])

    def test_health(self):
        response = self.client.get("/health")
        self.assertEqual((response.status_code, response.get_json()), (200, {"status": "alive"}))


class ReadingTest(ServerCase):
    def test_truncated_json_is_recovered_and_flagged(self):
        self.put("prueba_real.json", sample("prueba_real.json"))
        [run] = server.dataset.runs()
        self.assertEqual(run.file.status, "repaired")
        self.assertEqual((run.pin, run.scenarios_completed), ("0103", 4))
        self.assertIn("json_cortado", [issue.code for issue in run.issues])

    def test_file_with_bom_is_read(self):
        self.put("0101_5.json", b"\xef\xbb\xbf" + sample("0101_1.json"))
        [run] = server.dataset.runs()
        self.assertEqual((run.file.status, run.pin, run.issues), ("ok", "0101", ()))

    def test_unreadable_files_are_listed_but_do_not_count(self):
        self.put("0101_5.json", sample("0101_1.json"))
        self.put("roto.json", b"esto no es json")
        self.put("vacio.json", b"")
        self.put("otra_cosa.json", b'{"hola": 1}')
        self.put("viejo.csv", b"a,b\n1,2\n")
        self.assertEqual([r.id for r in server.dataset.runs()], ["0101_5"])
        status = {f.name: f.status for f in server.store.files()}
        self.assertEqual(status, {"0101_5.json": "ok", "roto.json": "invalid", "vacio.json": "invalid",
                                  "otra_cosa.json": "not_run", "viejo.csv": "other"})
        self.login()
        for path in ("/?dif=1", "/sesiones", "/datos", "/archivos"):
            self.assertEqual(self.status(path), 200, path)

    def test_session_with_missing_pieces_still_renders(self):
        data = json.loads(sample("0101_1.json"))
        del data["escenario3"]
        data["escenario2"].update(completed=False, endedUtc="")
        data["escenario1"]["attempts"][0]["sequence"] = None
        data["endedUtc"] = ""
        self.put("0101_5.json", json.dumps(data).encode())
        self.login()
        for path in ("/?dif=1", "/sesiones", "/sesiones/0101_5", "/datos", "/exportar/todo.xlsx"):
            self.assertEqual(self.status(path), 200, path)
        codes = {issue.code for issue in server.dataset.get("0101_5").issues}
        self.assertTrue({"sin_cierre", "sin_registro", "sin_completar"} <= codes, codes)

    def test_flags_what_does_not_add_up(self):
        # Las dos muestras traen sessionId 5 y 6, pero se llaman _1 y _2
        self.put("0101_1.json", sample("0101_1.json"))
        self.put("copia.json", sample("0101_1.json"))
        codes = {run.id: {issue.code for issue in run.issues} for run in server.dataset.runs()}
        self.assertEqual(codes, {"0101_1": {"nombre_distinto", "duplicada"},
                                 "copia": {"nombre_distinto", "duplicada"}})


class PanelTest(ServerCase):
    def setUp(self):
        super().setUp()
        self.put("0101_5.json", sample("0101_1.json"))
        self.put("0102_6.json", sample("0102_2.json"))

    def test_pages_ask_for_the_password(self):
        response = self.client.get("/sesiones?dif=1", headers=BROWSER)
        self.assertEqual((response.status_code, response.headers["Location"]), (302, "/login?next=/sesiones?dif%3D1"))
        self.assertEqual(self.client.get("/exportar/sesiones.csv").status_code, 401)

    def test_scripts_download_with_basic_auth(self):
        def basic(password):
            return {"Authorization": "Basic " + base64.b64encode(f"codea:{password}".encode()).decode()}

        self.assertEqual(self.client.get("/exportar/sesiones.csv", headers=basic("clave-panel")).status_code, 200)
        # La clave del visor va dentro del APK: sube, pero no lee
        self.assertEqual(self.client.get("/exportar/sesiones.csv", headers=basic("clave-visor")).status_code, 401)

    def test_login(self):
        self.assertEqual(self.client.post("/login", data={"password": "mala"}).status_code, 401)
        self.assertEqual(self.client.get("/", headers=BROWSER).status_code, 302)
        response = self.client.post("/login", data={"password": "clave-panel", "next": "/datos"})
        self.assertEqual((response.status_code, response.headers["Location"]), (302, "/datos"))
        self.assertEqual(self.client.get("/sesiones", headers=BROWSER).status_code, 200)

    def test_login_never_redirects_to_another_site(self):
        for target in ("https://malo.example/", "//malo.example/", "javascript:alert(1)"):
            response = self.client.post("/login", data={"password": "clave-panel", "next": target})
            self.assertEqual(response.headers["Location"], "/", target)
            self.client.post("/logout")

    def test_too_many_wrong_passwords_lock_the_login(self):
        for _ in range(server._MAX_FAILURES):
            self.client.post("/login", data={"password": "mala"})
        self.assertEqual(self.login().status_code, 401)

    def test_every_page_and_download_works(self):
        self.login()
        pages = ["/?dif=1", "/sesiones", "/sesiones/0101_5", "/datos", "/archivos", "/archivos/0101_5.json",
                 "/exportar/todo.xlsx", "/exportar/todo-csv.zip", "/exportar/originales.zip",
                 "/?dif=1&desde=2026-09-30&hasta=2026-09-30&pin=01*"]
        pages += [f"/exportar/{t.name}.{fmt}" for t in server.tables.build_tables([]) for fmt in ("csv", "json", "xlsx")]
        for path in pages:
            self.assertEqual(self.status(path), 200, path)
        for path in ("/sesiones/no_existe", "/exportar/no_existe.csv", "/exportar/sesiones.pdf",
                     "/archivos/.codea2-panel.json", "/exploracion", "/escenarios"):
            self.assertEqual(self.status(path), 404, path)

    def test_excluded_session_leaves_the_analysis(self):
        self.login()
        token = self.csrf()
        response = self.client.post("/sesiones/0102_6/estado", data={"csrf": token, "excluded": "1", "note": "prueba interna"})
        self.assertEqual(response.status_code, 302)

        self.assertEqual([r["file"] for r in self.rows("sesiones")], ["0101_5.json"])
        self.assertEqual({r["file"] for r in self.rows("analisis")}, {"0101_5.json"})
        with_excluded = {r["file"]: (r["excluded"], r["note"]) for r in self.rows("sesiones", "?excluidas=1")}
        self.assertEqual(with_excluded, {"0101_5.json": ("0", ""), "0102_6.json": ("1", "prueba interna")})

        # El comentario sigue ahí al volver a incluirla
        self.client.post("/sesiones/0102_6/estado", data={"csrf": token, "excluded": "0"})
        self.assertEqual([(r["excluded"], r["note"]) for r in self.rows("sesiones")], [("0", ""), ("0", "prueba interna")])

    def test_note(self):
        self.login()
        token = self.csrf()
        self.client.post("/sesiones/0101_5/estado", data={"csrf": token, "note": "  se quitó el visor  "})
        self.assertEqual(server.dataset.get("0101_5").note, "se quitó el visor")
        # Tocar la exclusión no borra el comentario; vaciarlo, sí
        self.client.post("/sesiones/0101_5/estado", data={"csrf": token, "excluded": "0"})
        self.assertEqual(server.dataset.get("0101_5").note, "se quitó el visor")
        self.client.post("/sesiones/0101_5/estado", data={"csrf": token, "note": ""})
        self.assertEqual(server.dataset.get("0101_5").note, "")
        self.assertNotIn("grade", self.rows("sesiones")[0])

    def test_changes_need_the_form_token(self):
        self.login()
        self.assertEqual(self.client.post("/sesiones/0102_6/estado", data={"excluded": "1"}).status_code, 400)
        self.assertEqual(self.client.post("/archivos/subir", data={}).status_code, 400)
        self.assertEqual(len(self.rows("sesiones")), 2)

    def test_manual_upload_from_the_panel(self):
        self.login()
        response = self.client.post("/archivos/subir", data={
            "csrf": self.csrf(), "files": [(io.BytesIO(sample("prueba_real.json")), "0103_4.json"),
                                           (io.BytesIO(b"x"), "foto.png")]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(sorted(os.listdir(UPLOADS)), ["0101_5.json", "0102_6.json", "0103_4.json"])


class TablesTest(ServerCase):
    def setUp(self):
        super().setUp()
        self.put("0101_5.json", sample("0101_1.json"))
        self.put("0102_6.json", sample("0102_2.json"))
        self.login()

    def test_sessions_table(self):
        first, second = self.rows("sesiones")
        self.assertEqual((first["file"], first["pin"], first["sessionId"], first["difficulty"]), ("0101_5.json", "0101", "5", "1"))
        self.assertEqual((first["startedLocal"], first["date"]), ("2026-09-30 10:15:47", "2026-09-30"))
        self.assertEqual((first["participant"], first["scenariosCompleted"], first["note"]), ("0101", "4", ""))

    def test_one_row_per_session_and_scenario_and_per_event(self):
        self.assertEqual(len(self.rows("analisis")), 8)
        events = self.rows("eventos")
        # 6 ejecuciones, 10 selecciones (2 deselecciones, que no cuentan) y 15 colocaciones
        self.assertEqual(len(events), 31)
        self.assertEqual(sum(r["counted"] == "1" for r in events), 29)
        attempt = [r for r in events if r["scenario"] == "3"][0]
        self.assertEqual((attempt["sequence"], attempt["repetitions"], attempt["itemType"], attempt["result"]),
                         ("Recoger > Girar al destino > Soltar > Volver", "7", "Caja", "0"))
        # Lo que no aplica queda vacío, no a cero
        self.assertEqual([r for r in events if r["scenario"] == "1"][0]["repetitions"], "")
        units = {(r["file"], r["scenario"], r["unit"]): r for r in self.rows("unidades")}
        cooling = units[("0101_5.json", "2", "enfriamiento")]
        self.assertEqual((cooling["N"], cooling["F"], cooling["firstCorrect"]), ("3", "2", "0"))

    def test_summary_table(self):
        rows = {(r["scenario"], r["state"], r["indicator"]): r for r in self.rows("resumen")}
        pg = rows[("1", "todos", "Finalización (PG)")]
        self.assertEqual((pg["value"], pg["numerator"], pg["denominator"]), ("100", "2", "2"))
        # 3 de 5 y 3 de 3 selecciones correctas: promedio de 60 y 100, global 6 de 8
        pa = rows[("2", "completos", "E2B · global ΣA/ΣN")]
        self.assertEqual((pa["value"], pa["numerator"], pa["denominator"]), ("75", "6", "8"))
        self.assertEqual(rows[("2", "completos", "E2B · promedio de los individuales")]["value"], "80")
        self.assertEqual(rows[("3", "completos", "K · mediana")]["value"], "2")
        self.assertEqual({r["appVersion"] for r in self.rows("resumen")}, {""})

    def test_filters_scope_the_downloads(self):
        self.assertEqual(len(self.rows("sesiones", "?dif=2")), 0)
        self.assertEqual([r["pin"] for r in self.rows("sesiones", "?pin=0102")], ["0102"])
        self.assertEqual([r["pin"] for r in self.rows("sesiones", "?pin=01*+-0102")], ["0101"])
        self.assertEqual(len(self.rows("sesiones", "?desde=2026-09-30&hasta=2026-09-30")), 2)
        self.assertEqual(len(self.rows("sesiones", "?desde=2026-10-01")), 0)

    def test_workbook_keeps_types(self):
        book = load_workbook(io.BytesIO(self.client.get("/exportar/todo.xlsx").data))
        self.assertEqual(book.sheetnames, ["analisis", "pilares", "resumen", "sesiones", "eventos", "unidades",
                                           "avisos",
                                           "diccionario"])
        sheet = book["analisis"]
        row = dict(zip([c.value for c in sheet[1]], sheet[2]))
        self.assertEqual((row["pin"].value, row["pin"].data_type), ("0101", "s"))
        self.assertEqual((row["sessionId"].value, row["seconds"].value), (5, 32.946))
        sheet = book["sesiones"]
        row = dict(zip([c.value for c in sheet[1]], sheet[2]))
        self.assertEqual(row["startedLocal"].value.isoformat(), "2026-09-30T10:15:47")

    def test_text_from_the_json_cannot_become_html_or_formulas(self):
        data = json.loads(sample("0101_1.json"))
        data["pin"] = "<b>pin</b>"
        data["escenario2"]["selections"][0]["option"] = '=HYPERLINK("http://malo")'
        data["escenario2"]["selections"][1]["option"] = "<script>alert(1)</script>"
        self.put("hostil.json", json.dumps(data).encode())

        for path in ("/?dif=1", "/sesiones", "/sesiones/hostil", "/datos"):
            page = self.client.get(path, headers=BROWSER).get_data(as_text=True)
            self.assertNotIn("<script>alert", page, path)
            self.assertNotIn("<b>pin</b>", page, path)
        self.assertIn("'=HYPERLINK(\"http://malo\")", [r["option"] for r in self.rows("eventos")])
        book = load_workbook(io.BytesIO(self.client.get("/exportar/eventos.xlsx").data))
        formulas = [c for row in book["eventos"].iter_rows() for c in row if c.data_type == "f"]
        self.assertEqual(formulas, [])

    def test_zips(self):
        tables = zipfile.ZipFile(io.BytesIO(self.client.get("/exportar/todo-csv.zip").data))
        self.assertIn("codea2_analisis.csv", tables.namelist())
        originals = zipfile.ZipFile(io.BytesIO(self.client.get("/exportar/originales.zip").data))
        self.assertEqual(sorted(originals.namelist()), ["0101_5.json", "0102_6.json"])
        self.assertEqual(originals.read("0101_5.json"), sample("0101_1.json"))


class CurrentFormatTest(ServerCase):
    """El formato del 06/10/2026 (anterior al 1): visor en la raíz, banderas booleanas.

    Sin formatVersion no entra en el análisis por defecto; aquí se analiza para probar su lectura.
    """

    def setUp(self):
        super().setUp()
        for name in ("0101_5_00000.json", "0102_6_00000.json"):
            self.put(name, (CURRENT / name).read_bytes())
        self.login()

    def test_sessions_are_read_without_warnings(self):
        runs = server.dataset.runs()
        self.assertEqual([(r.pin, r.device_id, r.session_id, r.scenarios_completed) for r in runs],
                         [("0101", "00000", 5, 4), ("0102", "00000", 6, 4)])
        self.assertEqual([r.issues for r in runs], [(), ()])

    def test_tables(self):
        first = self.rows("sesiones")[0]
        self.assertEqual((first["file"], first["deviceId"], first["totalSeconds"]), ("0101_5_00000.json", "00000", "300.588"))
        rows = {(r["file"], r["scenario"]): r for r in self.rows("analisis")}
        e1, e2 = rows[("0101_5_00000.json", "1")], rows[("0101_5_00000.json", "2")]
        # El comando inválido del escenario 1 llega como errorInvalidUse; lo que no viene queda vacío
        self.assertEqual((e1["errorInvalidUse"], e1["errorIncompleteSequence"], e1["errorCollisionBot"]), ("0", "", "0"))
        # wrongSelections ya no viene: F se cuenta de la lista y no hay contraste posible
        self.assertEqual((e2["E2B_F"], e2["wrongSelections"], e2["controlMatches"]), ("2", "", ""))
        selection = [r for r in self.rows("eventos") if r["scenario"] == "2"][0]
        self.assertEqual((selection["selected"], selection["result"], selection["durationSeconds"]), ("1", "0", "33.848"))

    def test_pages_render(self):
        for path in ("/?dif=1", "/sesiones", "/sesiones/0101_5_00000", "/datos", "/exportar/todo.xlsx"):
            self.assertEqual(self.status(path), 200, path)

    def test_only_format_1_enters_the_analysis_by_default(self):
        model.INCLUDE_LEGACY = False
        self.put("0101_7_F1F1F.json", sample("0101_7_F1F1F.json"))
        # Las anteriores al formato 1 se guardan y se ven, pero no entran en el análisis
        self.assertEqual([r["file"] for r in self.rows("sesiones")], ["0101_7_F1F1F.json"])
        self.assertEqual(len(self.rows("sesiones", "?excluidas=1")), 3)
        self.assertEqual(self.status("/sesiones/0101_5_00000"), 200)
        page = self.client.get("/?dif=1", headers=BROWSER).get_data(as_text=True)
        self.assertIn("2 sesiones anteriores al formato 1 no entran", page)

    def test_name_must_carry_the_device(self):
        self.put("0101_5.json", (CURRENT / "0101_5_00000.json").read_bytes())
        codes = {issue.code for issue in server.dataset.get("0101_5").issues}
        self.assertEqual(codes, {"nombre_distinto", "duplicada"})



class DocumentExamplesTest(ServerCase):
    """Los siete registros del documento del 19/10/2026 (formato anterior al 1), con las reglas del 01/12/2026."""

    def setUp(self):
        super().setUp()
        for path in DOCUMENT.glob("*.json"):
            if path.name in DOCUMENT_FILES:
                self.put(path.name, path.read_bytes())
        self.login()

    def analysis(self, query=""):
        return {(r["file"], r["scenario"]): r for r in self.rows("analisis", query)}

    def test_mc1_and_mc2(self):
        e2 = self.analysis()[("0101_5.json", "2")]
        self.assertEqual((e2["G"], e2["state"], e2["seconds"], e2["minutes"]), ("1", "completo", "63.045", "1.051"))

    def test_e1(self):
        e1 = self.analysis()[("0105_5.json", "1")]
        # Cinco ejecuciones con éxito al final: 1 acierto y 4 fallos, 20 % y 80 %
        self.assertEqual((e1["N"], e1["K"], e1["E1B_A"], e1["E1B_F"], e1["E1B_pct"], e1["E1B_PF"]),
                         ("5", "5", "1", "4", "20", "80"))
        self.assertEqual((e1["failedAttempts"], e1["controlMatches"]), ("4", "1"))
        self.assertEqual((e1["errorCollisionBot"], e1["errorIncompleteSequence"], e1["errorInvalidCommand"]),
                         ("1", "0", "8"))

    def test_e2(self):
        e2 = self.analysis()[("0101_5.json", "2")]
        # 7 entradas, 2 deselecciones: 5 selecciones efectivas, 3 correctas (60 %) y 2 incorrectas (40 %)
        self.assertEqual((e2["Nsel"], e2["E2B_A"], e2["E2B_F"], e2["E2B_pct"], e2["E2B_PF"], e2["controlMatches"]),
                         ("5", "3", "2", "60", "40", "1"))
        self.assertEqual((e2["E2C_A1"], e2["E2C_M"], e2["E2C_pct"]), ("2", "3", "66.7"))
        # Sin modulesRequired, los tres módulos de siempre; sin Probar, E2D–E2F son NC
        self.assertEqual((e2["MC3_Mobs"], e2["MC3_Mreq"], e2["MC3_pct"]), ("3", "3", "100"))
        self.assertTrue(e2["E2D_status"].startswith("NC"))
        self.assertEqual(sum(1 for r in self.rows("eventos") if r["file"] == "0101_5.json" and r["scenario"] == "2"), 7)

    def test_e3(self):
        rows = self.analysis()
        e3 = rows[("0101_5.json", "3")]
        self.assertEqual((e3["N"], e3["K"], e3["unsolved"], e3["C"], e3["pairsEvaluable"], e3["pairsExcluded"]),
                         ("2", "2", "1", "1", "1", "0"))
        # Dificultad básica: la parte viene prefijada. Sin itemsRequired, E3D es NC
        self.assertTrue(e3["Q_status"].startswith("NA"))
        self.assertTrue(e3["E3D_status"].startswith("NC"))
        zero = rows[("0000_3.json", "3")]
        self.assertEqual((zero["C"], zero["pairsEvaluable"], zero["pairsExcluded"]), ("", "0", "2"))
        self.assertTrue(zero["C_status"].startswith("NC"))

    def test_e4(self):
        e4 = self.analysis()[("0101_5.json", "4")]
        self.assertEqual((e4["N"], e4["chipsGrabbed"], e4["E4B_F"], e4["E4B_PF"], e4["wrongPlacements"]),
                         ("7", "17", "3", "42.9", "3"))
        self.assertEqual((e4["E4C_A1"], e4["E4C_M"], e4["E4C_pct"]), ("2", "4", "50"))
        # Sin socketsRequired no se estima la cobertura con otras sesiones
        self.assertTrue(e4["MC3_status"].startswith("NC"))

    def test_counters_agree(self):
        rows = self.rows("analisis")
        self.assertEqual({(r["scenario"], r["controlMatches"]) for r in rows}, {("1", "1"), ("2", "1"), ("3", ""), ("4", "1")})
        self.assertNotIn("contador", {i.code for r in server.dataset.runs() for i in r.issues})

    def test_time_flags_are_context(self):
        codes = {(r.id, i.scenario, i.code) for r in server.dataset.runs() for i in r.issues}
        self.assertTrue({("0102_6", 3, "evento_antes"), ("0000_3", 4, "evento_antes"), ("0102_6", 3, "duracion_mayor"),
                         ("0103_4", 2, "pausa")} <= codes)
        rows = self.analysis()
        # MC2 es totalSeconds tal cual: los avisos lo acompañan, no lo quitan
        e3 = rows[("0102_6.json", "3")]
        self.assertEqual(e3["seconds"], "29.611")
        self.assertIn("un evento dura más que el escenario", e3["timeFlags"])
        self.assertEqual(rows[("0103_4.json", "2")]["seconds"], "116.645")

    def test_group_summary(self):
        rows = {(r["scenario"], r["state"], r["indicator"]): r for r in self.rows("resumen")}
        self.assertEqual(rows[("1", "todos", "Finalización (PG)")]["value"], "100")
        # K de E1: 1, 1, 1, 1, 2, 5, 2
        self.assertEqual((rows[("1", "completos", "K · mediana")]["value"], rows[("1", "completos", "K · máximo")]["value"]),
                         ("1", "5"))
        ipa1 = rows[("1", "completos", "IPA1 (PA) · promedio")]
        self.assertEqual(ipa1["sessions"], "7")

    def test_metrics_page(self):
        response = self.client.get("/", headers=BROWSER)
        self.assertEqual((response.status_code, response.headers["Location"]), (302, "/?dif=1"))
        page = self.client.get("/?dif=1", headers=BROWSER).get_data(as_text=True)
        for code in ("MC1", "MC2", "MC3", "E1A", "E1B", "E1C", "E2A", "E2B", "E2C", "E2D", "E2E", "E2F", "E3A", "E3B",
                     "E3C", "E3Q", "E3D", "E4A", "E4B", "E4C", "IPA1", "ITD2", "IPA3", "IC4"):
            self.assertIn(f">{code}<", page)
        for gone in (">E1J2<", ">E1J<", "provisional", "Ajuste de repeticiones"):
            self.assertNotIn(gone, page)
        self.assertEqual(self.status("/sesiones/0105_5"), 200)


class CurrentMetricsTest(ServerCase):
    """El formato del 06/10/2026 (anterior al 1) y lo que no se puede calcular."""

    def setUp(self):
        super().setUp()
        for name in ("0101_5_00000.json", "0102_6_00000.json"):
            self.put(name, (CURRENT / name).read_bytes())
        self.login()

    def analysis(self, query=""):
        return {(r["file"], r["scenario"]): r for r in self.rows("analisis", query)}

    def post_state(self, run_id, **fields):
        return self.client.post(f"/sesiones/{run_id}/estado", data={"csrf": self.csrf(), **fields})

    def current(self):
        return json.loads((CURRENT / "0101_5_00000.json").read_text(encoding="utf-8-sig"))

    def test_each_scenario(self):
        rows = self.analysis()
        e1, e2 = rows[("0101_5_00000.json", "1")], rows[("0101_5_00000.json", "2")]
        e3, e4 = rows[("0101_5_00000.json", "3")], rows[("0101_5_00000.json", "4")]
        self.assertEqual((e1["G"], e1["N"], e1["K"], e1["E1B_F"], e1["E1B_pct"], e1["seconds"]),
                         ("1", "1", "1", "0", "100", "32.946"))
        self.assertEqual((e2["Nsel"], e2["E2B_F"], e2["E2B_PF"], e2["E2C_A1"], e2["E2C_M"]), ("5", "2", "40", "2", "3"))
        self.assertEqual((e3["N"], e3["K"], e3["unsolved"], e3["C"]), ("2", "2", "1", "1"))
        self.assertEqual((e4["N"], e4["E4B_F"], e4["E4B_PF"], e4["E4C_A1"], e4["E4C_M"]), ("7", "3", "42.9", "2", "4"))

    def test_what_cannot_be_measured_stays_empty(self):
        data = self.current()
        data["endedUtc"] = ""
        data["escenario3"].update(completed=False, endedUtc="")
        data["escenario3"]["attempts"] = [dict(a, solved=False, itemType="") for a in data["escenario3"]["attempts"]]
        data["escenario4"] = {"started": False, "completed": False, "totalSeconds": 0.0, "startedUtc": "",
                              "endedUtc": "", "chipsGrabbed": 0, "placements": []}
        self.put("0109_9_00000.json", json.dumps(dict(data, pin="0109", sessionId=9)).encode())
        rows = self.analysis()
        e3, e4 = rows[("0109_9_00000.json", "3")], rows[("0109_9_00000.json", "4")]
        self.assertEqual((e3["G"], e3["G_status"], e3["state"], e3["K"], e3["K_status"]),
                         ("", "sin cierre confirmado", "parcial", "", "sin resolución"))
        self.assertEqual((e3["C"], e3["pairsEvaluable"], e3["pairsExcluded"]), ("", "0", "1"))
        self.assertNotEqual(e3["seconds"], "")
        self.assertEqual((e4["G"], e4["G_status"], e4["N"], e4["E4B_pct"]), ("", "no iniciado", "", ""))
        self.assertEqual(self.status("/?dif=1"), 200)

    def test_room_that_runs_out_of_time_is_a_final_result(self):
        data = self.current()
        data["escenario2"].update(completed=False, timedOut=True)
        data["endedUtc"] = ""
        self.put("0109_9_00000.json", json.dumps(dict(data, pin="0109", sessionId=9)).encode())
        row = self.analysis()[("0109_9_00000.json", "2")]
        self.assertEqual((row["G"], row["timedOut"], row["G_status"], row["state"]), ("0", "1", "", "parcial"))
        self.assertNotEqual(row["seconds"], "")
        self.assertNotIn("sin_completar", {i.code for i in server.dataset.get("0109_9_00000").issues})
        self.assertEqual(self.status("/sesiones/0109_9_00000"), 200)
        # Los parciales se resumen aparte
        rows = {(r["scenario"], r["state"], r["indicator"]) for r in self.rows("resumen")}
        self.assertIn(("2", "parciales", "E2B · promedio de los individuales"), rows)

    def test_events_are_counted_in_timestamp_order(self):
        # El JSON trae la colocación correcta antes, pero ocurrió después: el primer acierto es el de la hora
        data = self.current()
        placements = data["escenario4"]["placements"]
        first = next(i for i, p in enumerate(placements) if p["socket"] == placements[0]["socket"] and p["correct"])
        placements[0], placements[first] = placements[first], placements[0]
        self.put("0101_5_00000.json", json.dumps(data).encode())
        self.assertEqual(self.analysis()[("0101_5_00000.json", "4")]["E4C_A1"], "2")
        events = [r for r in self.rows("eventos") if r["scenario"] == "4"]
        self.assertEqual(events[0]["index"], str(first + 1))

    def test_time_flags_do_not_remove_the_time(self):
        data = self.current()
        data["escenario1"]["startedUtc"] = "2026-09-30T15:17:05.0000000Z"
        data["escenario1"]["totalSeconds"] = 2.118
        self.put("0109_9_00000.json", json.dumps(dict(data, pin="0109", sessionId=9)).encode())
        row = self.analysis()[("0109_9_00000.json", "1")]
        self.assertEqual(row["seconds"], "2.118")
        self.assertIn("un evento anterior al inicio del reto", row["timeFlags"])
        page = self.client.get("/sesiones/0109_9_00000", headers=BROWSER).get_data(as_text=True)
        self.assertIn("avisos: un evento anterior al inicio del reto", page)

    def test_a_pause_is_context(self):
        data = json.loads(sample("0004_3_615DD.json").decode("utf-8-sig"))
        data["escenario2"]["totalSeconds"] -= 30          # 30 s de pausa: el reloj va por delante
        data["escenario3"]["totalSeconds"] += 30          # el cronómetro por delante del reloj
        self.put("0004_3_615DD.json", json.dumps(data).encode())
        codes = {(i.scenario, i.code) for i in server.dataset.get("0004_3_615DD").issues}
        self.assertTrue({(2, "pausa"), (3, "tiempo_distinto")} <= codes, codes)
        rows = self.analysis("?dif=2")
        e2, e3 = rows[("0004_3_615DD.json", "2")], rows[("0004_3_615DD.json", "3")]
        self.assertEqual((e2["seconds"], e2["timeFlags"]), ("34.931", ""))
        self.assertIn("totalSeconds supera al reloj", e3["timeFlags"])

    def test_counter_that_disagrees_is_kept_and_flagged(self):
        # 1242: dos ejecuciones con solved = 0 y failedAttempts = 1. Se conservan los dos valores
        self.put("1242_19_615DD.json", sample("1242_19_615DD.json"))
        row = self.analysis()[("1242_19_615DD.json", "1")]
        self.assertEqual((row["E1B_F"], row["failedAttempts"], row["controlMatches"]), ("2", "1", "0"))
        self.assertIn((1, "contador"), {(i.scenario, i.code) for i in server.dataset.get("1242_19_615DD").issues})

    def roster(self, supervisor="01", name="Mateo", students="Ana Pérez"):
        token = self.csrf()
        self.client.post("/personas/supervisores", data={"csrf": token, "code": supervisor, "name": name})
        return self.client.post("/personas/estudiantes", data={"csrf": token, "supervisor": supervisor,
                                                               "names": students})

    def test_participant_and_supervisor_come_from_the_list(self):
        self.roster()                                         # Ana Pérez recibe el 0101, el PIN de la sesión
        self.post_state("0101_5_00000", note="tranquilo")
        row = self.rows("sesiones")[0]
        self.assertEqual((row["participant"], row["pinCorrected"], row["supervisor"], row["supervisorName"], row["note"]),
                         ("0101", "0", "01", "Mateo", "tranquilo"))
        e2 = self.analysis()[("0101_5_00000.json", "2")]
        self.assertEqual((e2["participant"], e2["supervisorName"], e2["note"]), ("0101", "Mateo", "tranquilo"))
        # El nombre del niño no sale en las descargas
        for table in ("sesiones", "analisis", "eventos"):
            self.assertNotIn("Ana Pérez", self.client.get(f"/exportar/{table}.csv").get_data(as_text=True))
        page = self.client.get("/sesiones/0101_5_00000", headers=BROWSER).get_data(as_text=True)
        self.assertIn('value="Ana Pérez" readonly', page)
        # Sin la sesión iniciada, el nombre no se enseña
        self.client.post("/logout")
        server.DASHBOARD_PUBLIC = True
        try:
            page = self.client.get("/sesiones/0101_5_00000", headers=BROWSER).get_data(as_text=True)
            self.assertNotIn("Ana Pérez", page)
        finally:
            server.DASHBOARD_PUBLIC = False

    def test_unlisted_pin_takes_the_supervisor_of_its_block(self):
        self.client.post("/personas/supervisores", data={"csrf": self.csrf(), "code": "01", "name": "Mateo"})
        run = server.dataset.get("0102_6_00000")
        self.assertEqual((run.person["listed"], run.person["supervisor"], run.person["supervisorName"]),
                         (False, "01", "Mateo"))
        page = self.client.get("/sesiones/0102_6_00000", headers=BROWSER).get_data(as_text=True)
        self.assertIn("Añadir el 0102 a la lista", page)

    def test_pin_correction(self):
        self.roster(students="0107 Ana Pérez")
        # El visor mandó 0101; el estudiante era el 0107
        self.assertIn("pin_desconocido", {i.code for i in server.dataset.get("0101_5_00000").issues})
        self.post_state("0101_5_00000", pinFix="0107")
        run = server.dataset.get("0101_5_00000")
        self.assertEqual((run.pin, run.person["participant"], run.person["participantName"]),
                         ("0101", "0107", "Ana Pérez"))
        self.assertNotIn("pin_desconocido", {i.code for i in run.issues})
        row = self.rows("sesiones")[0]
        self.assertEqual((row["pin"], row["participant"], row["pinCorrected"]), ("0101", "0107", "1"))
        # El filtro por PIN encuentra la sesión por los dos
        self.assertEqual(len(self.rows("sesiones", "?pin=0107")), 1)
        self.assertEqual(len(self.rows("sesiones", "?pin=0101")), 1)
        # Un PIN que no es de 4 cifras no se guarda; vacío vuelve al del visor
        self.post_state("0101_5_00000", pinFix="12")
        self.assertEqual(server.dataset.get("0101_5_00000").person["participant"], "0107")
        self.post_state("0101_5_00000", pinFix="")
        self.assertEqual(server.dataset.get("0101_5_00000").person["participant"], "0101")

    def test_people_lists(self):
        token = self.csrf()
        self.client.post("/personas/supervisores", data={"csrf": token, "code": "7", "name": "X"})
        self.assertEqual(server.store.supervisors(), {})        # el código son dos cifras
        # Sin supervisor en la lista no se dan de alta estudiantes
        self.client.post("/personas/estudiantes", data={"csrf": token, "supervisor": "07", "names": "Ana"})
        self.assertEqual(server.store.students(), {})
        self.client.post("/personas/supervisores", data={"csrf": token, "code": "07", "name": "Mateo"})
        self.client.post("/personas/supervisores", data={"csrf": token, "code": "07", "name": "Mateo R."})
        self.client.post("/personas/supervisores", data={"csrf": token, "code": "08", "name": "Lucía"})
        self.assertEqual(server.store.supervisors(), {"07": "Mateo R.", "08": "Lucía"})
        # Varios a la vez, uno por línea; las líneas vacías no cuentan; un código explícito se respeta
        self.client.post("/personas/estudiantes", data={"csrf": token, "supervisor": "07",
                                                        "names": "Ana Pérez\r\n\r\n  Luis   Torres \n0710 Eva Mora"})
        self.assertEqual({c: s["name"] for c, s in server.store.students().items()},
                         {"0701": "Ana Pérez", "0702": "Luis Torres", "0710": "Eva Mora"})
        # Los siguientes van detrás del más alto, sin rellenar huecos
        self.client.post("/personas/estudiantes", data={"csrf": token, "supervisor": "07", "names": "Sara"})
        self.assertIn("0711", server.store.students())
        # Si una línea falla no se añade ninguna
        self.client.post("/personas/estudiantes", data={"csrf": token, "supervisor": "07",
                                                        "names": "Pablo\n0701 Otra Persona"})
        self.assertEqual(len(server.store.students()), 4)
        # Un estudiante cambia de supervisor sin cambiar de código; retirado no sale en la lista impresa
        self.client.post("/personas/estudiantes/0702", data={"csrf": token, "name": "Luis Torres", "supervisor": "08"})
        self.client.post("/personas/estudiantes/0710", data={"csrf": token, "action": "retirar"})
        students = server.store.students()
        self.assertEqual((students["0702"]["supervisor"], students["0710"]["retired"]), ("08", True))
        printed = self.client.get("/personas/lista").get_data(as_text=True)
        self.assertIn("Luis Torres", printed)
        self.assertNotIn("Eva Mora", printed)
        self.assertIn("0702,Luis Torres,08,Lucía,0", self.client.get("/personas/estudiantes.csv").get_data(as_text=True))
        # Un supervisor con estudiantes no se puede quitar
        self.client.post("/personas/supervisores/08/quitar", data={"csrf": token})
        self.assertIn("08", server.store.supervisors())
        # Las listas conviven con el estado de las sesiones en el mismo archivo y una escritura no borra la otra
        self.post_state("0101_5_00000", note="ok")
        self.assertEqual(server.store.state()["0101_5_00000.json"]["note"], "ok")
        self.assertEqual(len(server.store.students()), 4)
        self.assertEqual(self.status("/personas"), 200)
        self.client.post("/logout", data={"csrf": token})
        self.assertNotEqual(self.client.get("/personas", headers=BROWSER).status_code, 200)

    def test_block_full(self):
        self.roster(students="0199 Último")
        self.roster(students="Uno más")
        # 0199 ya está: el bloque 01 no tiene más códigos libres por detrás
        self.assertEqual(sorted(server.store.students()), ["0199"])

    def test_names_follow_explicit_codes(self):
        # En la misma tanda, un nombre suelto va detrás del código escrito antes
        self.roster(students="0105 Ana Pérez\nLuis Torres")
        self.assertEqual({c: s["name"] for c, s in server.store.students().items()},
                         {"0105": "Ana Pérez", "0106": "Luis Torres"})

    def test_sessions_of_october_and_november(self):
        for name in ("0103_3_68793.json", "0601_1_7D44A.json", "0004_3_615DD.json", "1242_19_615DD.json"):
            self.put(name, sample(name))
        self.put("0007_42_3F9A1.json", (CURRENT / "0007_42_3F9A1.json").read_bytes())
        e1 = self.analysis("?dif=1")[("0103_3_68793.json", "1")]
        self.assertEqual((e1["G"], e1["timedOut"], e1["K"]), ("0", "1", ""))
        rows = self.analysis("?dif=2")
        e1, e3 = rows[("0007_42_3F9A1.json", "1")], rows[("0007_42_3F9A1.json", "3")]
        self.assertEqual((e1["N"], e1["K"], e1["E1B_F"], e1["E1B_PF"]), ("3", "3", "2", "66.7"))
        # Intermedia: E3Q es el solutionPercent de la primera ejecución
        self.assertEqual(e3["Q"], "100")
        self.assertIn(4, {i.scenario for i in server.dataset.get("0103_3_68793").issues if i.code == "duplicado_tecnico"})
        run = server.dataset.get("0601_1_7D44A")
        self.assertIn("visor_parado", {i.code for i in run.issues})
        self.assertAlmostEqual(run.seconds, 829.48, places=1)
        for path in ("/?dif=1", "/?dif=2", "/sesiones/0103_3_68793", "/sesiones/0007_42_3F9A1", "/sesiones"):
            self.assertEqual(self.status(path), 200, path)


class ReferenceTest(ServerCase):
    """La sesión real del visor del documento del 01/12/2026 (sección 9.1): formato 1, intermedia."""

    NAME = "0009_7_615DD.json"

    def setUp(self):
        super().setUp()
        model.INCLUDE_LEGACY = False
        self.put(self.NAME, (CURRENT / self.NAME).read_bytes())
        self.login()

    def analysis(self):
        return {r["scenario"]: r for r in self.rows("analisis")}

    def test_table_9_1(self):
        run = server.dataset.get("0009_7_615DD")
        self.assertEqual((run.format_version, run.app_version, run.difficulty, run.issues), (1, "1.0.0", 2, ()))
        self.assertAlmostEqual(run.seconds, 278.62, places=2)
        e1, e2, e3, e4 = (self.analysis()[str(n)] for n in (1, 2, 3, 4))
        # MC1 y MC2
        self.assertEqual({(r["G"], r["endReason"], r["timedOut"]) for r in (e1, e2, e3, e4)}, {("1", "completed", "0")})
        self.assertEqual([round(float(r["seconds"]), 2) for r in (e1, e2, e3, e4)], [25.45, 55.11, 43.03, 27.20])
        # MC3: E2 3/3 y E4 6/6
        self.assertEqual((e2["MC3_Mobs"], e2["MC3_Mreq"], e2["MC3_pct"]), ("3", "3", "100"))
        self.assertEqual((e4["MC3_Mobs"], e4["MC3_Mreq"], e4["MC3_pct"]), ("6", "6", "100"))
        # E1A–E1C
        self.assertEqual((e1["N"], e1["K"], e1["E1B_pct"], e1["E1B_PF"], e1["errorCollisionBot"], e1["errorInvalidUse"]),
                         ("1", "1", "100", "0", "0", "0"))
        # E2A–E2F: 21 registros, 16 marcaciones y 5 desmarcaciones; 10 aciertos y 6 errores
        self.assertEqual((e2["Nsel"], e2["deselections"], e2["E2B_A"], e2["E2B_F"], e2["E2B_pct"], e2["E2B_PF"]),
                         ("16", "5", "10", "6", "62.5", "37.5"))
        self.assertEqual((e2["E2C_A1"], e2["E2C_M"], e2["E2C_pct"]), ("2", "3", "66.7"))
        self.assertEqual((e2["E2D_Apr"], e2["E2D_Npr"], e2["E2D_pct"], e2["E2D_F"], e2["testsControlMatches"]),
                         ("3", "6", "50", "3", "1"))
        self.assertEqual((e2["E2E_Apr1"], e2["E2E_Mpr"], e2["E2E_pct"]), ("2", "3", "66.7"))
        self.assertEqual((e2["E2F_Rmod"], e2["E2F_Mreq"], e2["E2F_pct"]), ("3", "3", "100"))
        # E3A–E3D y E3Q
        self.assertEqual((e3["N"], e3["K"], e3["C"], e3["errorCollisionBot"], e3["errorInvalidCommand"], e3["Q"]),
                         ("2", "2", "1", "0", "0", "100"))
        self.assertEqual((e3["E3D_Rfase"], e3["E3D_Hreq"], e3["E3D_pct"]), ("2", "2", "100"))
        # E4A–E4C
        self.assertEqual((e4["N"], e4["E4B_A"], e4["E4B_F"], e4["E4B_pct"], e4["E4C_A1"], e4["E4C_M"]),
                         ("6", "6", "0", "100", "6", "6"))

    def test_pillars(self):
        rows = {(r["scenario"], r["pillar"]): r for r in self.rows("pilares")}
        values = {key: (r["indicator"], r["value"]) for key, r in rows.items() if r["indicator"]}
        self.assertEqual(values, {("1", "PA"): ("IPA1", "100"), ("2", "TD"): ("ITD2", "62.5"),
                                  ("3", "PA"): ("IPA3", "100"), ("4", "TD"): ("IC4", "100"),
                                  ("4", "RP"): ("IC4", "100")})
        self.assertEqual({rows[(str(n), "D")]["status"][:2] for n in (1, 2, 3, 4)}, {"NM"})
        self.assertEqual((rows[("4", "TD")]["shared"], rows[("1", "PA")]["shared"]), ("1", "0"))
        page = self.client.get("/?dif=2", headers=BROWSER).get_data(as_text=True)
        self.assertIn("62,5 %", page)
        self.assertEqual(self.status("/sesiones/0009_7_615DD"), 200)


class FormatOneTest(ServerCase):
    """Las reglas del 01/12/2026 sobre una muestra sintética del formato 1."""

    NAME = "0101_7_F1F1F.json"

    def setUp(self):
        super().setUp()
        model.INCLUDE_LEGACY = False
        self.put(self.NAME, sample(self.NAME))
        self.login()

    def data(self):
        return json.loads(sample(self.NAME))

    def save(self, data):
        self.put(self.NAME, json.dumps(data).encode())

    def analysis(self):
        return {r["scenario"]: r for r in self.rows("analisis")}

    def codes(self):
        return {(i.scenario, i.code) for i in server.dataset.get("0101_7_F1F1F").issues}

    def test_reads_cleanly(self):
        run = server.dataset.get("0101_7_F1F1F")
        self.assertEqual((run.format_version, run.app_version, run.end_reason, run.legacy), (1, "1.5.0", "completed", False))
        self.assertEqual(self.codes(), {(2, "pausa"), (4, "duplicado_tecnico")})
        rows = self.analysis()
        self.assertEqual({r["formatVersion"] for r in rows.values()}, {"1"})
        self.assertEqual((rows["2"]["seconds"], rows["2"]["pausedSeconds"]), ("90", "10"))
        for path in ("/?dif=1", "/sesiones", "/sesiones/0101_7_F1F1F", "/datos", "/exportar/todo.xlsx"):
            self.assertEqual(self.status(path), 200, path)

    def test_e1(self):
        e1 = self.analysis()["1"]
        self.assertEqual((e1["N"], e1["K"], e1["E1B_A"], e1["E1B_F"], e1["E1B_PF"], e1["controlMatches"]),
                         ("3", "3", "1", "2", "66.7", "1"))
        reasons = [r["failReason"] for r in self.rows("eventos") if r["scenario"] == "1"]
        self.assertEqual(reasons, ["incompleteSequence", "collision", ""])
        # Un resultado que falta antes de la primera resolución deja K en NC
        data = self.data()
        data["escenario1"]["attempts"][0]["solved"] = "0"
        self.save(data)
        e1 = self.analysis()["1"]
        self.assertEqual((e1["N"], e1["K"]), ("2", ""))
        self.assertTrue(e1["K_status"].startswith("NC"))

    def test_e2(self):
        e2 = self.analysis()["2"]
        self.assertEqual((e2["Nsel"], e2["deselections"], e2["E2B_F"], e2["E2B_PF"]), ("5", "1", "2", "40"))
        self.assertEqual((e2["E2C_A1"], e2["E2C_M"], e2["MC3_pct"]), ("1", "3", "100"))
        # Un solo Probar, de motores, resuelto
        self.assertEqual((e2["E2D_Apr"], e2["E2D_Npr"], e2["testsControlMatches"]), ("1", "1", "1"))
        self.assertEqual((e2["E2E_Apr1"], e2["E2E_Mpr"]), ("1", "1"))
        self.assertEqual((e2["E2F_Rmod"], e2["E2F_Mreq"], e2["E2F_pct"]), ("1", "3", "33.3"))
        # Un selected ausente no se convierte en 1
        data = self.data()
        del data["escenario2"]["selections"][0]["selected"]
        self.save(data)
        e2 = self.analysis()["2"]
        self.assertEqual((e2["Nsel"], e2["unreadableSelected"]), ("4", "1"))

    def test_e3(self):
        e3 = self.analysis()["3"]
        self.assertEqual((e3["N"], e3["K"], e3["unsolved"], e3["C"]), ("3", "3", "2", "2"))
        self.assertEqual((e3["E3D_Rfase"], e3["E3D_Hreq"], e3["E3D_pct"]), ("2", "2", "100"))
        self.assertTrue(e3["Q_status"].startswith("NA"))          # dificultad básica
        data = self.data()
        data["difficulty"] = 2
        data["escenario3"]["attempts"][0]["solutionPercent"] = 40
        data["escenario3"]["itemsRequired"].append({"itemType": "Caja", "count": 5})
        self.save(data)
        e3 = self.analysis()["3"]
        self.assertEqual(e3["Q"], "40")
        self.assertTrue(e3["E3D_status"].startswith("NC"))         # Caja pide 7 y 5 a la vez

    def test_e4_copy_and_conflict(self):
        e4 = self.analysis()["4"]
        self.assertEqual((e4["N"], e4["E4B_F"], e4["controlMatches"], e4["duplicates"]), ("6", "2", "1", "1"))
        events = [r for r in self.rows("eventos") if r["scenario"] == "4"]
        self.assertEqual([(r["seq"], r["duplicate"], r["counted"]) for r in events][-1], ("15", "1", "0"))
        # El mismo seq con otro contenido es un conflicto: la lista queda NC
        data = self.data()
        data["escenario4"]["placements"][2]["chip"] = "cuadrado_rombo"
        self.save(data)
        e4 = self.analysis()["4"]
        self.assertEqual((e4["N"], e4["E4B_pct"], e4["conflicts"]), ("", "", "1"))
        self.assertTrue(e4["E4B_status"].startswith("NC"))
        self.assertIn((4, "conflicto_seq"), self.codes())

    def test_contradictory_order_leaves_the_first_response_nc(self):
        data = self.data()
        placements = data["escenario4"]["placements"]
        # seq 14 (incorrecta) y seq 15 (correcta) intercambian la hora: por timestamp la primera es la correcta
        placements[0]["timestamp"], placements[1]["timestamp"] = placements[1]["timestamp"], placements[0]["timestamp"]
        placements[2]["timestamp"] = placements[1]["timestamp"]
        self.save(data)
        e4 = self.analysis()["4"]
        self.assertTrue(e4["E4C_status"].startswith("NC"))
        self.assertEqual(e4["E4B_pct"], "66.7")                    # la exactitud no depende del orden
        self.assertIn((4, "orden_distinto"), self.codes())

    def test_end_reason_decides_mc1(self):
        data = self.data()
        data["endReason"] = "appClosed"
        data["escenario3"].update(completed=False, endReason="appClosed")
        data["escenario2"].update(completed=False, endReason="abandoned")
        data["escenario4"].update(completed=False, endReason="")
        self.save(data)
        rows = self.analysis()
        self.assertEqual((rows["2"]["G"], rows["2"]["G_status"], rows["2"]["state"]), ("0", "", "parcial"))
        self.assertEqual((rows["3"]["G"], rows["3"]["G_status"]), ("", "interrupción técnica"))
        self.assertEqual((rows["4"]["G"], rows["4"]["G_status"]), ("", "sin cierre confirmado"))
        self.assertIn((4, "sin_motivo_cierre"), self.codes())
        page = self.client.get("/?dif=1", headers=BROWSER).get_data(as_text=True)
        self.assertIn("1 interrupción técnica", page)

    def test_time_balance_is_a_flag(self):
        data = self.data()
        data["escenario1"]["totalSeconds"] = 95.0          # el reto duró 80 s sin pausas
        self.save(data)
        self.assertIn((1, "tiempo_incoherente"), self.codes())
        row = self.analysis()["1"]
        self.assertEqual(row["seconds"], "95")
        self.assertIn("totalSeconds no cuadra", row["timeFlags"])

    def test_special_values_are_no_data(self):
        """Los valores especiales del visor: sin dato, nunca cero."""
        data = self.data()
        data["difficulty"] = 2
        attempts = data["escenario3"]["attempts"]
        attempts[0]["solutionPercent"] = -1                     # el nivel no tiene la solución cargada
        attempts[1].update(itemType="", remaining=-1, moved=-1)  # ejecución sin ficha de tipo
        data["escenario2"]["pauses"][0]["endUtc"] = ""            # guardado con una pausa abierta
        data["escenario2"]["totalSeconds"] = 70.0                 # no cuadra, pero con la pausa abierta no se mira
        self.save(data)
        e2, e3 = self.analysis()["2"], self.analysis()["3"]
        self.assertEqual(e3["Q"], "")
        self.assertIn("-1", e3["Q_status"])
        self.assertEqual(e3["errorCollisionBot"], "0")            # un 0 real
        events = [r for r in self.rows("eventos") if r["scenario"] == "3"]
        self.assertEqual([(r["solutionPercent"], r["remaining"], r["moved"]) for r in events][:2],
                         [("", "7", "5"), ("", "", "")])
        self.assertTrue({(2, "pausa_abierta")} <= self.codes())
        self.assertNotIn((2, "tiempo_incoherente"), self.codes())
        self.assertEqual(e2["seconds"], "70")
        self.assertIn("pausa sin cerrar", e2["timeFlags"])
        page = self.client.get("/sesiones/0101_7_F1F1F", headers=BROWSER).get_data(as_text=True)
        self.assertIn("1 sin cerrar", page)
        self.assertNotIn(">-1<", page)
        # Un endReason vacío es «sin cierre confirmado»
        data["escenario4"].update(completed=False, endReason="")
        self.save(data)
        self.assertEqual(self.analysis()["4"]["G_status"], "sin cierre confirmado")

    def test_unrounded_percentages(self):
        data = self.data()
        data["difficulty"] = 2
        data["escenario3"]["attempts"][0]["solutionPercent"] = 66.6666641
        self.save(data)
        self.assertEqual(self.analysis()["3"]["Q"], "66.7")
        events = [r for r in self.rows("eventos") if r["scenario"] == "3"]
        self.assertEqual(events[0]["solutionPercent"], "66.667")

    def test_versions_are_not_mixed(self):
        other = self.data()
        other.update(appVersion="1.6.0", sessionId=8)
        self.put("0101_8_F1F1F.json", json.dumps(other).encode())
        response = self.client.get("/?dif=1", headers=BROWSER)
        self.assertEqual(response.status_code, 302)
        self.assertIn("version=1.", response.headers["Location"])
        page = self.client.get("/?dif=1&version=1.6.0", headers=BROWSER).get_data(as_text=True)
        self.assertIn("versión 1.6.0", page)
        self.assertEqual({r["appVersion"] for r in self.rows("resumen")}, {"1.5.0", "1.6.0"})
        self.assertEqual(len(self.rows("sesiones", "?version=1.6.0")), 1)


if __name__ == "__main__":
    unittest.main()
