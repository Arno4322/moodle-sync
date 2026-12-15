#!/usr/bin/env python3
"""
MoodleSync – lädt das Material deiner Moodle-Kurse automatisch herunter und sortiert es in
Ordner ein:   <Zielordner>/<Kurs>/{Vorlesung, Übung, Präsenz, Sonstiges}

Funktioniert auch, wenn die offizielle Moodle-API (Webservices / Moodle-App) an deiner Uni
abgeschaltet ist: MoodleSync nutzt eine ganz normale Browser-Sitzung (inkl. SSO/Shibboleth)
und Moodles interne AJAX-Schnittstelle, die auch die Seite „Meine Kurse“ verwendet.

Befehle:
  python moodlesync.py setup          # Einrichtung: Moodle wählen, einloggen, Kurse aussuchen
  python moodlesync.py                # synchronisieren
  python moodlesync.py kurse          # Kursauswahl ändern
  python moodlesync.py liste          # alle eingeschriebenen Kurse anzeigen
  python moodlesync.py test           # Probelauf: zeigt, was wohin käme, lädt nichts
  python moodlesync.py login          # Login-Fenster erzwingen
  python moodlesync.py zeitplan an|aus   # automatische Synchronisation ein-/ausschalten

https://github.com/<dein-github-name>/moodle-sync  ·  MIT-Lizenz  ·  inoffizielles Projekt
"""
from __future__ import annotations

import argparse
import datetime as dt
import getpass
import html
import json
import os
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse

__version__ = "1.0.0"

APP_NAME = "MoodleSync"
APP_DIR = Path(os.environ.get("MOODLESYNC_HOME", Path.home() / ".moodlesync"))
CONFIG_FILE = APP_DIR / "config.json"
STATE_FILE = APP_DIR / "state.json"
SESSION_FILE = APP_DIR / "session.json"
LOCK_FILE = APP_DIR / ".lock"
LOG_FILE = APP_DIR / "sync.log"
KEYRING_SERVICE = "moodlesync"
SCHEDULE_LABEL = "io.github.moodlesync"

# Voreinstellungen für bekannte Moodle-Instanzen. Weitere gern per Pull Request ergänzen!
PRESETS = {
    "LMU München (moodle.lmu.de)": {
        "moodle_url": "https://moodle.lmu.de",
        "login_url": "https://moodle.lmu.de/Shibboleth.sso/Login?entityID=https%3A%2F%2Flmuidp.lrz.de"
                     "%2Fidp%2Fshibboleth&target=https%3A%2F%2Fmoodle.lmu.de%2Fauth%2Fshibboleth%2Findex.php",
        "benutzername_hinweis": "LMU-Kennung mit @campus.lmu.de",
    },
}

DEFAULT_CONFIG = {
    "moodle_url": "",
    "login_url": "",                 # leer = <moodle_url>/login/index.php
    "ziel_ordner": str(Path.home() / "Uni"),
    # Ausgewählte Kurse: {"id": 123, "name": "<Moodle-Kursname>", "ordner": "Analysis", "externe_seiten": []}
    "kurse": [],
    # Unterordner pro Kurs. Reihenfolge = Priorität, wenn mehrere passen (Präsenz vor Übung vor Vorlesung).
    # Stichwörter sind reguläre Ausdrücke (Groß/klein egal). Geprüft wird vom Dateinamen über den
    # Namen der Aktivität, den Ordner und den Abschnitt bis zum Kursnamen.
    "kategorien": [
        {"ordner": "Präsenz", "stichwoerter": r"präsenz|praesenz|presence|in[- ]?class"},
        {"ordner": "Übung", "stichwoerter": r"übung|uebung|ubung|exercise|tutor|blatt|zettel|aufgabe|"
                                            r"lösung|loesung|solution|hausaufgabe|homework|sheet|"
                                            r"assignment|klausur|exam|quiz"},
        {"ordner": "Vorlesung", "stichwoerter": r"vorlesung|folie|slides|lecture|skript|script|kapitel|"
                                                r"chapter|handout|(?<![a-z])vl(?![a-z])|organisator"},
    ],
    "standard_ordner": "Sonstiges",   # wenn kein Stichwort passt
    "benutzername": "",               # für Auto-Login (Passwort liegt im System-Schlüsselbund)
    "zeitplan_uhrzeiten": ["08:00", "13:00", "19:00"],
    "pause_sekunden": 0.4,            # Pause zwischen Anfragen, um den Server zu schonen
    "neu_pruefen_nach_stunden": 20,
    "login_fenster_warten_minuten": 10,
    "max_dateigroesse_mb": 500,
    "benachrichtigungen": True,
}

FILE_EXT = {
    "pdf", "zip", "rar", "7z", "tar", "gz", "ppt", "pptx", "key", "doc", "docx", "odt", "odp",
    "ods", "xls", "xlsx", "csv", "txt", "md", "tex", "ipynb", "py", "java", "c", "h", "cpp",
    "hs", "r", "sql", "json", "xml", "mp4", "mp3", "m4a", "pages", "numbers", "dfy", "smt2",
}

# Werden von configure() gesetzt
BASE = ""
LOGIN_URL = ""
PLUGINFILE_RE = re.compile(r"$^")


class SessionExpired(Exception):
    pass


class MoodleError(Exception):
    pass


class NoDiskAccess(Exception):
    pass


# ================================================================ Hilfsfunktionen

