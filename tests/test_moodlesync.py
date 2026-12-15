"""Tests für MoodleSync – gegen einen nachgebauten Moodle-Server (kein echtes Moodle nötig).

Ausführen:  pip install -r requirements.txt pytest && python -m playwright install chromium && pytest
Optional:   MOODLESYNC_TEST_CHROME=/pfad/zu/chrome  (vorhandenes Chrome statt Playwright-Chromium)
"""
import datetime as dt
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import pytest

HOME = Path(tempfile.mkdtemp(prefix="moodlesync-test-"))
os.environ["MOODLESYNC_HOME"] = str(HOME / "app")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import moodlesync as m  # noqa: E402

if os.environ.get("MOODLESYNC_TEST_CHROME"):
    from playwright.sync_api._generated import BrowserType
    _orig_launch = BrowserType.launch
    BrowserType.launch = lambda self, **kw: _orig_launch(
        self, executable_path=os.environ["MOODLESYNC_TEST_CHROME"], **{**kw, "headless": True})
else:
    from playwright.sync_api._generated import BrowserType
    _orig_launch = BrowserType.launch
    BrowserType.launch = lambda self, **kw: _orig_launch(self, **{**kw, "headless": True})

SEM = m.current_semester()
SEM_NAME = m.semester_label(SEM)
OLD_NAME = m.semester_label(("S", SEM[1]) if SEM[0] == "W" else ("W", SEM[1] - 1))
ts = lambda y, mo, d: int(dt.datetime(y, mo, d).timestamp())


# ------------------------------------------------------------------ Mock-Moodle

class Mock:
    files = {}
    courses = []
    states = {}
    redirects = {}
    guest = False
    login_delay_ms = 0


