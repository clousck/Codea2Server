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
from codea2 import model, pillars  # noqa: E402

logging.disable(logging.CRITICAL)

# Sesiones con el formato anterior al 06/10/2026: uploads/ sigue lleno de ellas
SAMPLES = Path(__file__).resolve().parent / "fixtures"
CURRENT = Path(__file__).resolve().parents[2] / "JSON Samples"
# Los siete registros con que se escribió el documento de métricas del 19/10/2026
DOCUMENT = Path(__file__).resolve().parents[2] / "uploads"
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
        rows = {(r["scenario"], r["code"], r["indicator"]): r for r in self.rows("resumen")}
        pg = rows[("1", "MC1", "Porcentaje de finalización (PG)")]
        self.assertEqual((pg["value"], pg["numerator"], pg["denominator"]), ("100", "2", "2"))
        pf = rows[("2", "E2B", "PF · global ΣF/ΣN")]
        self.assertEqual((pf["value"], pf["numerator"], pf["denominator"]), ("25", "2", "8"))
        self.assertEqual(rows[("2", "E2B", "PF · promedio de los individuales")]["value"], "20")
        self.assertEqual(rows[("3", "E3A", "K · mediana")]["value"], "2")

    def test_filters_scope_the_downloads(self):
        self.assertEqual(len(self.rows("sesiones", "?dif=2")), 0)
        self.assertEqual([r["pin"] for r in self.rows("sesiones", "?pin=0102")], ["0102"])
        self.assertEqual([r["pin"] for r in self.rows("sesiones", "?pin=01*+-0102")], ["0101"])
        self.assertEqual(len(self.rows("sesiones", "?desde=2026-09-30&hasta=2026-09-30")), 2)
        self.assertEqual(len(self.rows("sesiones", "?desde=2026-10-01")), 0)

    def test_workbook_keeps_types(self):
        book = load_workbook(io.BytesIO(self.client.get("/exportar/todo.xlsx").data))
        self.assertEqual(book.sheetnames, ["analisis", "resumen", "sesiones", "eventos", "unidades", "pilares", "pilares_j1",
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
        self.assertEqual((e2["F"], e2["wrongSelections"], e2["controlMatches"]), ("2", "", ""))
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
    """Los ejemplos de cálculo del documento del 19/10/2026, con los mismos siete registros."""

    def setUp(self):
        super().setUp()
        for path in DOCUMENT.glob("*.json"):
            self.put(path.name, path.read_bytes())
        self.login()

    def analysis(self, query=""):
        return {(r["file"], r["scenario"]): r for r in self.rows("analisis", query)}

    def test_mc1_and_mc2(self):
        rows = self.analysis()
        e2 = rows[("0101_5.json", "2")]
        # MC2: 63,04 s, unos 1,05 min
        self.assertEqual((e2["G"], e2["seconds"], e2["minutes"]), ("1", "63.045", "1.051"))

    def test_e1(self):
        e1 = self.analysis()[("0105_5.json", "1")]
        # E1A: cinco ejecuciones con éxito al final · E1B: 4 de 5, 80 % · E1C: 1 colisión, 0 y 8
        self.assertEqual((e1["N"], e1["K"], e1["F"], e1["PF"], e1["failedAttempts"], e1["controlMatches"]),
                         ("5", "5", "4", "80", "4", "1"))
        self.assertEqual((e1["errorCollisionBot"], e1["errorIncompleteSequence"], e1["errorInvalidCommand"]),
                         ("1", "0", "8"))

    def test_e2(self):
        e2 = self.analysis()[("0101_5.json", "2")]
        # 7 eventos, 2 deselecciones: 5 decisiones, 2 incorrectas (40 %); primer acierto 2 de 3
        self.assertEqual((e2["N"], e2["F"], e2["PF"], e2["wrongSelections"], e2["controlMatches"]),
                         ("5", "2", "40", "2", "1"))
        self.assertEqual((e2["A"], e2["M"], e2["P1"]), ("2", "3", "66.7"))
        self.assertEqual(sum(1 for r in self.rows("eventos") if r["file"] == "0101_5.json" and r["scenario"] == "2"), 7)

    def test_e3(self):
        rows = self.analysis()
        e3 = rows[("0101_5.json", "3")]
        # De 7 repeticiones con Caja a 3 con Barril: un par evaluable y un cambio
        self.assertEqual((e3["N"], e3["K"], e3["unsolved"], e3["C"], e3["pairsEvaluable"], e3["pairsExcluded"]),
                         ("2", "2", "1", "1", "1", "0"))
        # Sin tasa de fallos: failedAttempts 0 convive con una ejecución sin resolución
        self.assertEqual((e3["F"], e3["PF"], e3["failedAttempts"], e3["controlMatches"]), ("", "", "0", ""))
        # Con itemType vacío no hay pares evaluables: C queda sin dato
        zero = rows[("0000_3.json", "3")]
        self.assertEqual((zero["C"], zero["pairsEvaluable"], zero["pairsExcluded"]), ("", "0", "2"))

    def test_e4(self):
        e4 = self.analysis()[("0101_5.json", "4")]
        # 7 colocaciones y 17 agarres: N = 7 · 3 de 7, 42,9 % · primer acierto 2 de 4, 50 %
        self.assertEqual((e4["N"], e4["chipsGrabbed"], e4["F"], e4["PF"], e4["wrongPlacements"]),
                         ("7", "17", "3", "42.9", "3"))
        self.assertEqual((e4["A"], e4["M"], e4["P1"]), ("2", "4", "50"))

    def test_counters_agree_except_in_e3(self):
        # Sección 8.4: E1, E2 y E4 coinciden con sus contadores en los siete registros
        rows = self.rows("analisis")
        self.assertEqual({(r["scenario"], r["controlMatches"]) for r in rows}, {("1", "1"), ("2", "1"), ("3", ""), ("4", "1")})
        self.assertNotIn("contador", {i.code for r in server.dataset.runs() for i in r.issues})
        # En E3 las ejecuciones con solved = 0 difieren de failedAttempts en los siete
        self.assertTrue(all(r["unsolved"] != r["failedAttempts"] for r in rows if r["scenario"] == "3"))

    def test_time_checks_of_section_8_5(self):
        codes = {(r.id, i.scenario, i.code) for r in server.dataset.runs() for i in r.issues}
        # Un evento de E3 unos 0,022 s antes del inicio y uno de E4 1,77 s antes
        self.assertIn(("0102_6", 3, "evento_antes"), codes)
        self.assertIn(("0000_3", 4, "evento_antes"), codes)
        # durationSeconds de 56,51 s con totalSeconds de 29,61 s
        self.assertIn(("0102_6", 3, "duracion_mayor"), codes)
        # Un E2 con 139,92 s de reloj y 116,64 s de cronómetro: pausa, el tiempo sigue valiendo
        self.assertIn(("0103_4", 2, "pausa"), codes)
        rows = self.analysis()
        self.assertEqual(rows[("0103_4.json", "2")]["seconds"], "116.645")
        e3 = rows[("0102_6.json", "3")]
        self.assertEqual((e3["seconds"], e3["recordedSeconds"]), ("", "29.611"))
        self.assertIn("un evento dura más que el escenario", e3["time_excluded"])

    def test_group_summary(self):
        rows = {(r["scenario"], r["indicator"]): r for r in self.rows("resumen")}
        self.assertEqual(rows[("1", "Porcentaje de finalización (PG)")]["value"], "100")
        # K de E1: 1, 1, 1, 1, 2, 5, 2 → mediana 1, promedio de los disponibles 13/7
        self.assertEqual((rows[("1", "K · mediana")]["value"], rows[("1", "K · promedio de los disponibles")]["value"]),
                         ("1", "1.857"))
        self.assertEqual(rows[("1", "K · máximo")]["value"], "5")

    def test_metrics_page(self):
        response = self.client.get("/", headers=BROWSER)
        self.assertEqual((response.status_code, response.headers["Location"]), (302, "/?dif=1"))
        page = self.client.get("/?dif=1", headers=BROWSER).get_data(as_text=True)
        for code in ("MC1", "MC2", "E1A", "E1B", "E1C", "E2A", "E2B", "E2C", "E3A", "E3B", "E3C", "E4A", "E4B", "E4C",
                     "E1J2", "E2J2", "E3J2", "E4J2"):
            self.assertIn(f">{code}<", page)
        # Los perfiles de los pilares y las métricas fuera del documento ya no tienen tarjeta
        for gone in (">E1P<", ">E2P<", ">E1S<", ">E1I<", "Ficha"):
            self.assertNotIn(gone, page)
        self.assertEqual(self.status("/sesiones/0105_5"), 200)


class CurrentMetricsTest(ServerCase):
    """Las mismas métricas con el formato del 06/10/2026 y lo que no se puede calcular."""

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
        self.assertEqual((e1["G"], e1["N"], e1["K"], e1["F"], e1["PF"], e1["seconds"]), ("1", "1", "1", "0", "0", "32.946"))
        self.assertEqual((e2["N"], e2["F"], e2["PF"], e2["A"], e2["M"], e2["P1"]), ("5", "2", "40", "2", "3", "66.7"))
        self.assertEqual((e3["N"], e3["K"], e3["unsolved"], e3["C"]), ("2", "2", "1", "1"))
        self.assertEqual((e4["N"], e4["F"], e4["PF"], e4["A"], e4["M"]), ("7", "3", "42.9", "2", "4"))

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
        self.assertEqual((e3["G"], e3["G_excluded"], e3["K"], e3["seconds"]), ("", "sin cierre confirmado", "", ""))
        self.assertEqual((e3["C"], e3["pairsEvaluable"], e3["pairsExcluded"]), ("", "0", "1"))
        self.assertEqual((e4["G"], e4["G_excluded"], e4["N"], e4["PF"]), ("", "no iniciado", "", ""))
        self.assertEqual(self.status("/?dif=1"), 200)

    def test_room_that_runs_out_of_time_is_a_final_result(self):
        data = self.current()
        data["escenario2"].update(completed=False, timedOut=True)
        data["endedUtc"] = ""
        self.put("0109_9_00000.json", json.dumps(dict(data, pin="0109", sessionId=9)).encode())
        row = self.analysis()[("0109_9_00000.json", "2")]
        self.assertEqual((row["G"], row["timedOut"], row["G_excluded"], row["time_excluded"]),
                         ("0", "1", "", "tiempo agotado"))
        self.assertNotIn("sin_completar", {i.code for i in server.dataset.get("0109_9_00000").issues})
        self.assertEqual(self.status("/sesiones/0109_9_00000"), 200)

    def test_events_are_counted_in_timestamp_order(self):
        # El JSON trae la colocación correcta antes, pero ocurrió después: el primer acierto es el de la hora
        data = self.current()
        placements = data["escenario4"]["placements"]
        first = next(i for i, p in enumerate(placements) if p["socket"] == placements[0]["socket"] and p["correct"])
        placements[0], placements[first] = placements[first], placements[0]
        self.put("0101_5_00000.json", json.dumps(data).encode())
        self.assertEqual(self.analysis()[("0101_5_00000.json", "4")]["A"], "2")
        events = [r for r in self.rows("eventos") if r["scenario"] == "4"]
        self.assertEqual(events[0]["index"], str(first + 1))

    def test_time_that_cannot_be_trusted_is_shown_but_left_out_of_mc2(self):
        data = self.current()
        data["escenario1"]["startedUtc"] = "2026-09-30T15:17:05.0000000Z"
        data["escenario1"]["totalSeconds"] = 2.118
        self.put("0109_9_00000.json", json.dumps(dict(data, pin="0109", sessionId=9)).encode())
        row = self.analysis()[("0109_9_00000.json", "1")]
        self.assertEqual((row["seconds"], row["recordedSeconds"]), ("", "2.118"))
        self.assertTrue(row["time_excluded"].startswith("sin validar: hay un evento anterior al inicio del reto"))
        page = self.client.get("/sesiones/0109_9_00000", headers=BROWSER).get_data(as_text=True)
        self.assertIn("sin validar: hay un evento anterior al inicio del reto", page)

    def test_a_pause_does_not_invalidate_the_time(self):
        data = json.loads(sample("0004_3_615DD.json").decode("utf-8-sig"))
        data["escenario2"]["totalSeconds"] -= 30          # 30 s de pausa: el reloj va por delante
        data["escenario3"]["totalSeconds"] += 30          # el cronómetro por delante del reloj
        self.put("0004_3_615DD.json", json.dumps(data).encode())
        codes = {(i.scenario, i.code) for i in server.dataset.get("0004_3_615DD").issues}
        self.assertTrue({(2, "pausa"), (3, "tiempo_distinto")} <= codes, codes)
        rows = self.analysis("?dif=2")
        e2, e3 = rows[("0004_3_615DD.json", "2")], rows[("0004_3_615DD.json", "3")]
        self.assertEqual((e2["seconds"], e2["time_excluded"]), ("34.931", ""))
        self.assertEqual(e3["seconds"], "")
        self.assertIn("totalSeconds supera al reloj", e3["time_excluded"])

    def test_counter_that_disagrees_is_kept_and_flagged(self):
        # 1242: dos ejecuciones con solved = 0 y failedAttempts = 1. Se conservan los dos valores
        self.put("1242_19_615DD.json", sample("1242_19_615DD.json"))
        row = self.analysis()[("1242_19_615DD.json", "1")]
        self.assertEqual((row["F"], row["failedAttempts"], row["controlMatches"]), ("2", "1", "0"))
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
        # Sesiones reales con los APK del 22/10 y el 09/11: se leen y se miden sin la clave de soluciones
        for name in ("0103_3_68793.json", "0601_1_7D44A.json", "0004_3_615DD.json", "1242_19_615DD.json"):
            self.put(name, sample(name))
        self.put("0007_42_3F9A1.json", (CURRENT / "0007_42_3F9A1.json").read_bytes())
        e1 = self.analysis("?dif=1")[("0103_3_68793.json", "1")]
        self.assertEqual((e1["G"], e1["timedOut"], e1["K"]), ("0", "1", ""))
        e1 = self.analysis("?dif=2")[("0007_42_3F9A1.json", "1")]
        self.assertEqual((e1["N"], e1["K"], e1["F"], e1["PF"]), ("3", "3", "2", "66.7"))
        self.assertIn(4, {i.scenario for i in server.dataset.get("0103_3_68793").issues if i.code == "duplicado_tecnico"})
        run = server.dataset.get("0601_1_7D44A")
        self.assertIn("visor_parado", {i.code for i in run.issues})
        self.assertAlmostEqual(run.seconds, 829.48, places=1)
        for path in ("/?dif=1", "/?dif=2", "/sesiones/0103_3_68793", "/sesiones/0007_42_3F9A1", "/sesiones"):
            self.assertEqual(self.status(path), 200, path)


class FormatOneTest(ServerCase):
    """El formato 1 (prompt del 17/11/2026). La muestra es sintética: sigue el contrato al pie de la
    letra y se sustituirá por una sesión real del visor cuando exista."""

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
        # La pausa informa y el seq repetido de E4 se avisa; nada más
        self.assertEqual(self.codes(), {(2, "pausa"), (4, "duplicado_tecnico")})
        rows = self.analysis()
        self.assertEqual({r["formatVersion"] for r in rows.values()}, {"1"})
        self.assertEqual((rows["2"]["seconds"], rows["2"]["pausedSeconds"]), ("90", "10"))
        for path in ("/?dif=1", "/sesiones", "/sesiones/0101_7_F1F1F", "/datos", "/exportar/todo.xlsx"):
            self.assertEqual(self.status(path), 200, path)

    def test_e1_fail_reasons(self):
        e1 = self.analysis()["1"]
        self.assertEqual((e1["N"], e1["K"], e1["F"], e1["controlMatches"]), ("3", "3", "2", "1"))
        self.assertEqual((e1["fail_collision"], e1["fail_incompleteSequence"], e1["fail_invalidUse"], e1["fail_unknown"]),
                         ("1", "1", "0", "0"))
        data = self.data()
        data["escenario1"]["attempts"][0]["failReason"] = ""
        self.save(data)
        self.assertEqual(self.analysis()["1"]["fail_unknown"], "1")
        self.assertIn((1, "sin_motivo_fallo"), self.codes())

    def test_e2_deselections_and_coverage(self):
        e2 = self.analysis()["2"]
        # 6 eventos, 1 deselección: 5 decisiones, 2 incorrectas; primera correcta solo en generadores
        self.assertEqual((e2["N"], e2["F"], e2["PF"], e2["controlMatches"]), ("5", "2", "40", "1"))
        self.assertEqual((e2["A"], e2["M"], e2["required"], e2["P1"]), ("1", "3", "3", "33.3"))

    def test_e3_adjustment(self):
        e3 = self.analysis()["3"]
        # 5 Caja con 7 restantes (d = −2), 2 Caja con 2 (d = 0), 3 Barril con 3 (d = 0)
        self.assertEqual((e3["N"], e3["K"], e3["unsolved"], e3["C"]), ("3", "3", "2", "2"))
        self.assertEqual((e3["adjusted"], e3["adjustEvaluable"], e3["adjustPct"], e3["adjustMedian"], e3["optimal"]),
                         ("2", "3", "66.7", "0", "0"))
        self.assertEqual((e3["F"], e3["failedAttempts"]), ("", ""))
        deviations = [r["deviation"] for r in self.rows("eventos") if r["scenario"] == "3"]
        self.assertEqual(deviations, ["-2", "0", "0"])
        # La resolución óptima: 7 Caja y 3 Barril, una ejecución por tipo
        data = self.data()
        attempts = data["escenario3"]["attempts"]
        attempts[1].update(repetitions=7, remaining=7, moved=7, seq=11)
        data["escenario3"]["attempts"] = attempts[1:]
        self.save(data)
        e3 = self.analysis()["3"]
        self.assertEqual((e3["N"], e3["adjusted"], e3["adjustEvaluable"], e3["optimal"]), ("2", "2", "2", "1"))
        rows = {(r["code"], r["indicator"]): r for r in self.rows("resumen") if r["scenario"] == "3"}
        self.assertEqual((rows[("E3C", "Resoluciones óptimas")]["value"], rows[("E3C", "Resoluciones óptimas")]["denominator"]),
                         ("1", "1"))

    def test_e4_duplicate_seq_counts_once(self):
        e4 = self.analysis()["4"]
        # 7 entradas, una repite el seq 15: 6 colocaciones, 2 incorrectas, igual que wrongPlacements
        self.assertEqual((e4["N"], e4["F"], e4["controlMatches"]), ("6", "2", "1"))
        self.assertEqual((e4["A"], e4["M"], e4["required"]), ("2", "4", "4"))
        events = [r for r in self.rows("eventos") if r["scenario"] == "4"]
        self.assertEqual([(r["seq"], r["duplicate"], r["counted"]) for r in events][1:3], [("15", "0", "1"), ("15", "1", "0")])

    def test_counted_in_seq_order(self):
        # El JSON trae las colocaciones desordenadas: se cuentan por seq
        data = self.data()
        data["escenario4"]["placements"].reverse()
        self.save(data)
        self.assertEqual((self.analysis()["4"]["A"], self.analysis()["4"]["N"]), ("2", "6"))
        # Si la hora retrocede al seguir el seq, se avisa
        data["escenario4"]["placements"][0]["timestamp"] = "2026-11-20T15:06:21.000Z"
        self.save(data)
        self.assertIn((4, "orden_distinto"), self.codes())

    def test_end_reason_decides_mc1(self):
        data = self.data()
        data["endReason"] = "appClosed"
        data["escenario3"].update(completed=False, endReason="appClosed")
        data["escenario2"].update(completed=False, endReason="abandoned")
        data["escenario4"].update(completed=False, endReason="")
        self.save(data)
        rows = self.analysis()
        self.assertEqual((rows["2"]["G"], rows["2"]["G_excluded"]), ("0", ""))
        self.assertEqual((rows["3"]["G"], rows["3"]["G_excluded"]), ("", "interrupción técnica"))
        self.assertEqual((rows["4"]["G"], rows["4"]["G_excluded"]), ("", "sin cierre confirmado"))
        self.assertIn((4, "sin_motivo_cierre"), self.codes())
        page = self.client.get("/?dif=1", headers=BROWSER).get_data(as_text=True)
        self.assertIn("1 interrupción técnica", page)

    def test_time_balance(self):
        data = self.data()
        data["escenario1"]["totalSeconds"] = 95.0          # el reto duró 80 s sin pausas
        data["escenario4"]["placements"][0]["timestamp"] = "2026-11-20T15:06:15.000Z"   # antes del reto
        self.save(data)
        self.assertTrue({(1, "tiempo_incoherente"), (4, "evento_antes")} <= self.codes())
        rows = self.analysis()
        self.assertEqual(rows["1"]["seconds"], "")
        self.assertIn("totalSeconds no cuadra", rows["1"]["time_excluded"])
        self.assertIn("anterior al inicio del reto", rows["4"]["time_excluded"])
        # Un evento entre el inicio de la sala y el del reto no es anterior al reto: no se avisa
        data = self.data()
        data["escenario4"]["placements"][0]["timestamp"] = "2026-11-20T15:06:25.000Z"
        self.save(data)
        self.assertNotIn((4, "evento_antes"), self.codes())

    def test_app_versions_are_not_mixed_silently(self):
        other = self.data()
        other.update(appVersion="1.6.0", sessionId=8)
        self.put("0101_8_F1F1F.json", json.dumps(other).encode())
        page = self.client.get("/?dif=1", headers=BROWSER).get_data(as_text=True)
        self.assertIn("mezcla 2 versiones de la aplicación (1.5.0, 1.6.0)", page)
        self.assertEqual({r["appVersions"] for r in self.rows("resumen")}, {"1.5.0, 1.6.0"})


class PillarsTest(ServerCase):
    """E1J a E4J (documento del 29/11/2026, reglas J1.0)."""

    NAME = "0101_7_F1F1F.json"

    def setUp(self):
        super().setUp()
        model.INCLUDE_LEGACY = False
        self.login()

    def save(self, change=lambda data: None):
        data = json.loads(sample(self.NAME))
        change(data)
        self.put(self.NAME, json.dumps(data).encode())
        return {r["scenario"]: r for r in self.rows("pilares_j1")}

    def shares(self, row):
        return tuple(row[f"J_{p}"] for p in ("D", "TD", "PA", "RP"))

    def test_cases_of_section_1_5(self):
        def e3(data):
            base = data["escenario3"]["attempts"][0]
            data["escenario3"]["attempts"] = [dict(base, repetitions=n, seq=50 + i) for i, n in enumerate((1, 2, 3, 4))]
        rows = self.save(e3)
        self.assertEqual(self.shares(rows["1"]), ("0", "0", "100", "0"))
        self.assertEqual(self.shares(rows["2"]), ("0", "100", "0", "0"))
        # El ejemplo del documento: N = 4, R = 3
        self.assertEqual((rows["3"]["N"], rows["3"]["R"], rows["3"]["S_PA"], rows["3"]["S_RP"]), ("4", "3", "2.5", "1.5"))
        self.assertEqual(self.shares(rows["3"]), ("0", "0", "62.5", "37.5"))
        self.assertEqual(self.shares(rows["4"]), ("0", "50", "0", "50"))

    def test_counts(self):
        rows = self.save()
        self.assertEqual((rows["2"]["received"], rows["2"]["deselected"], rows["2"]["N"], rows["2"]["coverage"]),
                         ("6", "1", "5", "100"))
        # El duplicado se señala y sigue contando, aunque E4A lo descarte
        self.assertEqual((rows["4"]["N"], rows["4"]["duplicates"]), ("7", "1"))

    def test_visor_booleans(self):
        def booleans(data):
            for key, events, flag in (("1", "attempts", "solved"), ("2", "selections", "correct"),
                                      ("3", "attempts", "solved"), ("4", "placements", "correct")):
                for event in data[f"escenario{key}"][events]:
                    event[flag] = bool(event[flag])
        rows = self.save(booleans)
        self.assertEqual([rows[n]["N"] for n in "1234"], ["3", "5", "3", "7"])
        self.assertEqual(rows["1"]["booleans"], "3")

    def test_invalid_entries(self):
        def spoil(data):
            first, second, third = data["escenario1"]["attempts"]
            first["solved"], second["sequence"] = "1", [" "]
            data["escenario3"]["attempts"][0]["repetitions"] = 0
            data["escenario3"]["attempts"][1]["repetitions"] = True
            data["escenario2"]["selections"][0]["selected"] = None
            data["escenario4"]["placements"].append("roto")
        rows = self.save(spoil)
        self.assertEqual((rows["1"]["N"], rows["1"]["invalid"], rows["1"]["coverage"]), ("1", "2", "33.3"))
        self.assertEqual((rows["3"]["N"], rows["3"]["invalid"]), ("1", "2"))
        self.assertEqual((rows["2"]["N"], rows["2"]["invalid"]), ("4", "1"))
        self.assertEqual((rows["4"]["N"], rows["4"]["invalid"]), ("7", "1"))

    def test_no_records_is_nc(self):
        def empty(data):
            data["escenario1"]["attempts"] = []
            del data["escenario2"]["selections"]
            data["escenario3"]["started"] = False
            data["escenario4"]["completed"] = False  # sin completar también se procesa
        rows = self.save(empty)
        self.assertEqual((rows["1"]["N"], rows["1"]["coverage"], self.shares(rows["1"])), ("0", "", ("",) * 4))
        self.assertEqual((rows["2"]["listMissing"], self.shares(rows["2"])), ("1", ("",) * 4))
        self.assertEqual((rows["3"]["started"], rows["3"]["N"]), ("0", ""))
        self.assertEqual(self.shares(rows["4"]), ("0", "50", "0", "50"))
        for path in ("/?dif=1", "/sesiones/0101_7_F1F1F", "/exportar/todo.xlsx"):
            self.assertEqual(self.status(path), 200, path)

    def test_rounding_adds_up_to_100(self):
        # Tres tercios: la décima que sobra es del primero en el orden D, TD, PA, RP
        self.assertEqual(pillars.shares({"D": 0, "TD": 1, "PA": 1, "RP": 1}, 3),
                         {"D": 0, "TD": 33.4, "PA": 33.3, "RP": 33.3})
        self.assertEqual(pillars.shares({"D": 0, "TD": 0, "PA": 5, "RP": 1}, 6),
                         {"D": 0, "TD": 0, "PA": 83.3, "RP": 16.7})

    def test_group_both_ways(self):
        self.save()
        other = json.loads(sample(self.NAME))
        other.update(pin="0102", sessionId=8)
        base = other["escenario3"]["attempts"][0]
        other["escenario3"]["attempts"] = [dict(base, repetitions=1)]
        self.put("0102_8_F1F1F.json", json.dumps(other).encode())
        rows = {r["indicator"]: r for r in self.rows("resumen") if r["code"] == "E3J"}
        # Una sesión 50 % (N = 3) y otra 100 % (N = 1): promedio 75, global 2,5 de 4
        self.assertEqual(rows["Pensamiento algorítmico · promedio de los individuales"]["value"], "75")
        overall = rows["Pensamiento algorítmico · global ΣS/ΣN"]
        self.assertEqual((overall["value"], overall["numerator"], overall["denominator"]), ("62.5", "2.5", "4"))


class PerformanceTest(ServerCase):
    """E1J2 a E4J2 (reglas J2.0, provisionales)."""

    NAME = "0101_7_F1F1F.json"

    def setUp(self):
        super().setUp()
        model.INCLUDE_LEGACY = False
        self.login()

    def save(self, change=lambda data: None, name=NAME):
        data = json.loads(sample(self.NAME))
        change(data)
        self.put(name, json.dumps(data).encode())
        return {(r["scenario"], r["pillar"]): r for r in self.rows("pilares") if r["file"] == name}

    def test_values(self):
        def quality(data):
            for attempt, value in zip(data["escenario1"]["attempts"], (50, 75, 100)):
                attempt["solutionPercent"] = value
            data["escenario2"]["attempts"] = [
                {"seq": 90, "module": "motores", "solved": False}, {"seq": 91, "module": "motores", "solved": True},
                {"seq": 92, "module": "generadores", "solved": True}]
        rows = self.save(quality)
        values = {k: r["value"] for k, r in rows.items() if r["state"] == "ok"}
        # E1: dos secuencias con dos de las tres partes y una completa
        self.assertEqual((values[("1", "D")], values[("1", "PA")]), ("77.8", "75"))
        # E2: un módulo de dos reparado al primer Probar; 3 de 5 selecciones correctas
        self.assertEqual((values[("2", "D")], values[("2", "TD")]), ("50", "60"))
        # E3: objeto y repeticiones; la primera ejecución falla las repeticiones
        self.assertEqual((values[("3", "D")], values[("3", "RP")]), ("83.3", "66.7"))
        # E4: 4 receptáculos en 4 tramos, sin contar el seq repetido; 4 de 6; 2 de 4
        self.assertEqual((values[("4", "D")], values[("4", "TD")], values[("4", "RP")]), ("100", "66.7", "50"))

    def test_what_does_not_apply_is_not_zero(self):
        rows = self.save()
        for key in (("1", "TD"), ("1", "RP"), ("2", "PA"), ("2", "RP"), ("3", "TD"), ("3", "PA"), ("4", "PA")):
            self.assertEqual((rows[key]["state"], rows[key]["value"]), ("NA", ""), key)

    def test_e3_algorithmic_only_in_intermediate(self):
        def intermediate(data):
            data["difficulty"] = 2
            for attempt in data["escenario3"]["attempts"]:
                attempt["solutionPercent"] = 50
        rows = self.save(intermediate)
        self.assertEqual((rows[("3", "PA")]["state"], rows[("3", "PA")]["value"]), ("ok", "50"))
        # El traslado cuenta como tercera parte: (1 + 2 + 2) de 9
        self.assertEqual(rows[("3", "D")]["value"], "55.6")
        self.assertEqual(self.status("/?dif=2"), 200)

    def test_missing_data_is_nc(self):
        def strip(data):
            for attempt in data["escenario1"]["attempts"]:
                attempt["solutionPercent"] = -1
            data["escenario2"].pop("attempts", None)
            data["escenario4"]["placements"] = data["escenario4"]["placements"][:1]
        rows = self.save(strip)
        for key in (("1", "PA"), ("2", "D"), ("4", "D")):
            self.assertEqual((rows[key]["state"], rows[key]["value"]), ("NC", ""), key)

    def test_booleans_and_order(self):
        def booleans(data):
            for event in data["escenario4"]["placements"]:
                event["correct"] = bool(event["correct"])
            data["escenario4"]["placements"].reverse()
        rows = self.save(booleans)
        self.assertEqual([rows[("4", p)]["value"] for p in ("D", "TD", "RP")], ["100", "66.7", "50"])

    def test_continuity(self):
        def jump(data):
            base = data["escenario4"]["placements"][0]
            data["escenario4"]["placements"] = [dict(base, seq=60 + i, socket=s, correct=0,
                                                     timestamp=f"2026-11-20T15:06:{30 + i}.000Z")
                                                for i, s in enumerate("abab")]
        # Dos receptáculos en cuatro tramos
        self.assertEqual(self.save(jump)[("4", "D")]["value"], "50")

    def test_partial_is_shown_with_its_progress(self):
        def cut(data):
            data["escenario3"].update(completed=False, timedOut=True, endReason="timedOut")
            data["escenario3"]["attempts"] = data["escenario3"]["attempts"][-1:]
            data["escenario3"]["attempts"][0]["phaseCompleted"] = 1
        row = self.save(cut)[("3", "RP")]
        self.assertEqual((row["value"], row["partial"], row["progressDone"], row["progressTotal"]),
                         ("100", "1", "1", "2"))
        self.assertIn("1 de 2 tipos de objeto", self.client.get("/sesiones/0101_7_F1F1F", headers=BROWSER).get_data(as_text=True))
        self.assertIn("1 parcial", self.client.get("/?dif=1", headers=BROWSER).get_data(as_text=True))

    def test_technical_interruption_stays_out_of_the_group(self):
        self.save()

        def closed(data):
            data.update(pin="0102", sessionId=8, endReason="appClosed")
            data["escenario4"].update(completed=False, endReason="appClosed")
            for event in data["escenario4"]["placements"]:
                event["correct"] = 0
        self.save(closed, "0102_8_F1F1F.json")
        rows = {r["indicator"]: r for r in self.rows("resumen") if r["code"] == "E4J2"}
        mean = rows["Toma de decisiones · promedio de los individuales"]
        self.assertEqual((mean["value"], mean["sessions"]), ("66.7", "1"))

    def test_not_started(self):
        rows = self.save(lambda data: data["escenario2"].update(started=False))
        self.assertEqual((rows[("2", "TD")]["state"], rows[("2", "TD")]["value"]), ("notStarted", ""))


if __name__ == "__main__":
    unittest.main()