def log(msg: str) -> None:
    print(f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def sanitize(name: str, maxlen: int = 120) -> str:
    """Macht aus beliebigem Text einen sicheren Datei-/Ordnernamen."""
    name = unicodedata.normalize("NFC", html.unescape(name or ""))
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", name)
    name = re.sub(r"\s+", " ", name).strip().strip(".").strip()
    if len(name) > maxlen:
        stem, dot, ext = name.rpartition(".")
        if dot and 0 < len(ext) <= 8:
            name = stem[: maxlen - len(ext) - 1].rstrip() + "." + ext
        else:
            name = name[:maxlen].rstrip()
    return name or "_"


def suggest_folder_name(course_name: str) -> str:
    """'Analysis (Informatik+Statistik) (WiSe 2026/27) (Peter Philip)' -> 'Analysis'"""
    n = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", course_name)
    n = re.sub(r"(?i)(?<![a-z])(wise|ws|wintersemester|sose|ss|sommersemester|st|wt)\s*[-_ ]?"
               r"(?:20)?\d{2}(?:\s*/\s*(?:20)?\d{2})?(?!\d)", " ", n)
    n = re.sub(r"\s+", " ", n).strip(" -–,:")
    return sanitize(n or course_name, 80)


def file_key(url: str) -> str:
    p = urlparse(html.unescape(url))
    return p.path.replace("/webservice/pluginfile.php", "/pluginfile.php")


def pluginfile_parts(url: str) -> list[str]:
    path = urlparse(html.unescape(url)).path
    after = path.split("pluginfile.php/", 1)[1]
    return [unquote(x) for x in after.split("/")]


def filename_from_url(url: str) -> str:
    return sanitize(pluginfile_parts(url)[-1])


def file_ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def folder_subpath(url: str) -> list[str]:
    """Unterordner innerhalb einer Ordner-Aktivität: <ctx>/mod_folder/content/<rev>/<sub...>/<file>"""
    parts = pluginfile_parts(url)
    try:
        i = parts.index("content")
        return [p for p in parts[i + 2:-1] if p]
    except ValueError:
        return []


def notify(title: str, msg: str, cfg: dict) -> None:
    if not cfg.get("benachrichtigungen", True):
        return
    try:
        if sys.platform == "darwin":
            t, m = title.replace('"', "'"), msg.replace('"', "'")[:240]
            subprocess.run(["osascript", "-e", f'display notification "{m}" with title "{t}"'],
                           check=False, capture_output=True, timeout=10)
        elif sys.platform.startswith("linux") and shutil.which("notify-send"):
            subprocess.run(["notify-send", title, msg[:240]], check=False, capture_output=True, timeout=10)
    except Exception:
        pass


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text("utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), "utf-8")
    tmp.replace(path)
    if path in (CONFIG_FILE, STATE_FILE):
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass


def load_config() -> dict:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_json(CONFIG_FILE, {})
    return {**DEFAULT_CONFIG, **cfg}


def configure(cfg: dict) -> None:
    global BASE, LOGIN_URL, PLUGINFILE_RE
    BASE = (os.environ.get("MOODLESYNC_BASE") or cfg.get("moodle_url") or "").rstrip("/")
    LOGIN_URL = cfg.get("login_url") or (BASE + "/login/index.php")
    PLUGINFILE_RE = re.compile(re.escape(BASE) + r"/(?:webservice/)?pluginfile\.php/[^\"'<>\s)]+")


def get_password(cfg: dict) -> str | None:
    user = (cfg.get("benutzername") or "").strip()
    if not user:
        return None
    try:
        import keyring
        return keyring.get_password(KEYRING_SERVICE, f"{urlparse(BASE).netloc}:{user}")
    except Exception:
        return None


def set_password(cfg: dict, password: str) -> bool:
    try:
        import keyring
        keyring.set_password(KEYRING_SERVICE, f"{urlparse(BASE).netloc}:{cfg['benutzername']}", password)
        return True
    except Exception as e:
        print(f"  ⚠︎ Passwort konnte nicht im Schlüsselbund gespeichert werden ({e}).")
        return False


def delete_password(cfg: dict) -> None:
    try:
        import keyring
        keyring.delete_password(KEYRING_SERVICE, f"{urlparse(BASE).netloc}:{cfg['benutzername']}")
    except Exception:
        pass


def unique_path(path: Path) -> Path:
    """Freier Pfad – vorhandene Dateien (evtl. mit deinen Notizen) werden nie überschrieben."""
    if not path.exists():
        return path
    stamp = dt.date.today().isoformat()
    cand = path.with_name(f"{path.stem} (aktualisiert {stamp}){path.suffix}")
    i = 2
    while cand.exists():
        cand = path.with_name(f"{path.stem} (aktualisiert {stamp} {i}){path.suffix}")
        i += 1
    return cand


# ================================================================ Semester & Einordnung

def current_semester(today: dt.date | None = None) -> tuple[str, int]:
    """('W', 2026) = WiSe 2026/27, ('S', 2027) = SoSe 2027."""
    today = today or dt.date.today()
    if today.month >= 10:
        return ("W", today.year)
    if today.month <= 3:
        return ("W", today.year - 1)
    return ("S", today.year)


def semester_label(sem: tuple[str, int]) -> str:
    kind, y = sem
    return f"WiSe {y}/{str(y + 1)[2:]}" if kind == "W" else f"SoSe {y}"


def semester_from_name(name: str) -> tuple[str, int] | None:
    m = re.search(r"(?<![a-z])(wise|ws|wintersemester|winter\s*term|wt)\s*[-_ ]?(?:20)?(\d{2})(?!\d)", name, re.I)
    if m:
        return ("W", 2000 + int(m.group(2)))
    m = re.search(r"(?<![a-z])(sose|ss|sommersemester|summer\s*term|st)\s*[-_ ]?(?:20)?(\d{2})(?!\d)", name, re.I)
    if m:
        return ("S", 2000 + int(m.group(2)))
    return None


def semester_window(sem: tuple[str, int]) -> tuple[dt.date, dt.date]:
    kind, y = sem
    if kind == "W":
        return dt.date(y, 8, 1), dt.date(y + 1, 3, 31)
    return dt.date(y, 2, 15), dt.date(y, 9, 30)


def course_semester(course: dict) -> tuple[str, int] | None:
    named = semester_from_name(course.get("fullname", "") + " " + course.get("shortname", ""))
    if named:
        return named
    start = course.get("startdate") or 0
    if not start:
        return None
    d = dt.date.fromtimestamp(start)
    for sem in (("W", d.year), ("S", d.year), ("W", d.year - 1)):
        lo, hi = semester_window(sem)
        if lo <= d <= hi:
            return sem
    return None


def classify(texts: list[str], cfg: dict) -> str:
    """Wählt den Unterordner: der erste Text (vom spezifischsten zum allgemeinsten), in dem ein
    Stichwort vorkommt, entscheidet. Passen mehrere Kategorien, gewinnt die zuerst konfigurierte."""
    cats = [(c["ordner"], re.compile(c["stichwoerter"], re.I)) for c in cfg["kategorien"]]
    for t in texts:
        if not t:
            continue
        for ordner, rx in cats:
            if rx.search(t):
                return ordner
    return cfg.get("standard_ordner") or "Sonstiges"


def category_folders(cfg: dict) -> list[str]:
    return [c["ordner"] for c in cfg["kategorien"]] + [cfg.get("standard_ordner") or "Sonstiges"]


# ================================================================ Lock

def acquire_lock() -> bool:
    try:
        fd = os.open(LOCK_FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        try:
            pid = int(LOCK_FILE.read_text().strip())
            if sys.platform == "win32":
                return False
            os.kill(pid, 0)
            return False
        except (ValueError, ProcessLookupError, PermissionError, OSError):
            LOCK_FILE.unlink(missing_ok=True)
            return acquire_lock()


def release_lock() -> None:
    LOCK_FILE.unlink(missing_ok=True)


# ================================================================ Login / Sitzung

def _on_moodle(url: str) -> bool:
    return (url.startswith(BASE) and "Shibboleth.sso" not in url and "/login/" not in url
            and "/auth/" not in url)


def _needs_policy(url: str) -> bool:
    return "policy" in url  # /user/policy.php oder /admin/tool/policy/...


def real_user_sesskey(page) -> str | None:
    """Echter Login (kein Gast)? Wird direkt bei Moodle geprüft: Nur eingeloggte Nutzer
    bekommen ihre Kursliste, Gäste bekommen einen Fehler."""
    try:
        sk = page.evaluate("() => (window.M && M.cfg && M.cfg.sesskey) || null")
        if not sk:
            return None
        ajax(page, sk, "core_course_get_enrolled_courses_by_timeline_classification",
             {"offset": 0, "limit": 1, "classification": "all", "sort": "fullname"})
        return sk
    except Exception:
        return None


def check_logged_in(page) -> str | None:
    try:
        page.goto(BASE + "/my/", wait_until="domcontentloaded", timeout=45000)
    except Exception as e:
        raise MoodleError(f"Moodle nicht erreichbar: {e}")
    if not _on_moodle(page.url) or _needs_policy(page.url):
        return None
    return real_user_sesskey(page)


def try_auto_login(page, cfg: dict) -> bool:
    """Füllt ein Login-Formular (Moodle oder SSO/Shibboleth) mit Benutzername + Passwort aus dem
    Schlüsselbund aus. Bei 2FA, falschem Passwort o. ä. -> False (dann Login-Fenster)."""
    user = (cfg.get("benutzername") or "").strip()
    pw = get_password(cfg)
    try:
        page.goto(LOGIN_URL, wait_until="load", timeout=45000)
    except Exception:
        return False
    filled = False
    for _ in range(6):
        try:
            page.wait_for_load_state("load", timeout=20000)
        except Exception:
            pass
        if _on_moodle(page.url):
            return True
        pw_field = page.locator('input[type="password"]')
        if pw_field.count() > 0:
            if filled or not pw:
                return False
            page.locator('input[name="j_username"], input#username, input[name="username"], '
                         'input[type="email"], input[name="user"]').first.fill(user)
            pw_field.first.fill(pw)
            page.locator('button[name="_eventId_proceed"], button[type="submit"], input[type="submit"], '
                         '#loginbtn').first.click()
            filled = True
            continue
        proceed = page.locator('[name="_eventId_proceed"]')
        if proceed.count() > 0:  # Zustimmung zur Datenweitergabe (meist nur beim ersten Mal)
            proceed.first.click()
            continue
        try:
            page.wait_for_url(re.compile("^" + re.escape(BASE) + r"/(?!Shibboleth|login|auth)"), timeout=8000)
        except Exception:
            return False
    return False


def _save_session(ctx) -> None:
    ctx.storage_state(path=str(SESSION_FILE))
    try:
        os.chmod(SESSION_FILE, 0o600)
    except OSError:
        pass


def interactive_login(pw_mod, cfg: dict) -> bool:
    log("Öffne Login-Fenster – bitte dort bei Moodle einloggen "
        "(und falls Moodle danach fragt, die Datenschutzinformation bestätigen).")
    notify(APP_NAME, "Bitte im geöffneten Fenster bei Moodle einloggen.", cfg)
    try:
        browser = pw_mod.chromium.launch(headless=False)
    except Exception as e:
        log(f"Login-Fenster kann nicht geöffnet werden ({e}).")
        return False
    ctx = browser.new_context()
    page = ctx.new_page()
    try:
        page.goto(LOGIN_URL)
    except Exception:
        pass
    deadline = time.time() + 60 * float(cfg.get("login_fenster_warten_minuten", 10))
    ok = False
    last_report = 0.0
    try:
        while time.time() < deadline and not page.is_closed():
            url = page.url
            if _on_moodle(url) and not _needs_policy(url):
                try:
                    page.wait_for_load_state("domcontentloaded", timeout=10000)
                    if real_user_sesskey(page):
                        ok = True
                        break
                except Exception:
                    pass
            if time.time() - last_report > 20:
                last_report = time.time()
                log(f"  … warte auf Login (aktuelle Seite: {url.split('?')[0]})")
            # wait_for_timeout statt time.sleep: nur so bekommt Playwright Navigationen mit
            try:
                page.wait_for_timeout(2000)
            except Exception:
                break
        if ok:
            _save_session(ctx)
            log("Login erfolgreich, Sitzung gespeichert.")
    finally:
        browser.close()
    return ok


def open_session(pw_mod, cfg: dict, force_login: bool = False):
    if not force_login:
        browser = pw_mod.chromium.launch(headless=True)
        ctx = browser.new_context(storage_state=str(SESSION_FILE) if SESSION_FILE.exists() else None)
        page = ctx.new_page()
        sk = check_logged_in(page)
        if not sk and try_auto_login(page, cfg):
            sk = check_logged_in(page)
        if sk:
            _save_session(ctx)
            return browser, ctx, page, sk
        browser.close()
    if not interactive_login(pw_mod, cfg):
        raise SessionExpired("Login nicht abgeschlossen.")
    browser = pw_mod.chromium.launch(headless=True)
    ctx = browser.new_context(storage_state=str(SESSION_FILE))
    page = ctx.new_page()
    sk = check_logged_in(page)
    if not sk:
        browser.close()
        raise SessionExpired("Sitzung nach Login ungültig.")
    return browser, ctx, page, sk


# ================================================================ Moodle-Abfragen

LOGIN_CODES = ("servicerequireslogin", "invalidsesskey", "requireloginerror", "sitepolicynotagreed")


def ajax(page, sesskey: str, method: str, args: dict):
    res = page.evaluate(
        """async ([sk, method, args]) => {
            const r = await fetch(M.cfg.wwwroot + '/lib/ajax/service.php?sesskey=' + sk + '&info=' + method, {
                method: 'POST', credentials: 'same-origin',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify([{index: 0, methodname: method, args: args}])
            });
            return await r.json();
        }""",
        [sesskey, method, args],
    )
    if isinstance(res, dict):
        if res.get("errorcode") in LOGIN_CODES:
            raise SessionExpired(res["errorcode"])
        raise MoodleError(f"{method}: {res.get('error') or res}")
    first = res[0]
    if first.get("error"):
        exc = first.get("exception") or {}
        if exc.get("errorcode") in LOGIN_CODES or "policy.php" in str(exc.get("message", "")):
            raise SessionExpired(exc.get("errorcode") or "Datenschutzinformation nicht bestätigt")
        raise MoodleError(f"{method}: {exc.get('message') or exc}")
    return first["data"]


def get_courses(page, sesskey: str) -> list[dict]:
    data = ajax(page, sesskey, "core_course_get_enrolled_courses_by_timeline_classification",
                {"offset": 0, "limit": 0, "classification": "all", "sort": "fullname"})
    return data.get("courses", [])


def items_from_state(page, sesskey: str, course_id: int) -> list[dict]:
    raw = ajax(page, sesskey, "core_courseformat_get_state", {"courseid": course_id})
    state = json.loads(raw) if isinstance(raw, str) else raw
    sections = {}
    for s in state.get("section", []):
        num = int(s.get("number", s.get("section", 0)) or 0)
        sections[str(s["id"])] = (num, s.get("title") or s.get("name") or f"Abschnitt {num}")
    items = []
    for cm in state.get("cm", []):
        if cm.get("uservisible") is False:
            continue
        url = cm.get("url") or ""
        module = cm.get("module") or cm.get("modname") or ""
        if not module:
            m = re.search(r"/mod/(\w+)/", url)
            module = m.group(1) if m else ""
        num, title = sections.get(str(cm.get("sectionid")), (int(cm.get("sectionnumber") or 0), ""))
        items.append({"id": int(cm["id"]), "module": module, "name": cm.get("name", ""),
                      "section": num, "sectiontitle": title})
    return items


def items_from_html(page, course_id: int) -> list[dict]:
    """Fallback für ältere Moodle-Versionen: Kursseite im Browser auslesen."""
    page.goto(f"{BASE}/course/view.php?id={course_id}", wait_until="domcontentloaded", timeout=60000)
    found = page.evaluate(r"""() => {
        const out = [];
        const secs = document.querySelectorAll('li.section, li[data-for="section"]');
        const scan = (root, i, title) => {
            root.querySelectorAll('a[href*="/mod/"][href*="view.php?id="]').forEach(a => {
                const m = a.href.match(/\/mod\/(\w+)\/view\.php\?id=(\d+)/);
                if (!m) return;
                const el = (a.querySelector('.instancename') || a).cloneNode(true);
                el.querySelectorAll('.accesshide').forEach(x => x.remove());
                out.push({id: +m[2], module: m[1], name: el.textContent.trim(), section: i, sectiontitle: title});
            });
        };
        if (secs.length) {
            secs.forEach((s, i) => {
                const t = s.querySelector('.sectionname, [data-for="section_title"], h3');
                scan(s, i, t ? t.textContent.trim() : '');
            });
        } else { scan(document, 0, ''); }
        return out;
    }""")
    seen, items = set(), []
    for it in found:
        if it["id"] not in seen:
            seen.add(it["id"])
            items.append(it)
    return items


def _check_page(r) -> None:
    if not _on_moodle(r.url) and (r.url.startswith(BASE) or "text/html" in r.headers.get("content-type", "")):
        raise SessionExpired("Login-Seite statt Inhalt")


def resolve_redirect(req, url: str) -> str | None:
    r = req.get(url, max_redirects=0, timeout=60000)
    loc = r.headers.get("location")
    if loc and ("/login/" in loc or "Shibboleth.sso" in loc):
        raise SessionExpired("Weiterleitung zum Login")
    return loc


def _pluginfiles(text: str, accept) -> list[str]:
    urls, seen = [], set()
    for u in PLUGINFILE_RE.findall(text):
        u = html.unescape(u)
        if accept(u) and file_key(u) not in seen:
            seen.add(file_key(u))
            urls.append(u)
    return urls


def resolve_resource(req, cmid: int) -> list[str]:
    loc = resolve_redirect(req, f"{BASE}/mod/resource/view.php?id={cmid}&redirect=1")
    if loc and "pluginfile.php" in loc:
        return [loc]
    r = req.get(f"{BASE}/mod/resource/view.php?id={cmid}", timeout=60000)
    _check_page(r)
    return _pluginfiles(r.text(), lambda u: "/mod_resource/content/" in u)[:1]


def resolve_folder(req, cmid: int) -> list[str]:
    r = req.get(f"{BASE}/mod/folder/view.php?id={cmid}", timeout=60000)
    _check_page(r)
    return _pluginfiles(r.text(), lambda u: "/mod_folder/content/" in u)


def resolve_intro_files(req, mod: str, cmid: int) -> list[str]:
    """Dateien in der Beschreibung einer Aufgabe/Textseite (z. B. Übungsblatt als Anhang).
    Eigene Abgaben und Bewertungen werden bewusst NICHT geladen."""
    r = req.get(f"{BASE}/mod/{mod}/view.php?id={cmid}", timeout=60000)
    _check_page(r)

    def accept(u):
        parts = pluginfile_parts(u)
        return (len(parts) >= 3 and parts[1] == f"mod_{mod}" and parts[2] in ("intro", "introattachment", "content")
                and file_ext(parts[-1]) in FILE_EXT)
    return _pluginfiles(r.text(), accept)


def extra_files(req, course_id: int) -> list[str]:
    """Dateien, die direkt in Textfeldern/Labels der Kursseite verlinkt sind."""
    r = req.get(f"{BASE}/course/view.php?id={course_id}", timeout=60000)
    _check_page(r)

    def accept(u):
        if any(x in u for x in ("/mod_resource/", "/mod_folder/", "/overviewfiles/", "/theme_", "/user/icon")):
            return False
        return file_ext(pluginfile_parts(u)[-1]) in FILE_EXT
    return _pluginfiles(r.text(), accept)


def external_files(req, page_url: str) -> list[str]:
    """Alle Dateien (PDF usw.), die auf einer externen Seite verlinkt sind (nur gleicher Server)."""
    r = req.get(page_url, timeout=60000)
    if not r.ok:
        raise MoodleError(f"HTTP {r.status}")
    host = urlparse(page_url).netloc
    urls, seen = [], set()
    for href in re.findall(r"""href\s*=\s*["']([^"']+)["']""", r.text(), re.I):
        u = urljoin(page_url, html.unescape(href)).split("#")[0]
        p = urlparse(u)
        if p.netloc == host and file_ext(unquote(p.path.rsplit("/", 1)[-1])) in FILE_EXT and u not in seen:
            seen.add(u)
            urls.append(u)
    return urls


# ================================================================ Ablage

class FolderIndex:
    """Alle Dateien im Kursordner (nach Größe), um Duplikate zu erkennen – auch wenn du Dateien
    selbst heruntergeladen oder umbenannt hast."""

    def __init__(self, course_dir: Path):
        self.by_size: dict[int, list[Path]] = {}
        if course_dir.is_dir():
            for f in course_dir.rglob("*"):
                if f.is_file() and not f.name.startswith(".") and not f.name.endswith(".part"):
                    self.add(f)

    def add(self, f: Path) -> None:
        try:
            self.by_size.setdefault(f.stat().st_size, []).append(f)
        except OSError:
            pass

    def find_same(self, body: bytes) -> Path | None:
        for f in self.by_size.get(len(body), []):
            try:
                if f.read_bytes() == body:
                    return f
            except OSError:
                continue
        return None


def _known_paths(state: dict) -> set:
    return {v.get("lokal") for v in state["files"].values()}


def _own_unchanged(target: Path, state: dict) -> bool:
    """True, wenn die Datei von MoodleSync stammt und seitdem nicht verändert wurde (z. B. keine
    Notizen) – dann darf eine neue Version sie ersetzen."""
    for v in state["files"].values():
        if v.get("lokal") == str(target) and not v.get("schon_vorhanden") and not v.get("ersetzt"):
            try:
                st = target.stat()
            except OSError:
                return False
            if st.st_size != v.get("groesse"):
                return False
            return "mtime" not in v or abs(st.st_mtime - v["mtime"]) < 2
    return False


def save_body(body: bytes, target: Path, key: str, state: dict, index: FolderIndex, extra: dict | None = None):
    same = index.find_same(body)
    if same:
        state["files"][key] = {"lokal": str(same), "groesse": len(body), "schon_vorhanden": True, **(extra or {})}
        return None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        dest = target if (not target.exists() or _own_unchanged(target, state)) else unique_path(target)
        tmp = dest.with_name(dest.name + ".part")
        tmp.write_bytes(body)
        tmp.replace(dest)
    except PermissionError as e:
        raise NoDiskAccess(str(e))
    index.add(dest)
    for k, v in list(state["files"].items()):
        if v.get("lokal") == str(dest) and k != key:
            v["ersetzt"] = True
            v.pop("mtime", None)
    state["files"][key] = {"lokal": str(dest), "groesse": len(body), "mtime": dest.stat().st_mtime,
                           "geladen": dt.datetime.now().isoformat(), **(extra or {})}
    return dest


def download(req, url: str, target: Path, state: dict, cfg: dict, index: FolderIndex) -> Path | None:
    key = file_key(url)
    if key in state["files"]:
        return None
    # Gleichnamige Datei liegt schon da (z. B. selbst geladen, evtl. mit Notizen) -> nicht doppelt laden
    if target.exists() and str(target) not in _known_paths(state):
        state["files"][key] = {"lokal": str(target), "schon_vorhanden": True}
        return None
    r = req.get(url, timeout=300000)
    if "text/html" in r.headers.get("content-type", ""):
        _check_page(r)  # HTML statt Datei: evtl. Login-Seite
    if not r.ok:
        log(f"  ! HTTP {r.status} für {target.name}")
        return None
    body = r.body()
    if len(body) > cfg.get("max_dateigroesse_mb", 500) * 1024 * 1024:
        log(f"  ! übersprungen (zu groß): {target.name}")
        return None
    return save_body(body, target, key, state, index)


def download_external(req, url: str, target: Path, state: dict, cfg: dict, index: FolderIndex) -> Path | None:
    """Externe Datei: wird bei jeder Änderung auf dem Server neu geladen (z. B. ein wachsendes Skript)."""
    key = "ext:" + url
    h = req.head(url, timeout=60000)
    sig = h.headers.get("etag") or (h.headers.get("last-modified", "") + "|" + h.headers.get("content-length", ""))
    old = state["files"].get(key)
    if old and sig.strip("|") and old.get("sig") == sig:
        return None
    if not old and target.exists() and str(target) not in _known_paths(state):
        state["files"][key] = {"lokal": str(target), "schon_vorhanden": True, "sig": sig}
        return None
    r = req.get(url, timeout=300000)
    if not r.ok:
        log(f"  ! HTTP {r.status} für {target.name}")
        return None
    body = r.body()
    if old and target.exists() and target.read_bytes() == body:
        old["sig"] = sig
        return None
    if old:
        state["files"].pop(key, None)
        state["files"][key + "#alt"] = {**old}
    got = save_body(body, target, key, state, index, {"sig": sig})
    state["files"].pop(key + "#alt", None)
    return got


def write_links(course_dir: Path, title: str, links: list) -> None:
    lf = course_dir / "Moodle-Links.md"
    old = lf.read_text("utf-8") if lf.exists() else ""
    add = [f"- [{n}]({u})" + (f" – {s}" if s else "") for s, n, u in links if u not in old]
    if add:
        course_dir.mkdir(parents=True, exist_ok=True)
        head = "" if old else f"# Links aus Moodle – {title}\n\n"
        lf.write_text(old + head + "\n".join(add) + "\n", "utf-8")


# ================================================================ Synchronisation

def sync_course(page, sk, req, course: dict, cfg: dict, state: dict, root: Path, test: bool, full: bool) -> list[Path]:
    pause = float(cfg.get("pause_sekunden", 0.4))
    recheck = float(cfg.get("neu_pruefen_nach_stunden", 20)) * 3600
    now = time.time()
    course_dir = root / course["ordner"]
    index = FolderIndex(course_dir)
    new_files: list[Path] = []

    try:
        items = items_from_state(page, sk, course["id"])
    except SessionExpired:
        raise
    except Exception as e:
        log(f"  (Fallback auf Seitenansicht: {e})")
        items = items_from_html(page, course["id"])

    links, jobs = [], []  # jobs: (url, unterordner, dateiname)
    for it in items:
        mod, cmid = it["module"], it["id"]
        if mod not in ("resource", "folder", "url", "assign", "page"):
            continue
        cached = state["cms"].get(str(cmid))
        if cached and not full and now - cached.get("geprueft", 0) < recheck:
            urls = cached["urls"]
        else:
            time.sleep(pause)
            try:
                if mod == "resource":
                    urls = resolve_resource(req, cmid)
                elif mod == "folder":
                    urls = resolve_folder(req, cmid)
                elif mod in ("assign", "page"):
                    urls = resolve_intro_files(req, mod, cmid)
                else:
                    loc = resolve_redirect(req, f"{BASE}/mod/url/view.php?id={cmid}&redirect=1")
                    urls = [loc] if loc else []
            except SessionExpired:
                raise
            except Exception as e:
                log(f"  ! {it['name']}: {e}")
                continue
            if not test:
                state["cms"][str(cmid)] = {"urls": urls, "geprueft": now}
        if mod == "url":
            links += [(it["sectiontitle"], it["name"], u) for u in urls]
            continue
        for u in urls:
            fname = filename_from_url(u)
            sub = " ".join(folder_subpath(u)) if mod == "folder" else ""
            kat = classify([fname, it["name"] if mod != "folder" else "", sub,
                            it["name"] if mod == "folder" else "", it["sectiontitle"], course["name"]], cfg)
            jobs.append((u, kat, fname))

    try:
        for u in extra_files(req, course["id"]):
            fname = filename_from_url(u)
            jobs.append((u, classify([fname, course["name"]], cfg), fname))
    except SessionExpired:
        raise
    except Exception as e:
        log(f"  (Dateien aus Textfeldern übersprungen: {e})")

    for u, kat, fname in jobs:
        if file_key(u) in state["files"]:
            continue
        if test:
            print(f"    → {course['ordner']}/{kat}/{fname}")
            continue
        time.sleep(pause)
        try:
            got = download(req, u, course_dir / kat / fname, state, cfg, index)
        except (SessionExpired, NoDiskAccess):
            raise
        except Exception as e:
            log(f"  ! Download fehlgeschlagen ({fname}): {e}")
            continue
        if got:
            new_files.append(got)
            log(f"  + {got.relative_to(root)}")

    for seite in course.get("externe_seiten") or []:
        log(f"  ← {seite}")
        try:
            ext_urls = external_files(req, seite)
        except Exception as e:
            log(f"  ! Seite nicht erreichbar: {e}")
            continue
        for u in ext_urls:
            p = urlparse(u)
            fname = sanitize(unquote(p.path.rsplit("/", 1)[-1]))
            folder = unquote(p.path.rsplit("/", 2)[-2]) if p.path.count("/") >= 2 else ""
            kat = classify([fname, folder, course["name"]], cfg)
            if test:
                print(f"    → {course['ordner']}/{kat}/{fname}")
                continue
            time.sleep(pause)
            try:
                got = download_external(req, u, course_dir / kat / fname, state, cfg, index)
            except NoDiskAccess:
                raise
            except Exception as e:
                log(f"  ! Download fehlgeschlagen ({fname}): {e}")
                continue
            if got:
                new_files.append(got)
                log(f"  + {got.relative_to(root)}")

    if links and not test:
        write_links(course_dir, course["ordner"], links)
    return new_files


def cmd_sync(cfg: dict, test: bool = False, full: bool = False, force_login: bool = False) -> int:
    if not cfg.get("kurse"):
        print("Noch keine Kurse ausgewählt. Starte zuerst:  moodlesync setup")
        return 1
    state = load_json(STATE_FILE, {})
    for k in ("files", "cms"):
        state.setdefault(k, {})
    root = Path(os.path.expanduser(cfg["ziel_ordner"]))

    from playwright.sync_api import sync_playwright

    new_files: list[Path] = []
    with sync_playwright() as p:
        browser, ctx, page, sk = open_session(p, cfg, force_login=force_login)
        try:
            enrolled = {c["id"] for c in get_courses(page, sk)}
            for course in cfg["kurse"]:
                if course["id"] not in enrolled:
                    log(f"{course['ordner']}: nicht (mehr) in diesem Kurs eingeschrieben – übersprungen.")
                    continue
                log(f"{course['ordner']}  ←  {course['name']}")
                new_files += sync_course(page, sk, ctx.request, course, cfg, state, root, test, full)
                if not test:
                    save_json(STATE_FILE, state)
            _save_session(ctx)
        finally:
            if not test:
                save_json(STATE_FILE, state)
            browser.close()

    log(f"Fertig. {len(new_files)} neue Datei(en).")
    if new_files:
        names = sorted({f.relative_to(root).parts[0] for f in new_files})
        notify(APP_NAME, f"{len(new_files)} neue Datei(en): " + ", ".join(names), cfg)
    return 0


# ================================================================ Einrichtung

def ask(prompt: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        ans = input(f"{prompt}{suffix}: ").strip()
    except EOFError:
        ans = ""
    return ans or default


def ask_yes(prompt: str, default: bool = True) -> bool:
    ans = ask(prompt + (" (J/n)" if default else " (j/N)")).lower()
    return default if not ans else ans in ("j", "ja", "y", "yes")


def parse_selection(text: str, n: int) -> list[int]:
    """'1,3, 5-7' -> [0, 2, 4, 5, 6]"""
    out = []
    for part in re.split(r"[,\s]+", text.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d+)-(\d+)", part)
        nums = range(int(m.group(1)), int(m.group(2)) + 1) if m else ([int(part)] if part.isdigit() else [])
        for i in nums:
            if 1 <= i <= n and i - 1 not in out:
                out.append(i - 1)
    return out


def fetch_courses_interactive(cfg: dict) -> list[dict]:
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser, ctx, page, sk = open_session(p, cfg)
        try:
            return get_courses(page, sk)
        finally:
            browser.close()


def choose_courses(cfg: dict, courses: list[dict]) -> None:
    sem = current_semester()
    selected_ids = {c["id"] for c in cfg.get("kurse", [])}
    current = [c for c in courses if course_semester(c) == sem]
    others = [c for c in courses if c not in current]
    show_all = not current
    while True:
        shown = (current + others) if show_all else current
        print()
        print(f"Deine Moodle-Kurse ({'alle' if show_all else 'aktuelles Semester: ' + semester_label(sem)}):")
        for i, c in enumerate(shown, 1):
            s = course_semester(c)
            mark = "✓" if c["id"] in selected_ids else " "
            print(f"  {mark} {i:>2}) {c['fullname']}" + (f"   ({semester_label(s)})" if s and s != sem else ""))
        hint = "" if show_all else ", a = alle Kurse inkl. früherer Semester anzeigen"
        default = ",".join(str(i) for i, c in enumerate(shown, 1) if c["id"] in selected_ids)
        ans = ask(f"Welche Kurse? Nummern z. B. 1,3,5-7{hint}", default)
        if ans.lower() == "a" and not show_all:
            show_all = True
            continue
        picks = [shown[i] for i in parse_selection(ans, len(shown))]
        if picks:
            break
        print("Bitte mindestens einen Kurs auswählen.")

    old = {c["id"]: c for c in cfg.get("kurse", [])}
    root = Path(os.path.expanduser(cfg["ziel_ordner"]))
    existing = sorted(d.name for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")) if root.is_dir() else []
    print()
    print("Ordnernamen festlegen (Enter = Vorschlag übernehmen):")
    if existing:
        print("  Vorhandene Ordner in " + str(root) + ": " + ", ".join(existing))
    chosen = []
    for c in picks:
        prev = old.get(c["id"], {})
        name = sanitize(ask(f"  {c['fullname']}\n    Ordner", prev.get("ordner") or suggest_folder_name(c["fullname"])), 80)
        ext = list(prev.get("externe_seiten") or [])
        if ask_yes("    Zusätzliche Webseite mit Material (z. B. Homepage der Vorlesung)?", False):
            url = ask("    URL")
            if url.startswith("http"):
                ext.append(url)
        chosen.append({"id": c["id"], "name": c["fullname"], "ordner": name, "externe_seiten": ext})
    cfg["kurse"] = chosen


def create_folders(cfg: dict) -> None:
    root = Path(os.path.expanduser(cfg["ziel_ordner"]))
    for c in cfg["kurse"]:
        for sub in category_folders(cfg):
            (root / c["ordner"] / sub).mkdir(parents=True, exist_ok=True)


def cmd_setup(cfg: dict) -> int:
    print(f"\n=== {APP_NAME} einrichten ===\n")
    names = list(PRESETS) + ["Andere Moodle-Instanz"]
    current = next((n for n, p in PRESETS.items() if p["moodle_url"] == cfg.get("moodle_url")), None)
    if cfg.get("moodle_url") and not current:
        current = names[-1]
    for i, n in enumerate(names, 1):
        print(f"  {i}) {n}")
    pick = ask("Deine Moodle-Instanz", str(names.index(current) + 1) if current else "1")
    preset = PRESETS.get(names[int(pick) - 1]) if pick.isdigit() and 1 <= int(pick) <= len(names) else None
    hint = ""
    if preset:
        cfg["moodle_url"], cfg["login_url"] = preset["moodle_url"], preset["login_url"]
        hint = preset.get("benutzername_hinweis", "")
    else:
        url = ask("Adresse deines Moodle (z. B. https://moodle.uni-xy.de)", cfg.get("moodle_url", "")).rstrip("/")
        if not url.startswith("http"):
            url = "https://" + url
        cfg["moodle_url"] = url
        print("Login-Adresse: Leer lassen, wenn du dich über die normale Moodle-Login-Seite anmeldest.")
        print("Nutzt deine Uni SSO, kopier hier die Adresse, auf die der Uni-Login-Knopf führt.")
        cfg["login_url"] = ask("Login-Adresse (optional)", cfg.get("login_url", ""))
    configure(cfg)

    cfg["ziel_ordner"] = ask("\nZielordner für deine Kurse", cfg.get("ziel_ordner") or DEFAULT_CONFIG["ziel_ordner"])

    print("\nAutomatischer Login (optional): Dann musst du dich nicht ständig neu einloggen.")
    print("Das Passwort wird nur im Schlüsselbund deines Systems gespeichert, nicht in einer Datei.")
    user = ask("Benutzername" + (f" ({hint})" if hint else "") + " – leer = immer im Fenster einloggen",
               cfg.get("benutzername", ""))
    if user and user != cfg.get("benutzername"):
        cfg["benutzername"] = user
        pw = getpass.getpass("Passwort (Eingabe bleibt unsichtbar): ")
        if not pw or not set_password(cfg, pw):
            cfg["benutzername"] = ""
    elif not user and cfg.get("benutzername"):
        delete_password(cfg)
        cfg["benutzername"] = ""
    save_json(CONFIG_FILE, cfg)

    print("\nVerbinde mit Moodle … (gleich öffnet sich evtl. ein Browserfenster zum Einloggen)")
    courses = fetch_courses_interactive(cfg)
    if not courses:
        print("Keine Kurse gefunden – bist du in Moodle in Kurse eingeschrieben?")
        return 1
    choose_courses(cfg, courses)
    create_folders(cfg)
    save_json(CONFIG_FILE, cfg)
    print(f"\n✓ {len(cfg['kurse'])} Kurs(e) eingerichtet, Ordner angelegt in {cfg['ziel_ordner']}")

    if ask_yes("\nAutomatisch synchronisieren (" + ", ".join(cfg["zeitplan_uhrzeiten"]) + " Uhr)?", True):
        cmd_schedule(cfg, True)
    if ask_yes("Jetzt das erste Mal synchronisieren?", True):
        return cmd_sync(cfg)
    return 0


def cmd_courses(cfg: dict) -> int:
    if not cfg.get("moodle_url"):
        print("Noch nicht eingerichtet. Starte:  moodlesync setup")
        return 1
    choose_courses(cfg, fetch_courses_interactive(cfg))
    create_folders(cfg)
    save_json(CONFIG_FILE, cfg)
    print(f"✓ Gespeichert: {', '.join(c['ordner'] for c in cfg['kurse'])}")
    return 0


def cmd_list(cfg: dict) -> int:
    sem = current_semester()
    selected = {c["id"]: c["ordner"] for c in cfg.get("kurse", [])}
    courses = fetch_courses_interactive(cfg)
    print(f"\nAktuelles Semester: {semester_label(sem)}")
    for c in courses:
        s = course_semester(c)
        mark = f"✓ → {selected[c['id']]}" if c["id"] in selected else ""
        print(f"  {c['id']:>8}  {c['fullname']}" + (f"  ({semester_label(s)})" if s else "") + (f"   {mark}" if mark else ""))
    return 0


# ================================================================ Zeitplan

def _script_cmd() -> list[str]:
    return [sys.executable, str(Path(__file__).resolve())]


def cmd_schedule(cfg: dict, on: bool) -> int:
    times = []
    for t in cfg.get("zeitplan_uhrzeiten") or []:
        m = re.fullmatch(r"(\d{1,2}):(\d{2})", t.strip())
        if m:
            times.append((int(m.group(1)), int(m.group(2))))
    cmd = _script_cmd()
    if sys.platform == "darwin":
        plist = Path.home() / "Library" / "LaunchAgents" / f"{SCHEDULE_LABEL}.plist"
        uid = os.getuid()
        subprocess.run(["launchctl", "bootout", f"gui/{uid}/{SCHEDULE_LABEL}"], capture_output=True)
        if not on:
            plist.unlink(missing_ok=True)
            print("✓ Automatische Synchronisation ausgeschaltet.")
            return 0
        entries = "".join(f"<dict><key>Hour</key><integer>{h}</integer><key>Minute</key><integer>{m}</integer></dict>"
                          for h, m in times)
        args = "".join(f"<string>{html.escape(a)}</string>" for a in cmd)
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{SCHEDULE_LABEL}</string>
  <key>ProgramArguments</key><array>{args}</array>
  <key>StartCalendarInterval</key><array>{entries}</array>
  <key>StandardOutPath</key><string>{html.escape(str(LOG_FILE))}</string>
  <key>StandardErrorPath</key><string>{html.escape(str(LOG_FILE))}</string>
  <key>EnvironmentVariables</key><dict><key>PATH</key><string>/usr/bin:/bin:/usr/sbin:/sbin</string></dict>
</dict></plist>
""", "utf-8")
        r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", str(plist)], capture_output=True, text=True)
        if r.returncode != 0:
            print(f"⚠︎ Zeitplan konnte nicht aktiviert werden: {r.stderr.strip()}")
            return 1
    elif sys.platform == "win32":
        out = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"], capture_output=True, text=True).stdout
        for name in set(re.findall(r'"\\?(MoodleSync_\d{4})"', out)):
            subprocess.run(["schtasks", "/Delete", "/TN", name, "/F"], capture_output=True)
        if not on:
            print("✓ Automatische Synchronisation ausgeschaltet.")
            return 0
        tr = " ".join(f'"{c}"' for c in cmd)
        for h, m in times:
            subprocess.run(["schtasks", "/Create", "/SC", "DAILY", "/TN", f"MoodleSync_{h:02d}{m:02d}",
                            "/TR", tr, "/ST", f"{h:02d}:{m:02d}", "/F"], capture_output=True)
    else:  # Linux & Co: crontab
        marker = "# moodlesync"
        cur = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
        lines = [ln for ln in (cur.stdout.splitlines() if cur.returncode == 0 else []) if marker not in ln]
        if on:
            c = " ".join(f'"{x}"' for x in cmd)
            lines += [f'{m} {h} * * * {c} >> "{LOG_FILE}" 2>&1 {marker}' for h, m in times]
        r = subprocess.run(["crontab", "-"], input="\n".join(lines) + "\n", text=True, capture_output=True)
        if r.returncode != 0:
            print(f"⚠︎ crontab konnte nicht gesetzt werden: {r.stderr.strip()}")
            return 1
        if not on:
            print("✓ Automatische Synchronisation ausgeschaltet.")
            return 0
    print("✓ Automatische Synchronisation aktiv: täglich " + ", ".join(f"{h:02d}:{m:02d}" for h, m in times) + " Uhr.")
    return 0


# ================================================================ main

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="moodlesync", description="Moodle-Material automatisch in Kurs-Ordner laden.")
    ap.add_argument("befehl", nargs="?", default="sync",
                    choices=["sync", "setup", "kurse", "liste", "test", "login", "zeitplan", "version"])
    ap.add_argument("option", nargs="?", help="für zeitplan: an | aus")
    ap.add_argument("--voll", action="store_true", help="alle Einträge neu prüfen, nicht nur neue")
    args = ap.parse_args(argv)

    if args.befehl == "version":
        print(f"{APP_NAME} {__version__}")
        return 0
    APP_DIR.mkdir(parents=True, exist_ok=True)
    cfg = load_config()
    configure(cfg)
    if args.befehl != "setup" and not BASE:
        print("Noch nicht eingerichtet. Starte:  moodlesync setup")
        return 1
    if args.befehl == "zeitplan":
        return cmd_schedule(cfg, (args.option or "an").lower() not in ("aus", "off"))

    if not acquire_lock():
        log(f"{APP_NAME} läuft bereits – beende.")
        return 0
    try:
        if args.befehl == "setup":
            return cmd_setup(cfg)
        if args.befehl == "kurse":
            return cmd_courses(cfg)
        if args.befehl == "liste":
            return cmd_list(cfg)
        return cmd_sync(cfg, test=args.befehl == "test", full=args.voll, force_login=args.befehl == "login")
    except SessionExpired as e:
        log(f"Nicht eingeloggt ({e}). Bitte 'moodlesync login' ausführen.")
        notify(APP_NAME, "Login nötig – bitte MoodleSync mit 'login' starten.", cfg)
        return 2
    except NoDiskAccess as e:
        log(f"Kein Schreibzugriff: {e}")
        notify(APP_NAME, "Kein Schreibzugriff auf den Zielordner (macOS: Systemeinstellungen > Datenschutz & "
                         "Sicherheit > Dateien und Ordner > Python erlauben).", cfg)
        return 3
    except MoodleError as e:
        log(f"Fehler: {e}")
        notify(APP_NAME, f"Fehler: {e}", cfg)
        return 1
    except KeyboardInterrupt:
        print("\nAbgebrochen.")
        return 130
    finally:
        release_lock()


if __name__ == "__main__":
    sys.exit(main())