def reset_mock():
    Mock.files = {
        "/pluginfile.php/10/mod_resource/content/3/Folien 01.pdf": b"%PDF folien01",
        "/pluginfile.php/11/mod_resource/content/1/praesenz01.pdf": b"%PDF praesenz01",
        "/pluginfile.php/12/mod_folder/content/2/Blatt03.pdf": b"%PDF blatt3",
        "/pluginfile.php/12/mod_folder/content/2/Loesungen/L03.pdf": b"%PDF l3",
        "/pluginfile.php/13/course/section/77/Literaturliste.pdf": b"%PDF literatur",
        "/pluginfile.php/14/mod_resource/content/1/Info.pdf": b"%PDF info",
        "/pluginfile.php/40/mod_assign/introattachment/0/blatt07.pdf": b"%PDF blatt7",
        "/pluginfile.php/40/assignsubmission_file/submission_files/9/meine_abgabe.pdf": b"%PDF meins",
        "/pluginfile.php/30/mod_resource/content/1/alt.pdf": b"%PDF alt",
        "/ext/skript/skript.pdf": b"%PDF skript v1",
        "/ext/skript/vl/vl01.pdf": b"%PDF vl01",
    }
    Mock.courses = [
        {"id": 1, "fullname": f"Datenbanksysteme ({SEM_NAME}) (Prof. X)", "shortname": "DBS", "startdate": 0},
        {"id": 2, "fullname": f"Lineare Algebra {SEM_NAME}", "shortname": "LA", "startdate": 0},
        {"id": 3, "fullname": f"Datenbanksysteme ({OLD_NAME})", "shortname": "DBSalt", "startdate": 0},
    ]
    Mock.states = {
        1: {"section": [{"id": 100, "number": 0, "title": "Allgemeines"}, {"id": 101, "number": 1, "title": "Woche 1"}],
            "cm": [{"id": 501, "name": "Folien 01", "module": "resource", "sectionid": 101},
                   {"id": 502, "name": "Präsenzübung 1", "module": "resource", "sectionid": 101},
                   {"id": 503, "name": "Übungsblätter", "module": "folder", "sectionid": 101},
                   {"id": 504, "name": "Videoaufzeichnungen", "module": "url", "sectionid": 100},
                   {"id": 505, "name": "Info", "module": "resource", "sectionid": 100},
                   {"id": 506, "name": "Forum", "module": "forum", "sectionid": 100},
                   {"id": 507, "name": "versteckt", "module": "resource", "sectionid": 100, "uservisible": False}]},
        2: {"section": [{"id": 200, "number": 1, "title": "Abgaben"}],
            "cm": [{"id": 801, "name": "Abgabe Blatt 7", "module": "assign", "sectionid": 200}]},
        3: {"section": [], "cm": [{"id": 701, "name": "alt", "module": "resource", "sectionid": 0}]},
    }
    Mock.redirects = {501: "/pluginfile.php/10/mod_resource/content/3/Folien%2001.pdf",
                      502: "/pluginfile.php/11/mod_resource/content/1/praesenz01.pdf",
                      505: "/pluginfile.php/14/mod_resource/content/1/Info.pdf",
                      507: "/pluginfile.php/30/mod_resource/content/1/alt.pdf",
                      701: "/pluginfile.php/30/mod_resource/content/1/alt.pdf"}
    Mock.guest = False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body=b"", ctype="text/html", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self):
        p = unquote(urlparse(self.path).path)
        if p in Mock.files:
            return self.send(200, Mock.files[p], "application/pdf",
                             {"ETag": '"%x"' % (hash(Mock.files[p]) & 0xFFFFFFFF)})
        self.send(404)

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        base = SERVER["base"]
        if u.path == "/login/index.php":  # "Login": nach kurzer Zeit weiter zu Moodle (simuliert Nutzer)
            return self.send(200, f"<html><body>Login<script>setTimeout(()=>location.href='/', "
                                  f"{Mock.login_delay_ms})</script></body></html>".encode())
        if u.path in ("/", "/my/"):
            return self.send(200, f"<html><body><script>window.M={{cfg:{{sesskey:'sk1',wwwroot:'{base}'}}}}"
                                  f"</script></body></html>".encode())
        if u.path == "/mod/resource/view.php":
            return self.send(303, headers={"Location": base + Mock.redirects[int(q["id"][0])]})
        if u.path == "/mod/url/view.php":
            return self.send(303, headers={"Location": "https://video.example.org/playlist"})
        if u.path == "/mod/folder/view.php":
            return self.send(200, (f'<a href="{base}/pluginfile.php/12/mod_folder/content/2/Blatt03.pdf?forcedownload=1">a</a>'
                                   f'<a href="{base}/pluginfile.php/12/mod_folder/content/2/Loesungen/L03.pdf?forcedownload=1&amp;x=1">b</a>').encode())
        if u.path == "/mod/assign/view.php":
            return self.send(200, (f'<a href="{base}/pluginfile.php/40/mod_assign/introattachment/0/blatt07.pdf?forcedownload=1">B</a>'
                                   f'<a href="{base}/pluginfile.php/40/assignsubmission_file/submission_files/9/meine_abgabe.pdf">A</a>').encode())
        if u.path == "/course/view.php":
            return self.send(200, (f'<img src="{base}/pluginfile.php/13/course/section/77/bild.png">'
                                   f'<a href="{base}/pluginfile.php/13/course/section/77/Literaturliste.pdf">L</a>').encode())
        if u.path == "/ext/skript/":
            return self.send(200, b'<a href="skript.pdf">S</a> <a href="vl/vl01.pdf">1</a> '
                                  b'<a href="https://anderswo.example/x.pdf">x</a> <a href="/logo.png">l</a>')
        p = unquote(u.path)
        if p in Mock.files:
            return self.send(200, Mock.files[p], "application/pdf")
        self.send(404, b"nf")

    def do_POST(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if Mock.guest:
            return self.send(200, json.dumps([{"error": True, "exception": {
                "errorcode": "sitepolicynotagreed", "message": "Datenschutz <a href=x/user/policy.php>"}}]).encode(),
                "application/json")
        if q.get("sesskey") != ["sk1"]:
            return self.send(200, json.dumps({"error": "x", "errorcode": "invalidsesskey"}).encode(), "application/json")
        meth, args = body[0]["methodname"], body[0]["args"]
        if meth == "core_course_get_enrolled_courses_by_timeline_classification":
            data = {"courses": Mock.courses, "nextoffset": len(Mock.courses)}
        elif meth == "core_courseformat_get_state":
            data = json.dumps(Mock.states[args["courseid"]])
        else:
            return self.send(200, json.dumps([{"error": True, "exception": {"message": "nope"}}]).encode(),
                             "application/json")
        self.send(200, json.dumps([{"error": False, "data": data}]).encode(), "application/json")


SERVER = {}


@pytest.fixture(scope="session", autouse=True)
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    SERVER["base"] = f"http://127.0.0.1:{srv.server_address[1]}"
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield
    srv.shutdown()


@pytest.fixture()
def fresh(tmp_path, monkeypatch):
    """Leeres App-Verzeichnis + Zielordner für jeden Test."""
    reset_mock()
    app = tmp_path / "app"
    monkeypatch.setattr(m, "APP_DIR", app)
    monkeypatch.setattr(m, "CONFIG_FILE", app / "config.json")
    monkeypatch.setattr(m, "STATE_FILE", app / "state.json")
    monkeypatch.setattr(m, "SESSION_FILE", app / "session.json")
    monkeypatch.setattr(m, "LOCK_FILE", app / ".lock")
    monkeypatch.setattr(m, "cmd_schedule", lambda cfg, on: 0)  # keinen echten Zeitplan anlegen
    app.mkdir()
    return tmp_path / "Uni"


def feed(monkeypatch, answers):
    it = iter(answers)

    def fake_input(prompt=""):
        ans = next(it)
        print(f"{prompt}{ans}")
        return ans
    monkeypatch.setattr("builtins.input", fake_input)
    monkeypatch.setattr(m.getpass, "getpass", lambda prompt="": "geheim")


def files_in(root: Path) -> set:
    return {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}


def write_cfg(uni: Path, **extra):
    cfg = {**m.DEFAULT_CONFIG, "moodle_url": SERVER["base"], "ziel_ordner": str(uni), "pause_sekunden": 0,
           "benachrichtigungen": False,
           "kurse": [{"id": 1, "name": Mock.courses[0]["fullname"], "ordner": "Datenbanksysteme", "externe_seiten": []},
                     {"id": 2, "name": Mock.courses[1]["fullname"], "ordner": "Lineare Algebra",
                      "externe_seiten": [SERVER["base"] + "/ext/skript/"]}], **extra}
    m.save_json(m.CONFIG_FILE, cfg)
    return cfg


def run(*argv):
    return m.main(list(argv))


# ------------------------------------------------------------------ Unit-Tests

def test_folder_name_suggestion():
    assert m.suggest_folder_name("Analysis (Informatik+Statistik) (WiSe 2026/27) (Peter Philip)") == "Analysis"
    assert m.suggest_folder_name("Datenbanksysteme WiSe 2026/27") == "Datenbanksysteme"
    assert m.suggest_folder_name("Marketing Analytics ST 2026") == "Marketing Analytics"
    assert m.suggest_folder_name("Lineare Algebra für Informatiker (WS 26/27)") == "Lineare Algebra für Informatiker"


def test_classify_priorities():
    cfg = dict(m.DEFAULT_CONFIG)
    assert m.classify(["praesenz03loesung.pdf"], cfg) == "Präsenz"
    assert m.classify(["Kapitel 2_mit Lösungen.pdf"], cfg) == "Übung"
    assert m.classify(["Zettel01.pdf"], cfg) == "Übung"
    assert m.classify(["04-Symbolisch.pdf", "", "", "Vorlesungsfolien", "Woche 3", "FVS"], cfg) == "Vorlesung"
    assert m.classify(["BR_VL5_upload.pdf"], cfg) == "Vorlesung"
    assert m.classify(["Literaturliste.pdf", "Datenbanksysteme"], cfg) == "Sonstiges"


def test_parse_selection():
    assert m.parse_selection("1,3, 5-7", 10) == [0, 2, 4, 5, 6]
    assert m.parse_selection("0, 11, x, 2", 10) == [1]


def test_semester_detection():
    assert m.semester_from_name("Analysis (WiSe 2026/27)") == ("W", 2026)
    assert m.semester_from_name("Marketing Analytics ST26") == ("S", 2026)
    assert m.current_semester(dt.date(2026, 12, 15)) == ("W", 2026)
    assert m.current_semester(dt.date(2027, 2, 1)) == ("W", 2026)
    assert m.current_semester(dt.date(2027, 5, 1)) == ("S", 2027)
    assert m.course_semester({"fullname": "X", "startdate": ts(2026, 10, 13)}) == ("W", 2026)


# ------------------------------------------------------------------ Ende-zu-Ende

def test_setup_wizard_selects_courses_and_creates_folders(fresh, monkeypatch, capsys):
    uni = fresh
    (uni / "Datenbanksysteme" / "Vorlesung").mkdir(parents=True)
    (uni / "Datenbanksysteme" / "Vorlesung" / "selbst-geladen.pdf").write_bytes(b"%PDF folien01")
    feed(monkeypatch, [
        str(len(m.PRESETS) + 1),       # andere Moodle-Instanz
        SERVER["base"],                # Adresse
        "",                            # Login-Adresse: Standard
        str(uni),                      # Zielordner
        "",                            # kein Auto-Login
        "1,2",                         # Kurse (nur aktuelles Semester wird angezeigt)
        "",                            # Ordnername Kurs 1: Vorschlag
        "n",                           # keine externe Seite
        "LinAlg",                      # Ordnername Kurs 2: eigener Name
        "j", SERVER["base"] + "/ext/skript/",
        "n",                           # kein Zeitplan
        "n",                           # noch nicht synchronisieren
    ])
    assert run("setup") == 0
    out = capsys.readouterr().out
    assert OLD_NAME not in out, "Kurse aus alten Semestern sollten erst nach 'a' erscheinen"
    cfg = json.loads(m.CONFIG_FILE.read_text())
    assert [(c["id"], c["ordner"]) for c in cfg["kurse"]] == [(1, "Datenbanksysteme"), (2, "LinAlg")]
    assert cfg["kurse"][1]["externe_seiten"] == [SERVER["base"] + "/ext/skript/"]
    for c in ("Datenbanksysteme", "LinAlg"):
        for sub in ("Vorlesung", "Übung", "Präsenz", "Sonstiges"):
            assert (uni / c / sub).is_dir()

    # Probelauf lädt nichts
    m.save_json(m.CONFIG_FILE, {**cfg, "pause_sekunden": 0, "benachrichtigungen": False})
    assert run("test") == 0
    assert files_in(uni) == {"Datenbanksysteme/Vorlesung/selbst-geladen.pdf"}

    assert run() == 0
    assert files_in(uni) == {
        "Datenbanksysteme/Vorlesung/selbst-geladen.pdf",        # = Folien 01.pdf -> nicht doppelt
        "Datenbanksysteme/Präsenz/praesenz01.pdf",
        "Datenbanksysteme/Übung/Blatt03.pdf",
        "Datenbanksysteme/Übung/L03.pdf",
        "Datenbanksysteme/Sonstiges/Info.pdf",
        "Datenbanksysteme/Sonstiges/Literaturliste.pdf",
        "Datenbanksysteme/Moodle-Links.md",
        "LinAlg/Übung/blatt07.pdf",                             # Aufgaben-Anhang, nicht die eigene Abgabe
        "LinAlg/Vorlesung/skript.pdf",
        "LinAlg/Vorlesung/vl01.pdf",
    }
    assert "video.example.org" in (uni / "Datenbanksysteme/Moodle-Links.md").read_text()


def test_course_selection_can_show_old_semesters(fresh, monkeypatch):
    write_cfg(fresh, kurse=[])
    feed(monkeypatch, ["a", "3", "", "n"])
    m.configure(m.load_config())
    assert run("kurse") == 0
    cfg = json.loads(m.CONFIG_FILE.read_text())
    assert [c["id"] for c in cfg["kurse"]] == [3]
    assert cfg["kurse"][0]["ordner"] == "Datenbanksysteme"


def test_sync_is_incremental_and_protects_your_files(fresh):
    uni = fresh
    write_cfg(uni)
    assert run() == 0
    first = files_in(uni)
    assert run() == 0
    assert files_in(uni) == first, "zweiter Lauf darf nichts ändern"

    # Moodle: neue Version einer Datei, deine Kopie hat Notizen -> neue kommt daneben
    (uni / "Datenbanksysteme/Präsenz/praesenz01.pdf").write_bytes(b"%PDF praesenz01 + MEINE NOTIZEN")
    Mock.files["/pluginfile.php/11/mod_resource/content/2/praesenz01.pdf"] = b"%PDF praesenz01 v2"
    Mock.redirects[502] = "/pluginfile.php/11/mod_resource/content/2/praesenz01.pdf"
    assert run("sync", "--voll") == 0
    assert (uni / "Datenbanksysteme/Präsenz/praesenz01.pdf").read_bytes().endswith(b"MEINE NOTIZEN")
    assert (uni / f"Datenbanksysteme/Präsenz/praesenz01 (aktualisiert {dt.date.today()}).pdf").exists()

    # Moodle: neue Version einer unveränderten Datei -> wird ersetzt
    Mock.files["/pluginfile.php/14/mod_resource/content/2/Info.pdf"] = b"%PDF info v2"
    Mock.redirects[505] = "/pluginfile.php/14/mod_resource/content/2/Info.pdf"
    assert run("sync", "--voll") == 0
    assert (uni / "Datenbanksysteme/Sonstiges/Info.pdf").read_bytes() == b"%PDF info v2"
    assert not list((uni / "Datenbanksysteme/Sonstiges").glob("Info (aktualisiert*"))

    # Externe Seite: wachsendes Skript ersetzt unveränderte Kopie
    Mock.files["/ext/skript/skript.pdf"] = b"%PDF skript v2 laenger"
    assert run() == 0
    assert (uni / "Lineare Algebra/Vorlesung/skript.pdf").read_bytes() == b"%PDF skript v2 laenger"

    # versteckte Aktivitäten und alte Kurse werden nie geladen
    assert not any(f.endswith("/alt.pdf") for f in files_in(uni))


def test_unenrolled_course_is_skipped(fresh, capsys):
    write_cfg(fresh)
    Mock.courses = [c for c in Mock.courses if c["id"] != 2]
    assert run() == 0
    assert "nicht (mehr) in diesem Kurs eingeschrieben" in capsys.readouterr().out
    assert not (fresh / "Lineare Algebra").exists()


def test_guest_session_is_not_treated_as_login(fresh):
    write_cfg(fresh)
    m.configure(m.load_config())
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        page = b.new_page()
        Mock.guest = True
        assert m.check_logged_in(page) is None
        Mock.guest = False
        assert m.check_logged_in(page) == "sk1"
        b.close()


def test_login_window_detects_completed_login(fresh):
    """Regression: Das Warten auf den Login darf nicht mit time.sleep blockieren."""
    cfg = write_cfg(fresh, login_fenster_warten_minuten=0.5)
    m.configure(cfg)
    Mock.login_delay_ms = 2500
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        assert m.interactive_login(p, cfg) is True
    assert m.SESSION_FILE.exists()
