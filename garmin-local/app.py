#!/usr/bin/env python3
"""Garmin Local: panel en tu ordenador para tus datos de Garmin Connect.

Usa la Personal API oficial de Garmin. Solo necesita Python 3.9 o superior,
sin instalar nada más. Tu clave y tus datos se quedan en la carpeta "datos".
"""
import base64
import bisect
import functools
import hashlib
import hmac
import http.client
import io
import json
import os
import re
import shutil
import sqlite3
import ssl
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
import zipfile
from datetime import date, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import alimentos
import constancia
import figura
import fitvo2
import forma
import fuerza
import intervals
import malo
import peso
import sesion
import stats

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HOST = "127.0.0.1"
PORT = 8765
BASE = os.environ.get("GARMIN_API_BASE", "https://personal.connectapi.garmin.com").rstrip("/")
TOKEN_PATH = "/personalapitoken-service/personal-api/personal-api-key/token"
UA = "garmin-local/1.0"

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("GARMIN_LOCAL_DATA", os.path.join(HERE, "datos"))
DB_PATH = os.path.join(DATA_DIR, "garmin.sqlite")
CONFIG_PATH = os.path.join(DATA_DIR, "config.json")
LOG_PATH = os.path.join(DATA_DIR, "registro.log")             # avisos y errores, para revisarlos después
LOG_OLD = os.path.join(DATA_DIR, "registro.anterior.log")
LOG_MAX = 1024 * 1024                                        # al pasar de 1 MB se guarda como anterior
COPIES_DIR = os.path.join(DATA_DIR, "copias")                # una copia de seguridad por día (solo en el PC)
COPIES_KEEP = 7

# En el móvil, el servidor local exige este código secreto (cookie mf_token) para que
# ninguna otra app del teléfono pueda leer tus datos. En el PC no se usa.
TOKEN = os.environ.get("GARMIN_LOCAL_TOKEN") or ""

# Actualizaciones: el repositorio de GitHub es la fuente de la última versión
REPO = os.environ.get("GARMIN_LOCAL_REPO", "Alasstor/myfitness")
PLATFORM = os.environ.get("GARMIN_LOCAL_PLATFORM", "pc")      # "pc" o "android"
BUILD = int(os.environ.get("GARMIN_LOCAL_BUILD") or 0)       # número de versión del APK

CHUNK_DAYS = 28      # tamaño de cada petición por rango de fechas
PAUSE = float(os.environ.get("GARMIN_LOCAL_PAUSE", "0.35"))  # pausa entre peticiones

# Endpoints de rango de la Personal API (rutas de la librería oficial de Garmin)
DATASETS = {
    "summary": {"label": "Resumen diario",
                "path": "/usersummary-service/v2/dailysummaries?startDate={s}&endDate={e}"},
    "steps": {"label": "Pasos",
              "path": "/usersummary-service/stats/steps/daily/{s}/{e}"},
    "stress": {"label": "Estrés",
               "path": "/usersummary-service/stats/stress/daily/{s}/{e}"},
    "sleep": {"label": "Sueño",
              "path": "/sleep-service/sleep/dailySleepSummariesByDate?startDate={s}&endDate={e}"},
    "bodybattery": {"label": "Body Battery",
                    "path": "/wellness-service/wellness/bodyBattery/reports/daily?startDate={s}&endDate={e}"},
    "hrv": {"label": "VFC",
            "path": "/hrv-service/hrv/daily/{s}/{e}"},
    "weight": {"label": "Peso",
               "path": "/weight-service/weight/range/{s}/{e}?includeAll=true"},
}

# Métricas principales. Cada una prueba varios campos posibles, porque Garmin
# no documenta del todo la forma de cada respuesta.
PRESETS = [
    {"id": "steps", "label": "Pasos", "unit": "", "dec": 0,
     "cands": ["steps:totalSteps", "summary:totalSteps", "summary:movement.steps.value"]},
    {"id": "distance", "label": "Distancia diaria", "unit": "km", "dec": 1, "scale": 0.001,
     "cands": ["steps:totalDistance", "summary:totalDistanceMeters", "summary:movement.steps.distanceInMeters"]},
    {"id": "rhr", "label": "FC en reposo", "unit": "ppm", "dec": 0,
     "cands": ["summary:heartRate.restingValue", "summary:restingHeartRate", "sleep:restingHeartRate"]},
    {"id": "hrv", "label": "VFC nocturna", "unit": "ms", "dec": 0,
     "cands": ["hrv:lastNightAvg"]},
    {"id": "sleep", "label": "Sueño", "unit": "h", "dec": 1, "scale": 1 / 3600,
     "cands": ["sleep:sleepTimeSeconds", "summary:sleepingSeconds"]},
    {"id": "sleepscore", "label": "Puntuación de sueño", "unit": "", "dec": 0,
     "cands": ["sleep:sleepScores.overall.value", "sleep:overallSleepScore.value",
               "sleep:sleepScore", "summary:sleepScore"]},
    {"id": "stress", "label": "Estrés medio", "unit": "", "dec": 0,
     "cands": ["stress:overallStressLevel", "summary:stress.avgLevel", "summary:averageStressLevel"]},
    {"id": "bbhigh", "label": "Body Battery máximo", "unit": "", "dec": 0,
     "cands": ["summary:bodyBattery.maxValue", "summary:bodyBatteryHighestValue", "bodybattery:bodyBatteryHighestValue",
               "bodybattery:highest"]},
    {"id": "bbcharged", "label": "Body Battery recargado", "unit": "", "dec": 0,
     "cands": ["bodybattery:charged", "summary:bodyBattery.chargedValue", "summary:bodyBatteryChargedValue"]},
    {"id": "active", "label": "Calorías activas", "unit": "kcal", "dec": 0,
     "cands": ["summary:calories.burnedActive", "summary:activeKilocalories"]},
    {"id": "weight", "label": "Peso", "unit": "kg", "dec": 1, "grams": True,
     "cands": ["weight:weight", "weight:latestWeight.weight"]},
]


class ApiError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class TokenError(ApiError):
    pass


# ---------------------------------------------------------------- registro

_LOG_LOCK = threading.Lock()
_SECRET_RE = re.compile(r"(ApiKey|Bearer|Basic)\s+\S+", re.I)


def _redact(text):
    """Nunca escribir las claves ni el token en el registro."""
    text = _SECRET_RE.sub(r"\1 ***", str(text))
    try:
        cfg = load_config()
        keys = [cfg.get("api_key"), cfg.get("intervals_key")]
    except Exception:
        keys = []
    for key in keys:
        if key and len(key) > 6:
            text = text.replace(key, "***")
    tok = getattr(globals().get("G"), "token", None)
    if tok:
        text = text.replace(tok, "***")
    return text


def log(level, msg, exc=False):
    """Añade una línea a datos/registro.log. Nunca hace fallar a la aplicación."""
    try:
        line = f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} [{level}] {msg}"
        if exc:
            line += "\n" + traceback.format_exc().rstrip()
        line = _redact(line)
        with _LOG_LOCK:
            os.makedirs(DATA_DIR, exist_ok=True)
            try:
                if os.path.getsize(LOG_PATH) > LOG_MAX:
                    os.replace(LOG_PATH, LOG_OLD)
            except OSError:
                pass
            with open(LOG_PATH, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:
        pass


def read_log(max_bytes=200_000):
    """Final del registro (y del anterior si el actual es corto), lo más reciente al final."""
    out = b""
    for path in (LOG_OLD, LOG_PATH):
        try:
            with open(path, "rb") as f:
                out += f.read()
        except OSError:
            pass
    return out[-max_bytes:].decode("utf-8", "replace")


# ---------------------------------------------------------------- config / db

# La carpeta de datos puede estar en Google Drive u otra unidad sincronizada, que a ratos tiene los
# archivos ocupados. Por eso se reintenta antes de dar error (en total, unos 6 segundos).
RETRY_WAITS = (0.1, 0.3, 0.6, 1, 2, 2)
_CFG_LAST = {}


def load_config():
    """Ajustes y claves. Si el archivo existe pero no se deja leer, se reintenta y, si sigue igual,
    se usa lo último leído: devolver {} haría que el siguiente guardado borrase las claves."""
    global _CFG_LAST
    for wait in (0.05, 0.1, 0.3, 0.6, None):
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg = json.load(f)
            _CFG_LAST = cfg
            return json.loads(json.dumps(cfg))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            if wait:
                time.sleep(wait)
    return json.loads(json.dumps(_CFG_LAST))


def _replace(tmp, path):
    """os.replace con reintentos: en Windows falla si otro programa (Drive) tiene abierto el destino."""
    for wait in RETRY_WAITS + (None,):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def save_config(cfg):
    global _CFG_LAST
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = CONFIG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    _replace(tmp, CONFIG_PATH)
    _CFG_LAST = json.loads(json.dumps(cfg))


def db_busy(e):
    """¿Es un fallo pasajero del disco (unidad sincronizada ocupada) y merece la pena reintentar?"""
    return isinstance(e, sqlite3.OperationalError) and any(
        s in str(e).lower() for s in ("disk i/o error", "unable to open database file"))


def db_retry(fn):
    """Repite la función si la base de datos falla por estar la unidad ocupada. Solo para funciones
    que se pueden repetir sin efectos (leer, o guardar con INSERT OR REPLACE)."""
    @functools.wraps(fn)
    def run(*args, **kw):
        for n, wait in enumerate((0.5, 1.5, None), 1):
            try:
                return fn(*args, **kw)
            except sqlite3.OperationalError as e:
                if wait is None or not db_busy(e):
                    raise
                log("AVISO", f"Base de datos ocupada en {fn.__name__} ({e}): reintento {n}")
                time.sleep(wait)
    return run


def _set_journal(con):
    """Modo de guardado. En el móvil, WAL (almacenamiento interno, el más rápido). En el PC, TRUNCATE:
    WAL necesita memoria compartida que las unidades como Google Drive no dan bien, y de ahí salían
    los «disk I/O error». Si otra ventana de la app la tiene abierta en WAL, se sigue como está."""
    if PLATFORM == "android":
        con.execute("PRAGMA journal_mode=WAL")
        return
    try:
        con.execute("PRAGMA journal_mode=TRUNCATE")
    except sqlite3.OperationalError as e:
        if "locked" not in str(e).lower():
            raise


def db():
    """Abre la base de datos, con reintentos si la unidad está ocupada."""
    for n, wait in enumerate(RETRY_WAITS + (None,), 1):
        con = None
        try:
            con = _open_db()
            if n > 1:
                log("INFO", f"Base de datos abierta al intento {n}")
            return con
        except sqlite3.OperationalError as e:
            if wait is None or not db_busy(e):
                raise
            time.sleep(wait)


def _open_db():
    os.makedirs(DATA_DIR, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    try:
        _prepare(con)
    except BaseException:
        con.close()
        raise
    return con


def _prepare(con):
    _set_journal(con)
    con.execute("""CREATE TABLE IF NOT EXISTS daily(
        dataset TEXT, day TEXT, json TEXT, updated REAL,
        PRIMARY KEY(dataset, day))""")
    con.execute("""CREATE TABLE IF NOT EXISTS activities(
        id INTEGER PRIMARY KEY, day TEXT, json TEXT, updated REAL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS fitdata(
        id INTEGER PRIMARY KEY, day TEXT, sport TEXT, vo2 REAL, status TEXT, updated REAL)""")
    # Serie de 10 s (pulso, potencia, velocidad) sacada del .FIT de cada actividad, para el análisis
    con.execute("""CREATE TABLE IF NOT EXISTS streams(
        id INTEGER PRIMARY KEY, day TEXT, version INTEGER, status TEXT, json TEXT, updated REAL)""")
    # Entreno que la app proponía cada día (el último antes de entrenar), para comparar lo que hiciste
    con.execute("""CREATE TABLE IF NOT EXISTS plans(day TEXT PRIMARY KEY, json TEXT, updated REAL)""")
    # Cómo te sentiste en cada actividad: esfuerzo percibido (1–10), molestias y una nota
    con.execute("""CREATE TABLE IF NOT EXISTS feelings(
        id INTEGER PRIMARY KEY, day TEXT, rpe INTEGER, pain INTEGER, note TEXT, updated REAL)""")
    # «Estoy malo»: primer y último día malo (vacío mientras dure); skip = sin vuelta gradual
    con.execute("""CREATE TABLE IF NOT EXISTS sick(start TEXT PRIMARY KEY, end TEXT, skip INTEGER, updated REAL)""")
    # Pestaña Peso: pesajes a mano (además de los de Garmin), comidas y tus platos guardados
    con.execute("""CREATE TABLE IF NOT EXISTS weights(day TEXT PRIMARY KEY, kg REAL, waist REAL, updated REAL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS meals(
        id TEXT PRIMARY KEY, day TEXT, slot TEXT, text TEXT, kcal REAL, prot REAL, json TEXT, updated REAL)""")
    # Sesiones de fuerza apuntadas en la app (series y repeticiones de cada ejercicio)
    con.execute("""CREATE TABLE IF NOT EXISTS strength(
        id TEXT PRIMARY KEY, day TEXT, rut TEXT, minutes REAL, sens TEXT, json TEXT, updated REAL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS foods(name TEXT PRIMARY KEY, kcal REAL, prot REAL, updated REAL)""")


# ---------------------------------------------------------------- utilidades

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}")
DATE_KEYS = ("calendarDate", "date", "summaryDate", "day", "startDate",
             "startTimestampLocal", "startTimeLocal")


def find_date(obj, depth=0):
    for k in DATE_KEYS:
        v = obj.get(k)
        if isinstance(v, str) and DATE_RE.match(v):
            return v[:10]
    if depth < 1:
        for v in obj.values():
            if isinstance(v, dict):
                d = find_date(v, depth + 1)
                if d:
                    return d
    return None


def find_records(obj):
    """Extrae (día, registro) de una respuesta de rango, sea cual sea su forma."""
    if isinstance(obj, list):
        out = []
        for it in obj:
            if isinstance(it, dict):
                d = find_date(it)
                if d:
                    out.append((d, it))
        return out
    if isinstance(obj, dict):
        best = []
        for v in obj.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                recs = find_records(v)
                if len(recs) > len(best):
                    best = recs
        if best:
            return best
        d = find_date(obj)
        if d:
            return [(d, obj)]
    return []


SKIP_KEY = re.compile(r"(Id|ID|Pk|PK|pk|uuid|UUID)$")


def flatten(obj, prefix="", out=None, depth=0):
    """Convierte un registro en {ruta.del.campo: número}."""
    if out is None:
        out = {}
    if depth > 4 or not isinstance(obj, dict):
        return out
    for k, v in obj.items():
        key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)):
            if SKIP_KEY.search(str(k)) or abs(v) > 1e11:  # ids y marcas de tiempo
                continue
            out[key] = v
        elif isinstance(v, dict):
            flatten(v, key, out, depth + 1)
    return out


def jwt_exp(tok):
    try:
        part = tok.split(".")[1]
        part += "=" * (-len(part) % 4)
        return float(json.loads(base64.urlsafe_b64decode(part)).get("exp"))
    except Exception:
        return None


def chunks(start, end, days):
    cur = start
    while cur <= end:
        e = min(end, cur + timedelta(days=days - 1))
        yield cur, e
        cur = e + timedelta(days=1)


def parse_day(s, default=None):
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").date()
    except Exception:
        return default


# ---------------------------------------------------------------- cliente Garmin

def _open(req, timeout):
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(), r.headers
    except urllib.error.HTTPError as e:
        body = b""
        try:
            body = e.read()
        except Exception:
            pass
        detail = body[:300].decode("utf-8", "replace").strip()
        if detail.lstrip().startswith("<"):          # página de error en HTML: no aporta nada
            detail = ""
        path = urlparse(req.full_url).path
        if e.code in (500, 502, 503, 504):
            raise ApiError(f"Los servidores de Garmin no responden ahora mismo (error {e.code} en {path}). "
                           "Es un fallo de Garmin, no de tu clave ni de la app: vuelve a intentarlo en un rato.", e.code)
        raise ApiError(f"Garmin respondió {e.code} en {path}" + (f": {detail}" if detail else ""), e.code)
    except urllib.error.URLError as e:
        raise ApiError(f"No se pudo conectar con Garmin ({e.reason}). Revisa tu conexión a internet.", 0)
    except TimeoutError:
        raise ApiError("Garmin tardó demasiado en responder.", 0)
    except (OSError, http.client.HTTPException) as e:   # conexión cortada a mitad (frecuente en el móvil)
        raise ApiError(f"Se cortó la conexión con Garmin ({e.__class__.__name__}).", 0)


class Garmin:
    def __init__(self):
        self.lock = threading.Lock()
        self.token = None
        self.exp = 0.0
        self.token_error = None

    def reset(self):
        with self.lock:
            self.token, self.exp, self.token_error = None, 0.0, None

    def get_token(self, force=False):
        with self.lock:
            if not force and self.token and time.time() < self.exp - 300:
                return self.token
            key = load_config().get("api_key")
            if not key:
                raise TokenError("Falta tu clave de la Personal API de Garmin.", 0)
            # Igual que el ejemplo oficial con curl: POST sin cuerpo y aceptando cualquier formato.
            # Si Garmin rechaza el formato (406/415), prueba otra combinación de cabeceras.
            variants = [
                ({"Accept": "*/*", "Content-Length": "0"}, None),
                ({"Accept": "*/*", "Content-Type": "application/json"}, b"{}"),
                ({"Accept": "text/plain", "Content-Length": "0"}, None),
            ]
            body, last_err = None, None
            for attempt in range(4):        # caídas puntuales de Garmin (5xx, red): hasta 3 reintentos
                for extra, payload in variants:
                    headers = {"Authorization": "ApiKey " + key, "User-Agent": UA, **extra}
                    req = urllib.request.Request(BASE + TOKEN_PATH, data=payload, method="POST", headers=headers)
                    try:
                        body, _ = _open(req, 30)
                        break
                    except ApiError as e:
                        last_err = e
                        if e.status not in (406, 415):
                            break
                if body is not None or last_err.status not in (0, 500, 502, 503, 504) or attempt == 3:
                    break
                log("AVISO", f"Token de Garmin: error {last_err.status}, reintento {attempt + 1} de 3")
                time.sleep(5 * (attempt + 1))
            if body is None:
                e = last_err
                msg = str(e)
                if e.status in (401, 403):
                    msg = "Garmin no acepta la clave. Puede que esté mal copiada, caducada o borrada."
                self.token_error = msg
                raise TokenError(msg, e.status)
            text = body.decode("utf-8", "replace").strip()
            tok, expires = None, None
            try:
                data = json.loads(text)
                if isinstance(data, dict):
                    tok = data.get("access_token") or data.get("accessToken") or data.get("token")
                    expires = data.get("expires_in") or data.get("expiresIn")
                    if not tok:  # cualquier valor con forma de JWT
                        tok = next((v for v in data.values() if isinstance(v, str) and v.count(".") == 2
                                    and len(v) > 60 and " " not in v), None)
                elif isinstance(data, str):
                    tok = data
            except ValueError:
                text = text.strip('"')
                if text.count(".") == 2 and " " not in text:
                    tok = text
            if not tok:
                self.token_error = "Respuesta inesperada al pedir el token."
                raise TokenError(self.token_error + f" Contenido: {text[:200]}", 0)
            self.token = tok
            exp = time.time() + float(expires) if expires else (jwt_exp(tok) or time.time() + 23 * 3600)
            self.exp = exp
            self.token_error = None
            return tok

    def request(self, path, binary=False):
        refreshed, waits, retries, accept = False, 0, 0, ("*/*" if binary else "application/json, */*")
        while True:
            tok = self.get_token()
            req = urllib.request.Request(BASE + path, headers={
                "Authorization": "Bearer " + tok, "User-Agent": UA, "Accept": accept})
            try:
                body, headers = _open(req, 120)
            except ApiError as e:
                if e.status == 406 and accept != "*/*":
                    accept = "*/*"
                    continue
                if e.status == 401 and not refreshed:
                    refreshed = True
                    self.get_token(force=True)
                    continue
                if e.status == 429 and waits < 3:
                    waits += 1
                    time.sleep(20 * waits)
                    continue
                # Fallos puntuales de red o de los servidores de Garmin: reintentar con pausa
                if e.status in (0, 500, 502, 503, 504) and retries < 3:
                    retries += 1
                    time.sleep(5 * retries)
                    continue
                raise
            if binary:
                return body, headers
            text = body.decode("utf-8", "replace").strip()
            if not text:
                return None
            try:
                return json.loads(text)
            except ValueError:
                raise ApiError(f"Garmin devolvió algo que no es JSON en {path.split('?')[0]}", 0)


G = Garmin()


# ---------------------------------------------------------------- sincronización

SYNC = {"running": False, "total": 0, "done": 0, "current": "", "errors": [],
        "saved": 0, "started": None, "finished": None, "range": None, "step": [0, 0]}
SYNC_LOCK = threading.Lock()


class _LoggedList(list):
    """Lista de avisos de la descarga que además los guarda en el registro."""
    def append(self, item, logged=True):
        super().append(item)
        if logged:
            log("AVISO", f"Descarga: {item}")


@db_retry
def store_daily(ds, recs):
    if not recs:
        return 0
    con = db()
    now = time.time()
    with con:
        con.executemany("INSERT OR REPLACE INTO daily(dataset, day, json, updated) VALUES (?,?,?,?)",
                        [(ds, d, json.dumps(r, ensure_ascii=False), now) for d, r in recs])
    con.close()
    return len(recs)


def fetch_dataset(ds, s, e, allow_split=True):
    path = DATASETS[ds]["path"].format(s=s.isoformat(), e=e.isoformat())
    try:
        data = G.request(path)
    except TokenError:
        raise
    except ApiError as ex:
        # Algunos endpoints admiten rangos más cortos: reintenta por semanas
        if ex.status in (400, 413, 422) and allow_split and (e - s).days > 6:
            n = 0
            for a, b in chunks(s, e, 7):
                n += fetch_dataset(ds, a, b, False)
                time.sleep(PAUSE)
            return n
        raise
    return store_daily(ds, find_records(data) if data is not None else [])


def fetch_activities(s, e):
    start, n = 0, 0
    while True:
        data = G.request("/activitylist-service/activities/search/activities"
                         f"?start={start}&limit=100&startDate={s.isoformat()}&endDate={e.isoformat()}")
        if isinstance(data, dict):
            data = next((v for v in data.values() if isinstance(v, list)), [])
        if not data:
            break
        rows = []
        for a in data:
            aid = a.get("activityId")
            if aid is None:
                continue
            day = (a.get("startTimeLocal") or a.get("startTimeGMT") or "")[:10]
            rows.append((int(aid), day, json.dumps(a, ensure_ascii=False), time.time()))
        store_activities(rows)
        n += len(rows)
        if len(data) < 100:
            break
        start += 100
        time.sleep(PAUSE)
    return n


@db_retry
def store_activities(rows):
    con = db()
    with con:
        con.executemany("INSERT OR REPLACE INTO activities(id, day, json, updated) VALUES (?,?,?,?)", rows)
    con.close()


def vo2_pending(start, end):
    """Actividades de carrera y bici del periodo cuyo .FIT aún no se ha leído."""
    con = db()
    rows = con.execute("""SELECT a.id, a.day, a.json FROM activities a LEFT JOIN fitdata f ON f.id = a.id
                          WHERE f.id IS NULL AND a.day BETWEEN ? AND ? ORDER BY a.day DESC""",
                       (start.isoformat(), end.isoformat())).fetchall()
    con.close()
    out = []
    for aid, day, js in rows:
        t = (json.loads(js).get("activityType") or {}).get("typeKey")
        sport = fitvo2.sport_of(t)
        if sport:
            out.append((aid, day, sport))
    return out


STREAM_DAYS = 365        # se analizan las actividades del último año
STREAM_MAX = 150         # como mucho, 150 archivos nuevos por descarga (lo demás, en las siguientes)
STREAM_TYPES = set(sesion.SPORT_VERSION) - {"lap_swimming", "open_water_swimming"}


def fit_pending(start, end):
    """Archivos .FIT que hay que bajar: VO2máx (carrera y bici del periodo, como siempre) y la
    serie de 10 s para el análisis de sesiones (actividades del último año, las más recientes antes).
    Devuelve [(id, día, deporte para el VO2máx o None, ¿hace falta la serie?)]."""
    todo = {aid: [day, sport, False] for aid, day, sport in vo2_pending(start, end)}
    since = (date.today() - timedelta(days=STREAM_DAYS)).isoformat()
    con = db()
    rows = con.execute("""SELECT a.id, a.day, a.json FROM activities a LEFT JOIN streams s ON s.id = a.id
                          WHERE a.day >= ? AND (s.id IS NULL OR s.version < ?) ORDER BY a.day DESC""",
                       (since, sesion.VERSION)).fetchall()
    con.close()
    n = 0
    for aid, day, js in rows:
        if (json.loads(js).get("activityType") or {}).get("typeKey") not in STREAM_TYPES:
            continue
        if n >= STREAM_MAX:
            break
        todo.setdefault(aid, [day, None, False])[2] = True
        n += 1
    return sorted(((aid, d, sp, st) for aid, (d, sp, st) in todo.items()), key=lambda x: x[1], reverse=True)


def fetch_fit(aid, day, sport, need_stream):
    """Descarga el .FIT de una actividad una sola vez y guarda lo que haga falta: el VO2máx que trae
    (carrera y bici) y la serie de 10 s para el análisis de la sesión."""
    data, _ = G.request(f"/download-service/files/activity/{aid}", binary=True)
    try:
        fit = fitvo2.unzip_fit(data)
    except Exception:
        fit = b""
    saved = 0
    con = db()
    with con:
        if sport:
            try:
                vo2 = fitvo2.read_vo2(fit)
                status = "ok" if vo2 is not None else "none"
            except Exception:
                vo2, status = None, "error"
            con.execute("INSERT OR REPLACE INTO fitdata(id, day, sport, vo2, status, updated) VALUES (?,?,?,?,?,?)",
                        (aid, day, sport, vo2, status, time.time()))
            saved += 1 if vo2 is not None else 0
        if need_stream:
            try:
                ser = sesion.series(sesion.read_records(fit))
                status, js = ("ok", json.dumps(ser, separators=(",", ":"))) if ser else ("none", None)
            except Exception as ex:
                status, js = "error", None
                log("AVISO", f"Análisis de sesiones: no se pudo leer el .FIT de la actividad {aid} ({day}): {ex!r}")
            con.execute("INSERT OR REPLACE INTO streams(id, day, version, status, json, updated) VALUES (?,?,?,?,?,?)",
                        (aid, day, sesion.VERSION, status, js, time.time()))
            saved += 1 if js else 0
    con.close()
    return saved


def fetch_vo2(aid, day, sport):
    """Descarga el .FIT de una actividad y guarda el VO2máx que trae (o que no trae)."""
    return fetch_fit(aid, day, sport, False)


def run_sync(start, end, datasets, with_activities, with_vo2=True):
    tasks = [("ds", ds, s, e) for ds in datasets for s, e in chunks(start, end, CHUNK_DAYS)]
    if with_activities:
        tasks += [("act", None, s, e) for s, e in chunks(start, end, 365)]
    # Dos pasos con su propio progreso: 1) datos diarios y actividades, 2) VO2máx de los .FIT
    # (cuántos .FIT faltan no se sabe hasta terminar el paso 1)
    steps = (1 if tasks else 0) + (1 if with_vo2 else 0)
    SYNC.update(total=len(tasks), done=0, errors=[], saved=0, current="", step=[1, max(steps, 1)],
                started=time.time(), finished=None, range=[start.isoformat(), end.isoformat()])
    SYNC["errors"] = _LoggedList()
    log("INFO", f"Descarga iniciada: {start.isoformat()} a {end.isoformat()}, "
                f"datos: {', '.join(datasets) or 'ninguno'}, actividades: {'sí' if with_activities else 'no'}, "
                f"VO2máx: {'sí' if with_vo2 else 'no'}")
    try:
        SYNC["current"] = "Zonas de pulso"
        fetch_zones()
        for kind, ds, s, e in tasks:
            label = DATASETS[ds]["label"] if ds else "Actividades"
            SYNC["current"] = f"{label}: {s.strftime('%d/%m/%Y')} – {e.strftime('%d/%m/%Y')}"
            try:
                SYNC["saved"] += fetch_dataset(ds, s, e) if kind == "ds" else fetch_activities(s, e)
            except TokenError as ex:
                SYNC["errors"].append(str(ex))
                break
            except ApiError as ex:
                SYNC["errors"].append(f"{label} ({s.isoformat()}): {ex}")
            except Exception as ex:  # nunca dejar el hilo colgado
                SYNC["errors"].append(f"{label} ({s.isoformat()}): error inesperado: {ex!r}")
            SYNC["done"] += 1
            time.sleep(PAUSE)
        # Archivos .FIT: VO2máx de Garmin (carrera y bici) y serie de 10 s para analizar las sesiones
        if with_vo2 and not any("clave" in e for e in SYNC["errors"]):
            pending = fit_pending(start, end)
            SYNC.update(step=[steps, steps], done=0, total=len(pending))
            fails = 0
            for i, (aid, day, sport, need_stream) in enumerate(pending):
                SYNC["current"] = f"Archivos de actividad: {i + 1} de {len(pending)} ({day})"
                try:
                    SYNC["saved"] += fetch_fit(aid, day, sport, need_stream)
                except TokenError as ex:
                    SYNC["errors"].append(str(ex))
                    break
                except Exception as ex:
                    fails += 1
                    if fails <= 3:
                        SYNC["errors"].append(f"Archivo de actividad ({day}): {ex}")
                    if fails >= 10:
                        SYNC["errors"].append("Demasiados fallos leyendo archivos de actividad: lo dejo para la próxima vez.")
                        break
                SYNC["done"] += 1
                time.sleep(PAUSE)
    except Exception as ex:   # fallo no previsto: que quede constancia y se vea en pantalla
        SYNC["errors"].append(f"Error inesperado en la descarga: {ex!r}", logged=False)
        log("ERROR", f"Error inesperado en la descarga ({SYNC.get('current') or 'sin paso'})", exc=True)
    finally:
        SYNC["running"] = False
        SYNC["current"] = ""
        SYNC["finished"] = time.time()
        n = len(SYNC["errors"])
        log("INFO" if not n else "AVISO",
            f"Descarga terminada en {SYNC['finished'] - SYNC['started']:.0f} s: "
            f"{SYNC['saved']} registros guardados, {n} avisos")
        if SYNC["saved"]:
            daily_copy(refresh=True)


def start_sync(body):
    with SYNC_LOCK:
        if SYNC["running"]:
            raise ApiError("Ya hay una sincronización en marcha.", 409)
        today = date.today()
        vo2 = True
        if body.get("mode") == "vo2":
            # Solo leer el VO2máx de las actividades de carrera o bici que faltan, de todo el histórico
            con = db()
            first = con.execute("SELECT min(day) FROM activities").fetchone()[0]
            con.close()
            start = parse_day(first or "", today - timedelta(days=365))
            datasets, acts = [], False
        elif body.get("mode") == "update":
            con = db()
            last = con.execute("SELECT max(day) FROM daily").fetchone()[0]
            con.close()
            start = (parse_day(last) - timedelta(days=3)) if last else today - timedelta(days=30)
            datasets = list(DATASETS)
            acts = True
            vo2 = True
        else:
            start = parse_day(body.get("start") or "", today - timedelta(days=365))
            datasets = [d for d in body.get("datasets", list(DATASETS)) if d in DATASETS]
            acts = bool(body.get("activities", True))
            vo2 = bool(body.get("vo2", True))
        end = min(parse_day(body.get("end") or "", today), today)
        if start > end:
            raise ApiError("La fecha de inicio es posterior a la de fin.", 400)
        G.get_token()  # falla rápido si la clave no sirve (el servidor lo anota en el registro)
        SYNC["running"] = True
        threading.Thread(target=run_sync, args=(start, end, datasets, acts, vo2), daemon=True).start()


# ---------------------------------------------------------------- consultas

# ---------------------------------------------------------------- copia de seguridad

@db_retry
def export_backup(info=None):
    """ZIP con garmin.sqlite (copia coherente) y config.json (clave y ajustes). Si se pasa info (un
    dict), se rellena con el resultado de comprobar la copia y cuántas actividades lleva."""
    os.makedirs(DATA_DIR, exist_ok=True)
    # en el PC, el archivo intermedio va a la carpeta temporal de Windows, para que Drive no lo suba
    fd, tmp = tempfile.mkstemp(suffix=".sqlite", dir=DATA_DIR if PLATFORM == "android" else None)
    os.close(fd)
    try:
        src = db()
        try:
            dst = sqlite3.connect(tmp)
            try:
                src.backup(dst)
                if info is not None:
                    info["check"] = dst.execute("PRAGMA quick_check").fetchone()[0]
                    if info["check"] == "ok":
                        info["activities"] = dst.execute("SELECT count(*) FROM activities").fetchone()[0]
            finally:
                dst.close()
        finally:
            src.close()
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(tmp, "garmin.sqlite")
            z.writestr("config.json", json.dumps(load_config(), indent=2, ensure_ascii=False))
            log_text = read_log(LOG_MAX * 2)
            if log_text:
                z.writestr("registro.log", log_text)
        return buf.getvalue()
    finally:
        for ext in ("", "-wal", "-shm", "-journal"):
            try:
                os.remove(tmp + ext)
            except OSError:
                pass


_COPY_LOCK = threading.Lock()
_COPY_RE = re.compile(r"^garmin-local-copia-\d{4}-\d{2}-\d{2}\.zip$")


def list_copies():
    """Copias diarias que hay, de la más antigua a la más reciente."""
    try:
        return sorted(n for n in os.listdir(COPIES_DIR) if _COPY_RE.match(n))
    except OSError:
        return []


def daily_copy(refresh=False):
    """Guarda en datos/copias la copia de seguridad del día y conserva las 7 últimas. Solo en el PC.
    Se hace al abrir la app si falta la de hoy y se renueva después de cada descarga (refresh). Una base de
    datos dañada o vacía no se copia: así nunca va echando a las copias buenas."""
    if PLATFORM == "android":
        return
    with _COPY_LOCK:
        try:
            name = f"garmin-local-copia-{date.today().isoformat()}.zip"
            path = os.path.join(COPIES_DIR, name)
            if os.path.exists(path) and not refresh:
                return
            info = {}
            data = export_backup(info)
            if info["check"] != "ok":
                log("ERROR", f"Copia diaria: la base de datos tiene daños ({info['check'][:200]}). No la copio y "
                             "conservo las copias anteriores: importa la última buena desde Ajustes.")
                return
            if not info["activities"]:
                return
            os.makedirs(COPIES_DIR, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(data)
            _replace(tmp, path)
            for old in list_copies()[:-COPIES_KEEP]:
                try:
                    os.remove(os.path.join(COPIES_DIR, old))
                except OSError as e:
                    log("AVISO", f"Copia diaria: no se pudo borrar la antigua {old}: {e}")
            log("INFO", f"Copia diaria guardada: {name} ({len(data) / 1048576:.1f} MB, {info['activities']} actividades)")
        except Exception:
            log("ERROR", "Copia diaria: no se pudo hacer", exc=True)


def import_backup(raw):
    """Importa una copia (.zip), un garmin.sqlite o un config.json. Devuelve qué se importó."""
    if SYNC["running"]:
        raise ApiError("Espera a que termine la descarga en curso.", 409)
    parts = {}
    if raw[:2] == b"PK":
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as z:
                for n in z.namelist():
                    base = os.path.basename(n)
                    if base == "garmin.sqlite":
                        parts["db"] = z.read(n)
                    elif base == "config.json":
                        parts["cfg"] = z.read(n)
        except zipfile.BadZipFile:
            raise ApiError("El archivo .zip está dañado.", 400)
    elif raw[:16] == b"SQLite format 3\x00":
        parts["db"] = raw
    elif raw.lstrip()[:1] == b"{":
        parts["cfg"] = raw
    if not parts:
        raise ApiError("No reconozco el archivo. Elige la copia (.zip), garmin.sqlite o config.json.", 400)
    os.makedirs(DATA_DIR, exist_ok=True)
    done = []
    if "db" in parts:
        tmp = DB_PATH + ".import"
        with open(tmp, "wb") as f:
            f.write(parts["db"])
        try:
            c = sqlite3.connect(tmp)
            tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            check = c.execute("PRAGMA quick_check").fetchone()[0]
            n = c.execute("SELECT count(*) FROM activities").fetchone()[0] if "activities" in tables else 0
            c.close()
        except sqlite3.DatabaseError:
            os.remove(tmp)
            raise ApiError("La base de datos está dañada.", 400)
        if check != "ok" or not {"daily", "activities"} <= tables:
            os.remove(tmp)
            raise ApiError("Ese archivo no es una base de datos de Garmin Local.", 400)
        # Quitar el diario de la base anterior: si no, SQLite lo aplicaría a la nueva
        for ext in ("-wal", "-shm", "-journal"):
            try:
                os.remove(DB_PATH + ext)
            except FileNotFoundError:
                pass
        _replace(tmp, DB_PATH)
        done.append(f"{n} actividades y su histórico")
    if "cfg" in parts:
        try:
            new = json.loads(parts["cfg"].decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ApiError("config.json no es válido.", 400)
        if not isinstance(new, dict):
            raise ApiError("config.json no es válido.", 400)
        cfg = load_config()
        cfg.update({k: v for k, v in new.items() if k in ("api_key", "intervals_key", "fc_max", "fc_reposo", "sexo", "ftp",
                                                  "peso", "subida_forma", "prueba_w", "zones", "peso_plan", "cuidar_rodilla", "paron_ok", "alarma_ok")})
        save_config(cfg)
        G.reset()
        done.append("tu clave y tus ajustes" if new.get("api_key") else "tus ajustes")
    _FIT_CACHE["key"] = None
    return done


# ---------------------------------------------------------------- actualizaciones

_WINDOWS = os.name == "nt"

def _gh(url, binary=False):
    accept = "application/vnd.github.raw" if binary else "application/vnd.github+json"
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": accept})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = r.read()
    except urllib.error.HTTPError as e:
        _gh_status_error(e.code)
    except (urllib.error.URLError, OSError) as e:
        cert = isinstance(getattr(e, "reason", e), ssl.SSLCertVerificationError)
        if not (cert and _WINDOWS):
            raise ApiError(f"No se pudo conectar con GitHub ({e}).", 0)
        # Python no tiene el certificado raíz de GitHub en su lista; Windows sí sabe conseguirlo
        data = _gh_powershell(url, accept)
    return data if binary else json.loads(data)


def _gh_status_error(code):
    if code in (403, 429):
        raise ApiError("GitHub limita las consultas por hora. Inténtalo más tarde.", 503)
    if code == 404:
        raise ApiError(f"No encuentro el repositorio {REPO} (¿es privado?).", 404)
    raise ApiError(f"GitHub respondió {code}.", 502)


def _gh_powershell(url, accept):
    """Descarga con PowerShell, que usa los certificados de Windows (y descarga el raíz si falta)."""
    import subprocess
    import tempfile
    fd, tmp = tempfile.mkstemp(prefix="garmin-local-")
    os.close(fd)
    q = lambda v: "'" + str(v).replace("'", "''") + "'"
    script = ("$ProgressPreference='SilentlyContinue';"
              "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;"
              f"try{{Invoke-WebRequest -UseBasicParsing -Uri {q(url)} -UserAgent {q(UA)} "
              f"-Headers @{{Accept={q(accept)}}} -OutFile {q(tmp)};exit 0}}"
              "catch{$r=$_.Exception.Response;if($r){[Console]::Error.WriteLine('HTTP '+[int]$r.StatusCode);exit 2};"
              "[Console]::Error.WriteLine($_.Exception.Message);exit 1}")
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           capture_output=True, text=True, timeout=90,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if p.returncode == 0:
            with open(tmp, "rb") as f:
                return f.read()
    except (OSError, subprocess.SubprocessError) as e:
        raise ApiError(f"No se pudo conectar con GitHub: Python no reconoce su certificado y "
                       f"PowerShell no respondió ({e}).", 0)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    m = re.search(r"HTTP (\d{3})", p.stderr or "")
    if m:
        _gh_status_error(int(m.group(1)))
    msg = (p.stderr or "").strip().splitlines()
    raise ApiError("No se pudo conectar con GitHub: el certificado no es de confianza en este "
                   f"equipo ({msg[-1][:200] if msg else 'sin detalle'}).", 0)


def _blob_sha(data):
    # El mismo identificador que usa Git para el contenido de un archivo
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _repo_files():
    items = _gh(f"https://api.github.com/repos/{REPO}/contents/garmin-local?ref=main")
    return [it for it in items if isinstance(it, dict) and it.get("type") == "file"]


def check_update():
    """¿Hay versión nueva? En el móvil mira el último APK publicado; en el PC compara los archivos."""
    if PLATFORM == "android":
        rel = _gh(f"https://api.github.com/repos/{REPO}/releases/latest")
        tag = rel.get("tag_name") or ""
        m = re.search(r"(\d+)$", tag)
        latest = int(m.group(1)) if m else 0
        apk = next((a.get("browser_download_url") for a in rel.get("assets") or []
                    if str(a.get("name", "")).endswith(".apk")), None)
        return {"platform": "android", "current": f"1.0.{BUILD}" if BUILD else "?",
                "latest": tag.lstrip("v"), "available": bool(BUILD and latest > BUILD and apk),
                "url": apk or rel.get("html_url")}
    changed = []
    for it in _repo_files():
        try:
            with open(os.path.join(HERE, it["name"]), "rb") as f:
                local = _blob_sha(f.read())
        except OSError:
            local = None
        if local != it.get("sha"):
            changed.append(it["name"])
    if changed:
        log("INFO", f"Hay versión nueva del programa: {', '.join(changed)}")
    return {"platform": "pc", "available": bool(changed), "changed": changed}


def apply_update():
    """PC: descarga la última versión de garmin-local/, la comprueba y sustituye los archivos.

    Los datos no se tocan (están en la carpeta datos) y la versión anterior se guarda en
    datos/programa-anterior por si hubiera que volver atrás.
    """
    if PLATFORM != "pc":
        raise ApiError("En el móvil se actualiza instalando el APK nuevo.", 400)
    if SYNC["running"]:
        raise ApiError("Espera a que termine la descarga en curso.", 409)
    new = {}
    for it in _repo_files():
        data = _gh(it["url"], binary=True)       # contenido del archivo por la API de GitHub
        if _blob_sha(data) != it.get("sha"):
            raise ApiError("Un archivo no se descargó bien. Inténtalo más tarde.", 502)
        if it["name"].endswith(".py"):
            try:
                compile(data, it["name"], "exec")
            except SyntaxError as e:
                raise ApiError(f"La versión nueva tiene un error en {it['name']}: no se instala.", 502)
        new[it["name"]] = data
    if "app.py" not in new or "index.html" not in new:
        raise ApiError("La versión del repositorio está incompleta: no se instala.", 502)
    changed = []
    for name, data in new.items():
        dest = os.path.join(HERE, name)
        try:
            with open(dest, "rb") as f:
                if f.read() == data:
                    continue
        except OSError:
            pass
        changed.append(name)
    if not changed:
        return []
    backup = os.path.join(DATA_DIR, "programa-anterior")
    os.makedirs(backup, exist_ok=True)
    for name in changed:
        if os.path.exists(os.path.join(HERE, name)):
            shutil.copy2(os.path.join(HERE, name), os.path.join(backup, name))
    for name in changed:
        tmp = os.path.join(HERE, name + ".nuevo")
        with open(tmp, "wb") as f:
            f.write(new[name])
        os.replace(tmp, os.path.join(HERE, name))
    log("INFO", f"Programa actualizado: {', '.join(sorted(changed))} (anterior en datos/programa-anterior)")
    return sorted(changed)


# ---------------------------------------------------------------- arranque, cierre y reinicio (PC)

_SIG_CACHE = {"key": None, "sig": ""}


def _code_sig():
    """Huella de los .py de la carpeta del programa: si cambia, lo que está en marcha es antiguo."""
    try:
        names = sorted(n for n in os.listdir(HERE) if n.endswith(".py"))
        key = [(n, os.stat(os.path.join(HERE, n)).st_mtime_ns) for n in names]
        if _SIG_CACHE["key"] != key:         # solo se leen si alguno ha cambiado de fecha
            h = hashlib.sha1()
            for n in names:
                with open(os.path.join(HERE, n), "rb") as f:
                    h.update(n.encode() + hashlib.sha1(f.read()).digest())
            _SIG_CACHE.update(key=key, sig=h.hexdigest())
    except OSError:                          # la carpeta no responde: se queda con la última
        pass
    return _SIG_CACHE["sig"]


CODE_SIG = _code_sig() if PLATFORM == "pc" else ""       # la versión con la que se arrancó
STARTED = time.time()
RUN = {"server": None, "restart": False}


class Server(ThreadingHTTPServer):
    # En Windows, reutilizar la dirección deja abrir dos programas en el mismo puerto a la vez y
    # sigue contestando el primero (el antiguo), sin dar ningún aviso.
    allow_reuse_address = os.name != "nt"


def stop_server(restart=False):
    """Cierra el servidor después de contestar; si restart, main() lo vuelve a arrancar."""
    if PLATFORM != "pc" or not RUN["server"]:
        raise ApiError("Aquí no se puede.", 400)
    if SYNC["running"]:
        raise ApiError("Espera a que termine la descarga en curso.", 409)
    RUN["restart"] = restart
    threading.Timer(0.3, RUN["server"].shutdown).start()
    return {"ok": True}


def close_previous(port):
    """Si ya hay un Garmin Local abierto con estos mismos datos, le pide que se cierre.
    Devuelve "cerrado", "sigue" (otra ventana que no se cierra) o None (no hay ninguno)."""
    def ask(method, path):
        c = http.client.HTTPConnection(HOST, port, timeout=3)
        try:
            c.request(method, path, body=json.dumps({"data": DATA_DIR}) if method == "POST" else None,
                      headers={"X-Garmin-Local": "1", "Content-Type": "application/json"})
            resp = c.getresponse()
            return resp.status, resp.read()
        finally:
            c.close()
    try:
        code, body = ask("GET", "/api/status")
        if code != 200 or b'"key_set"' not in body:
            return None                     # el puerto lo usa otro programa
        if ask("POST", "/api/close")[0] != 200:
            return "sigue"                  # una versión antigua, otros datos o una descarga en curso
    except (OSError, http.client.HTTPException):
        return None
    for _ in range(20):
        time.sleep(0.25)
        try:
            ask("GET", "/api/status")
        except (OSError, http.client.HTTPException):
            return "cerrado"
    return "sigue"


def get_status():
    cfg = load_config()
    copies = list_copies()
    key = cfg.get("api_key") or ""
    con = db()
    ds = {r[0]: {"first": r[1], "last": r[2], "days": r[3]}
          for r in con.execute("SELECT dataset, min(day), max(day), count(*) FROM daily GROUP BY dataset")}
    a = con.execute("SELECT min(day), max(day), count(*) FROM activities").fetchone()
    last_sync = con.execute("SELECT max(updated) FROM daily").fetchone()[0]
    v = con.execute("SELECT count(*), sum(vo2 IS NOT NULL), min(CASE WHEN vo2 IS NOT NULL THEN day END) FROM fitdata").fetchone()
    pend = con.execute("""SELECT count(*) FROM activities a LEFT JOIN fitdata f ON f.id = a.id WHERE f.id IS NULL AND (
        lower(json_extract(a.json, '$.activityType.typeKey')) LIKE '%run%' OR lower(json_extract(a.json, '$.activityType.typeKey')) LIKE '%cycl%'
        OR lower(json_extract(a.json, '$.activityType.typeKey')) LIKE '%bik%' OR lower(json_extract(a.json, '$.activityType.typeKey')) LIKE '%ride%'
        OR lower(json_extract(a.json, '$.activityType.typeKey')) LIKE '%spin%')""").fetchone()[0]
    con.close()
    return {
        "key_set": bool(key), "key_hint": key[-4:] if key else None,
        "token_ok": bool(G.token) and time.time() < G.exp, "token_error": G.token_error,
        "datasets": ds, "labels": {k: v["label"] for k, v in DATASETS.items()},
        "activities": {"first": a[0], "last": a[1], "count": a[2]},
        "vo2files": {"read": v[0], "with_vo2": v[1] or 0, "first": v[2], "unread_activities": pend},
        "sync": SYNC, "today": date.today().isoformat(), "settings": get_settings(),
        "last_sync": last_sync, "now": time.time(),
        "platform": PLATFORM, "build": BUILD, "repo": REPO,
        "started": STARTED, "restart_needed": PLATFORM == "pc" and _code_sig() != CODE_SIG,
        "copies": {"n": len(copies), "last": copies[-1][-14:-4] if copies else None},
    }


def get_settings():
    cfg = load_config()
    return {"fc_max": cfg.get("fc_max"), "fc_reposo": cfg.get("fc_reposo"), "sexo": cfg.get("sexo", "h"),
            "ftp": cfg.get("ftp"), "zones": cfg.get("zones"), "peso": cfg.get("peso"),
            "subida_forma": cfg.get("subida_forma", 3), "prueba_w": cfg.get("prueba_w"),
            # la clave de Intervals.icu no sale nunca de aquí: solo si la hay y sus 4 últimas letras
            "intervals": {"set": bool(cfg.get("intervals_key")), "hint": (cfg.get("intervals_key") or "")[-4:] or None,
                          "sent": cfg.get("intervals_sent") or {}}}


def fetch_zones():
    """Guarda tus zonas de pulso de Garmin (si la API las da) para el entreno recomendado."""
    try:
        data = G.request("/biometric-service/heartRateZones/v2")
    except ApiError:
        return
    items = data if isinstance(data, list) else [data] if isinstance(data, dict) else []
    z = next((x for x in items if isinstance(x, dict) and x.get("sport") == "DEFAULT"), items[0] if items else None)
    if not isinstance(z, dict) or not z.get("zone2Floor"):
        return
    cfg = load_config()
    cfg["zones"] = {"z1": z.get("zone1Floor"), "z2": z.get("zone2Floor"), "z3": z.get("zone3Floor"),
                    "z4": z.get("zone4Floor"), "z5": z.get("zone5Floor"),
                    "lthr": z.get("lactateThresholdHeartRateUsed"), "source": "tus zonas de Garmin"}
    save_config(cfg)


def save_settings(body):
    cfg = load_config()

    def num(name, lo, hi, label):
        if name not in body:      # lo que no se envía se deja como está
            return
        v = body.get(name)
        if v in (None, ""):
            cfg.pop(name, None)
            return
        try:
            v = float(v)
        except (TypeError, ValueError):
            raise ApiError(f"{label}: escribe un número.", 400)
        if not lo <= v <= hi:
            raise ApiError(f"{label}: tiene que estar entre {lo} y {hi}.", 400)
        cfg[name] = v

    num("fc_max", 120, 230, "FC máxima")
    num("fc_reposo", 30, 100, "FC en reposo")
    num("ftp", 80, 600, "FTP")
    num("peso", 35, 200, "Peso")
    num("subida_forma", 0, 6, "Subida de forma por semana")
    num("prueba_w", 60, 400, "Potencia de la prueba de referencia")
    if body.get("sexo") in ("h", "m"):
        cfg["sexo"] = body["sexo"]
    save_config(cfg)
    _FIT_CACHE["key"] = None


# ---------------------------------------------------------------- pestaña Peso

SLOTS = ("desayuno", "media mañana", "comida", "merienda", "cena", "picoteo")


def _num_in(v, lo, hi, label):
    try:
        v = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        raise ApiError(f"{label}: escribe un número.", 400)
    if not lo <= v <= hi:
        raise ApiError(f"{label}: tiene que estar entre {lo} y {hi}.", 400)
    return v


def _past_day(v):
    v = str(v or date.today().isoformat())[:10]
    try:
        d = date.fromisoformat(v)
    except ValueError:
        raise ApiError("La fecha no es válida.", 400)
    if d > date.today():
        raise ApiError("Esa fecha aún no ha llegado.", 400)
    return v


def garmin_weights(con):
    """Pesajes de Garmin (kg) por día y tu altura, que sale del IMC que manda con ellos."""
    out, height = {}, None

    def walk(o):
        nonlocal height
        if isinstance(o, dict):
            w, d = o.get("weight"), o.get("calendarDate")
            if isinstance(w, (int, float)) and w > 0 and isinstance(d, str) and DATE_RE.match(d):
                kg = w / 1000 if w > 1000 else w
                out[d[:10]] = round(kg, 2)
                if isinstance(o.get("bmi"), (int, float)) and o["bmi"] > 10:
                    height = round((kg / o["bmi"]) ** 0.5, 2)
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    for (js,) in con.execute("SELECT json FROM daily WHERE dataset='weight' ORDER BY day"):
        walk(json.loads(js))
    return out, height


def weight_data():
    """Datos de la pestaña Peso: presupuesto, comidas de la semana, pesajes y platos guardados."""
    today = date.today()
    con = db()
    gw, height = garmin_weights(con)
    pes = {d: {"day": d, "kg": kg, "waist": None, "src": "garmin"} for d, kg in gw.items()}
    for d, kg, waist in con.execute("SELECT day, kg, waist FROM weights ORDER BY day"):
        if kg is not None:
            pes[d] = {"day": d, "kg": kg, "waist": waist, "src": "mano"}
        elif d in pes:
            pes[d]["waist"] = waist
        else:
            pes[d] = {"day": d, "kg": None, "waist": waist, "src": "mano"}
    pes = [pes[d] for d in sorted(pes)]
    since = (today - timedelta(days=90)).isoformat()
    spend = {}
    for d, js in con.execute("SELECT day, json FROM daily WHERE dataset='summary' AND day>=?", (since,)):
        c = json.loads(js)
        c = c.get("calories") if isinstance(c.get("calories"), dict) else {"burnedResting": c.get("bmrKilocalories"),
                                                                            "burnedActive": c.get("activeKilocalories")}
        spend[d] = (c.get("burnedResting") or 0, c.get("burnedActive") or 0)
    meals = {d: {"kcal": k or 0, "prot": p or 0}
             for d, k, p in con.execute("SELECT day, sum(kcal), sum(prot) FROM meals WHERE day>=? GROUP BY day", (since,))}
    monday = today - timedelta(days=today.weekday())
    ini = (monday - timedelta(days=7)).isoformat()
    log_ = [{"id": i, "day": d, "slot": s, "text": t, "kcal": round(k or 0), "prot": round(p or 0), "items": json.loads(j or "[]")}
            for i, d, s, t, k, p, j in con.execute(
                "SELECT id, day, slot, text, kcal, prot, json FROM meals WHERE day>=? ORDER BY day, updated", (ini,))]
    often = [{"text": t, "kcal": round(k), "n": n} for t, k, n in con.execute(
        """SELECT text, avg(kcal), count(*) n FROM meals WHERE day>=? AND text NOT LIKE 'Capricho%'
           GROUP BY lower(text) ORDER BY n DESC, max(updated) DESC LIMIT 10""", (since,))]
    foods = [{"name": n, "kcal": k, "prot": p} for n, k, p in con.execute("SELECT name, kcal, prot FROM foods ORDER BY name")]
    con.close()
    cuerpo = None
    try:
        pl = (fitness_data() or {}).get("plan")
        if pl and pl["day"] == today.isoformat() and pl["kind"] in ("descanso", "recuperacion"):
            cuerpo = pl["kind"]
    except Exception:
        log("AVISO", "Peso: no se pudo leer el estado de recuperación", exc=True)
    cfg = load_config().get("peso_plan") or {}
    con = db()
    acts = [json.loads(j) for (j,) in con.execute("SELECT json FROM activities ORDER BY day")]
    con.close()
    p = peso.plan(today.isoformat(), spend, meals, [(x["day"], x["kg"]) for x in pes if x["kg"]], cfg, cuerpo)
    wkg = None
    try:
        ftp = ((fitness_data() or {}).get("plan") or {}).get("ftp")
        wkg = stats.vatios_kilo(acts, [(x["day"], x["kg"]) for x in pes if x["kg"]], ftp, (p.get("tend") or {}).get("kg"), p["cfg"]["meta"])
    except Exception:
        log("AVISO", "Peso: no se pudieron calcular los vatios por kilo", exc=True)
    return {"plan": p, "wkg": wkg, "pesajes": pes, "altura": height, "comidas": log_, "frecuentes": often, "platos": foods, "slots": SLOTS,
            "figura": {"pesos": figura.PESOS, "cintura": figura.CINTURA, "puntos": figura.N_PUNTOS, "vertices": figura.N_VERTICES,
                        "triangulos": figura.N_TRIANGULOS}}


# ---------------------------------------------------------------- fuerza y constancia

def _strength_logs(con):
    return [{"id": i, "day": d, "rut": r, "min": m, "sens": s, "items": json.loads(j)}
            for i, d, r, m, s, j in con.execute("SELECT id, day, rut, minutes, sens, json FROM strength ORDER BY day, updated")]


def habits_data():
    """Tarjetas de fuerza, aviso de parón e inviernos."""
    today = date.today().isoformat()
    con = db()
    acts = [json.loads(j) for (j,) in con.execute("SELECT json FROM activities ORDER BY day")]
    logs = _strength_logs(con)
    pain = con.execute("SELECT count(*) FROM feelings WHERE pain=1 AND day>=?",
                       ((date.today() - timedelta(days=21)).isoformat(),)).fetchone()[0]
    con.close()
    cfg = load_config()
    rod = cfg.get("cuidar_rodilla", True)
    plan = (fitness_data() or {}).get("plan") or {}
    dia = lambda a: (a.get("startTimeLocal") or a.get("startTimeGMT") or "")[:10]
    tipo = lambda a: ((a.get("activityType") or {}).get("typeKey") or "") if isinstance(a.get("activityType"), dict) else ""
    acts = [a for a in acts if dia(a)]
    garmin_f = {dia(a) for a in acts if "strength" in tipo(a)}
    apuntadas = {x["day"] for x in logs}
    hoy = [a for a in acts if dia(a) == today and "strength" not in tipo(a)]
    est = fuerza.estado(today, garmin_f | apuntadas, plan, any(sesion.done_kind(a) in ("calidad", "tempo") for a in hoy), bool(hoy))
    prox = "B" if logs and logs[-1]["rut"] == "A" else "A"
    fase = (plan.get("malo") or {}).get("fase")
    if fase in ("malo", "vuelta", "aviso") and not est["por"].startswith("Hecha"):
        est.update(toca=False, opcional=False, por={"malo": "Mientras estés malo, nada de fuerza.",
                                                    "vuelta": "Vuelve a la fuerza cuando acabes la vuelta gradual.",
                                                    "aviso": "Hoy no: primero aclara si estás malo."}[fase])
    goal = plan.get("goal") or {}
    extra = [(x["day"], (x["min"] or 0) * 60) for x in logs if x["day"] not in garmin_f]     # la de Garmin ya está en las actividades
    bici = next((forma.sport_group(tipo(a)) for a in reversed(acts)), None)
    paron = constancia.paron({dia(a) for a in acts} | apuntadas, today, cfg.get("paron_ok"),
                             bool(fase) or (plan.get("kind") in ("descanso", "recuperacion") and plan.get("day") == today),
                             bool(pain), {"Ciclismo": "rodillo", "Carrera": "elíptica o cinta", "Natación": "natación"}.get(bici))
    if paron and fase == "malo":
        paron["silencio"] = True          # el móvil tampoco avisa mientras estás malo
    return {
        "today": today,
        "fuerza": {**est, "rodilla": rod, "rutina": fuerza.rutina(prox, logs, rod, bool(goal.get("deload"))), "descanso": fuerza.DESCANSO,
                   "progreso": fuerza.progreso(logs), "logs": [{k: x[k] for k in ("id", "day", "rut", "min", "sens")} for x in logs[-60:]],
                   "sin_reloj": sorted(d for d, _ in extra)},
        "paron": paron,
        "inviernos": constancia.inviernos([(dia(a), a.get("duration") or 0) for a in acts] + extra, today),
    }


@db_retry
def save_strength(body):
    """Guarda (o borra) una sesión de fuerza. El identificador lo pone la página: repetir no duplica."""
    sid = str(body.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9-]{8,40}", sid):
        raise ApiError("Falta el identificador de la sesión.", 400)
    if body.get("delete"):
        con = db()
        with con:
            con.execute("DELETE FROM strength WHERE id=?", (sid,))
        con.close()
        log("INFO", "Sesión de fuerza borrada")
        return habits_data()
    day, rut = _past_day(body.get("day")), body.get("rut")
    if rut not in fuerza.RUTINAS:
        raise ApiError("No conozco esa rutina.", 400)
    items = []
    for it in body.get("items") or []:
        if not isinstance(it, dict) or it.get("id") not in fuerza.E:
            continue
        n, sets = len(fuerza.E[it["id"]][6]), []
        for v in (it.get("sets") or [])[:8]:
            if v not in (None, ""):
                sets.append(round(_num_in(v, 0, 600, fuerza.E[it["id"]][0])))
        if any(sets):
            items.append({"id": it["id"], "lvl": min(max(int(it.get("lvl") or 0), 0), n - 1), "sets": sets})
    if not items:
        raise ApiError("Apunta al menos una serie.", 400)
    mins = _num_in(body.get("min") or 20, 1, 240, "Minutos")
    sens = body.get("sens") if body.get("sens") in ("facil", "bien", "duro") else "bien"
    con = db()
    with con:
        con.execute("INSERT OR REPLACE INTO strength(id, day, rut, minutes, sens, json, updated) VALUES (?,?,?,?,?,?,?)",
                    (sid, day, rut, mins, sens, json.dumps(items), time.time()))
    con.close()
    log("INFO", f"Fuerza guardada: {day}, rutina {rut}, {len(items)} ejercicios, {round(mins)} min")
    return habits_data()


def save_habits(body):
    cfg = load_config()
    if "rodilla" in body:
        cfg["cuidar_rodilla"] = bool(body["rodilla"])
    if "paron_ok" in body:       # «es a propósito»: calla hasta que haya una actividad nueva
        cfg["paron_ok"] = str(body["paron_ok"])[:10] if body["paron_ok"] else None
    save_config(cfg)
    log("INFO", "Constancia: " + ", ".join(sorted(k for k in ("rodilla", "paron_ok") if k in body)))
    return habits_data()


def own_foods():
    con = db()
    out = [{"name": n, "kcal": k, "prot": p} for n, k, p in con.execute("SELECT name, kcal, prot FROM foods")]
    con.close()
    return out


def estimate_meal(body):
    text = str(body.get("text") or "").strip()[:500]
    return alimentos.estimar(text, own_foods())


@db_retry
def save_meal(body):
    """Guarda una comida. El identificador lo pone la página, así repetir el guardado no la duplica."""
    mid = str(body.get("id") or "")
    if not re.fullmatch(r"[A-Za-z0-9-]{8,40}", mid):
        raise ApiError("Falta el identificador de la comida.", 400)
    day = _past_day(body.get("day"))
    text = str(body.get("text") or "").strip()[:500]
    if not text:
        raise ApiError("Escribe qué has comido.", 400)
    slot = body.get("slot") if body.get("slot") in SLOTS else "comida"
    est = alimentos.estimar(text, own_foods())
    kcal = est["kcal"] if body.get("kcal") in (None, "") else _num_in(body["kcal"], 0, 8000, "Calorías")
    if not est["items"] and body.get("kcal") in (None, ""):
        raise ApiError("No reconozco ningún alimento: añade las calorías a mano, por ejemplo «menú 900 kcal».", 400)
    con = db()
    with con:
        con.execute("INSERT OR REPLACE INTO meals(id, day, slot, text, kcal, prot, json, updated) VALUES (?,?,?,?,?,?,?,?)",
                    (mid, day, slot, text, kcal, est["prot"], json.dumps(est["items"], ensure_ascii=False), time.time()))
    con.close()
    log("INFO", f"Comida guardada: {day}, {slot}, {round(kcal)} kcal"
                + (f". Sin reconocer: {', '.join(est['unknown'])}" if est["unknown"] else ""))
    return weight_data()


@db_retry
def delete_meal(body):
    con = db()
    with con:
        n = con.execute("DELETE FROM meals WHERE id=?", (str(body.get("id") or ""),)).rowcount
    con.close()
    log("INFO", f"Comida borrada ({n})")
    return weight_data()


@db_retry
def save_weight(body):
    day = _past_day(body.get("day"))
    kg = None if body.get("kg") in (None, "") else _num_in(body["kg"], 35, 250, "Peso")
    waist = None if body.get("waist") in (None, "") else _num_in(body["waist"], 50, 180, "Cintura")
    con = db()
    with con:
        if kg is None and waist is None:
            con.execute("DELETE FROM weights WHERE day=?", (day,))
        else:       # lo que no se escribe se deja como estaba
            con.execute("""INSERT INTO weights(day, kg, waist, updated) VALUES (?,?,?,?) ON CONFLICT(day) DO UPDATE SET
                        kg=coalesce(excluded.kg, kg), waist=coalesce(excluded.waist, waist), updated=excluded.updated""",
                        (day, kg, waist, time.time()))
    con.close()
    log("INFO", f"Pesaje {'borrado' if kg is None and waist is None else 'guardado'}: {day}")
    return weight_data()


@db_retry
def save_food(body):
    """Tus platos: lo que la tabla no conoce, con las calorías de una ración."""
    name = re.sub(r"\s+", " ", str(body.get("name") or "")).strip()[:80]
    if len(name) < 2:
        raise ApiError("Escribe el nombre del plato.", 400)
    con = db()
    with con:
        if body.get("delete"):
            con.execute("DELETE FROM foods WHERE name=?", (name,))
        else:
            kcal = _num_in(body.get("kcal"), 0, 5000, "Calorías")
            prot = 0 if body.get("prot") in (None, "") else _num_in(body["prot"], 0, 400, "Proteína")
            con.execute("INSERT OR REPLACE INTO foods(name, kcal, prot, updated) VALUES (?,?,?,?)", (name.lower(), kcal, prot, time.time()))
    con.close()
    log("INFO", f"Plato {'borrado' if body.get('delete') else 'guardado'}: {name}")
    return weight_data()


def save_weight_plan(body):
    cfg = load_config()
    pp = dict(cfg.get("peso_plan") or {})
    for k, lo, hi, label in (("meta", 45, 200, "Meta"), ("ritmo", 0.1, 0.7, "Ritmo"), ("reparto", 60, 100, "Reparto")):
        if body.get(k) not in (None, ""):
            pp[k] = _num_in(body[k], lo, hi, label)
    if body.get("inicio"):
        try:
            pp["inicio"] = date.fromisoformat(str(body["inicio"])[:10]).isoformat()
        except ValueError:
            raise ApiError("La fecha de inicio no es válida.", 400)
    cfg["peso_plan"] = pp
    save_config(cfg)
    log("INFO", f"Plan de peso guardado: {json.dumps(pp)}")
    return weight_data()


# ---------------------------------------------------------------- enviar el entreno al Edge (Intervals.icu)

def save_intervals_key(key):
    """Comprueba la clave de Intervals.icu y la guarda. Devuelve el nombre de la cuenta."""
    key = (key or "").strip()
    if not key:
        raise ApiError("Pega tu clave de Intervals.icu antes de guardar.", 400)
    try:
        name, flags = intervals.check_key(key)
    except intervals.IntervalsError as e:
        raise ApiError(str(e).replace(key, "***"), 400 if e.status in (401, 403) else e.status)
    cfg = load_config()
    cfg["intervals_key"] = key
    save_config(cfg)
    # las opciones de Garmin de la cuenta ayudan a saber por qué un entreno no llega al Edge
    log("INFO", "Intervals.icu: clave guardada y comprobada. Opciones de Garmin de la cuenta: "
                + (", ".join(f"{k}={'sí' if v else 'no'}" for k, v in sorted(flags.items())) or "no las indica"))
    return name


def delete_intervals_key():
    cfg = load_config()
    cfg.pop("intervals_key", None)
    cfg.pop("intervals_sent", None)
    save_config(cfg)
    log("INFO", "Intervals.icu: clave quitada")


def send_workout(body):
    """Envía a Intervals.icu la versión de rodillo del entreno recomendado."""
    key = load_config().get("intervals_key")
    if not key:
        raise ApiError("Falta tu clave de Intervals.icu: ponla en Ajustes.", 400)
    plan = fitness_data().get("plan")
    if body.get("day") and plan and body["day"] != plan["day"]:
        raise ApiError("El entreno recomendado ha cambiado. Recarga la página y vuelve a enviarlo.", 409)
    try:
        event, minutes, watts = intervals.build_event(plan, body.get("minutes"), body.get("watts"))
        day = plan["day"]
        prev = (load_config().get("intervals_sent") or {}).get(day) or {}
        res, what = intervals.send(key, event, prev.get("id"))
    except intervals.IntervalsError as e:
        raise ApiError(str(e), e.status)
    res = res if isinstance(res, dict) else {}
    # Lo que ha entendido Intervals.icu: si la duración no cuadra, el entreno saldría mal en el Edge
    warn = None
    got = res.get("moving_time")
    if isinstance(got, (int, float)) and abs(got - event["moving_time"]) > 60:
        warn = f"Intervals.icu ha entendido {round(got / 60)} min en vez de {minutes}: revisa el entreno en su calendario antes de usarlo."
    errs = [str(x.get("message") or x) for x in res.get("push_errors") or [] if x]
    if errs:
        warn = "Intervals.icu no pudo pasarlo a Garmin: " + "; ".join(errs)[:300]
    cfg = load_config()
    sent = {d: v for d, v in (cfg.get("intervals_sent") or {}).items()
            if d >= (date.today() - timedelta(days=14)).isoformat()}
    sent[day] = {"id": res.get("id"), "name": event["name"], "minutes": minutes, "watts": watts,
                 "kind": plan["kind"], "at": time.time()}
    cfg["intervals_sent"] = sent
    save_config(cfg)
    log("AVISO" if warn else "INFO", f"Intervals.icu: entreno {what} para el {day}: {event['name']} (id {res.get('id')})"
                                    + (f". {warn}" if warn else ""))
    return {"ok": True, "what": what, "sent": sent[day], "warn": warn}


# ---------------------------------------------------------------- estado de forma

_FIT_CACHE = {"key": None, "val": None}


def recent_drift(acts, days=3):
    """{día: desacople o deriva de pulso más alto (%)} de los últimos días. No cuentan las sesiones
    duras (el pulso sube por las series) ni las hechas justo después de otra (ya empieza alto)."""
    since = (date.today() - timedelta(days=days)).isoformat()
    con = db()
    streams = {i: json.loads(j) for i, j in con.execute("SELECT id, json FROM streams WHERE status='ok' AND day >= ?", (since,))}
    con.close()
    out = {}
    for a in acts:
        day, s = (a.get("startTimeLocal") or "")[:10], streams.get(a.get("activityId"))
        t = (a.get("activityType") or {}).get("typeKey")
        if day < since or not s or a.get("_after") or forma._is_hard({
                "type": t, "duration": a.get("duration"), "if": a.get("intensityFactor"),
                "te_aer": a.get("aerobicTrainingEffect"), "te_ana": a.get("anaerobicTrainingEffect")}):
            continue
        if forma.sport_group(t) == "Ciclismo":
            d = sesion.decoupling(s, "power")
        elif t in ("running", "street_running", "trail_running", "track_running"):
            d = sesion.decoupling(s, "speed")
        elif t in ("elliptical", "indoor_cardio", "treadmill_running"):
            d = sesion.hr_drift(s)
        else:
            d = None
        if d is not None:
            out[day] = max(d, out.get(day, d))
    return out


def fitness_data():
    """Calcula todos los indicadores sobre el histórico completo (con caché)."""
    con = db()
    key = (con.execute("SELECT count(*), max(updated) FROM daily").fetchone(),
           con.execute("SELECT count(*), max(updated) FROM activities").fetchone(),
           json.dumps(get_settings()), date.today().isoformat(),
           con.execute("SELECT count(*), max(updated) FROM fitdata").fetchone(),
           con.execute("SELECT count(*), max(updated) FROM feelings").fetchone(),
           con.execute("SELECT count(*), max(updated) FROM streams").fetchone(),
           con.execute("SELECT count(*), max(updated) FROM sick").fetchone(), load_config().get("alarma_ok"))
    if _FIT_CACHE["key"] == key:
        con.close()
        return _FIT_CACHE["val"]
    acts = forma.mark_after_load([json.loads(j) for (j,) in con.execute("SELECT json FROM activities ORDER BY day")])
    con.close()
    episodios = load_sick()
    for a in acts:
        if malo.en_malo(episodios, (a.get("startTimeLocal") or "")[:10]):
            a["_malo"] = True

    st = get_settings()
    pre = {p["id"]: p for p in resolve_presets(all_fields())}

    def daily(pid, scale=1.0):
        if pid not in pre:
            return {}
        return {d: v * scale for d, v in series(pre[pid]["field"], "0000-01-01", "9999-12-31")}

    rhr = daily("rhr")
    hrv = daily("hrv")
    sleep = daily("sleep", pre["sleep"]["scale"] if "sleep" in pre else 1)

    # Si el reloj aún no ha sincronizado la noche, el resumen de hoy de Garmin solo trae unos
    # minutos desde las 00:00 y su «FC en reposo» es provisional (puede salir varios ppm más alta).
    # Mientras no esté el sueño de hoy, no se usa la FC en reposo de hoy.
    night_pending = night_pending_info(date.today().isoformat())
    if night_pending:
        night_pending["rhr"] = rhr.pop(date.today().isoformat(), None)
        log("INFO", "Datos de esta noche aún sin sincronizar (resumen de hoy con "
                    f"{night_pending['minutes']} min): no se usa la FC en reposo provisional de hoy "
                    f"({night_pending['rhr']})")

    if st["fc_max"]:
        hr_max, hr_max_src = st["fc_max"], "tu ajuste"
    else:
        hr_max, hr_max_src = forma.estimate_hrmax([a.get("maxHR") for a in acts])

    rhr_days = sorted(rhr)

    def rest_for(day):
        if st["fc_reposo"]:
            return st["fc_reposo"]
        lo = (date.fromisoformat(day) - timedelta(days=30)).isoformat()
        i0, i1 = bisect.bisect_left(rhr_days, lo), bisect.bisect_right(rhr_days, day)
        vals = sorted(rhr[d] for d in rhr_days[i0:i1])
        if len(vals) >= 3:
            return vals[len(vals) // 2]
        allv = sorted(rhr.values())
        return allv[len(allv) // 2] if allv else None

    # 1) TRIMP de Banister para las actividades con pulso
    computed = []
    for a in acts:
        day = (a.get("startTimeLocal") or a.get("startTimeGMT") or "")[:10]
        if not day:
            continue
        dur = a.get("duration") or a.get("movingDuration")
        t = forma.trimp_banister(dur, a.get("averageHR"), hr_max, rest_for(day), st["sexo"])
        computed.append((a, day, dur, t))

    # 2) Factor de conversión entre la carga de Garmin y el TRIMP, calibrado con tus
    #    propias actividades que tienen ambos datos
    pairs = [t / a["activityTrainingLoad"] for a, _, _, t in computed
             if t and isinstance(a.get("activityTrainingLoad"), (int, float)) and a["activityTrainingLoad"] > 5]
    if len(pairs) >= 20:
        ratio, ratio_src = statistics.median(pairs), f"calibrado con {len(pairs)} de tus actividades"
    else:
        ratio, ratio_src = 0.85, "valor por defecto (aún hay pocas actividades para calibrarlo)"

    # 3) Actividades sin pulso pero con potencia: TSS × factor TRIMP/TSS de las sesiones de la
    #    misma época (el factor depende del FTP que tuvieras configurado en Garmin).
    #    Para el resto, carga de Garmin × factor (Garmin infravalora las sesiones sin pulso).
    tss_pairs = sorted((date.fromisoformat(day).toordinal(), t / a["trainingStressScore"])
                       for a, day, _, t in computed
                       if t and isinstance(a.get("trainingStressScore"), (int, float)) and a["trainingStressScore"] > 10)
    tss_days = [p[0] for p in tss_pairs]

    def tss_ratio(day):
        if len(tss_pairs) < 20:
            return None
        o = date.fromisoformat(day).toordinal()
        i = bisect.bisect_left(tss_days, o)
        lo, hi, near = i - 1, i, []
        while len(near) < 40 and (lo >= 0 or hi < len(tss_pairs)):
            if hi >= len(tss_pairs) or (lo >= 0 and o - tss_days[lo] <= tss_days[hi] - o):
                near.append(tss_pairs[lo][1]); lo -= 1
            else:
                near.append(tss_pairs[hi][1]); hi += 1
        return statistics.median(near)

    loads, trimps, info, no_hr, estimated, est_tss = {}, {}, [], 0, 0, 0
    for a, day, dur, t in computed:
        est = False
        if t is None:
            tss, gl = a.get("trainingStressScore"), a.get("activityTrainingLoad")
            r = tss_ratio(day) if isinstance(tss, (int, float)) and tss > 0 else None
            if r is not None:
                t, est = tss * r, True
                estimated += 1
                est_tss += 1
            elif isinstance(gl, (int, float)) and gl > 0:
                t, est = gl * ratio, True
                estimated += 1
            else:
                no_hr += 1
        if t is not None:
            loads[day] = loads.get(day, 0.0) + t
            trimps[a.get("activityId")] = {"v": round(t), "est": est}
        typ = a.get("activityType") or {}
        info.append({"day": day, "type": typ.get("typeKey") if isinstance(typ, dict) else str(typ),
                     "duration": dur, "distance": a.get("distance"), "load": t,
                     "te_aer": a.get("aerobicTrainingEffect"), "te_ana": a.get("anaerobicTrainingEffect"),
                     "if": a.get("intensityFactor")})

    starts = [d for d in [min(loads) if loads else None, rhr_days[0] if rhr_days else None,
                          min(hrv) if hrv else None] if d]
    if not starts:
        val = {"rows": [], "readiness": forma.readiness([]), "acts": info, "trimps": trimps,
               "params": {}, "reliable_from": None}
    else:
        first = date.fromisoformat(min(starts))
        # VO2máx de Garmin leído de los .FIT (carrera y bici por separado)
        con = db()
        vrows = con.execute("SELECT day, sport, vo2 FROM fitdata WHERE vo2 IS NOT NULL ORDER BY day, updated").fetchall()
        con.close()
        vo2_run = {d_: v for d_, sp, v in vrows if sp == "carrera"}
        vo2_bike = {d_: v for d_, sp, v in vrows if sp == "bici"}
        rows = forma.compute(first, date.today(), loads, rhr, hrv, sleep, hr_max, vo2_run, vo2_bike)
        recent_rest = rest_for(date.today().isoformat())
        # FTP: tu ajuste, o el que usa Garmin en tu actividad con potencia más reciente (NP / IF)
        ftp, ftp_src = st.get("ftp"), "tu ajuste"
        if not ftp:
            for a in reversed(acts):
                if a.get("normPower") and (a.get("intensityFactor") or 0) > 0.3:
                    ftp, ftp_src = round(a["normPower"] / a["intensityFactor"]), "el de Garmin en tu última sesión con potencia"
                    break
        zones = st.get("zones") or forma.default_zones(hr_max)
        # Tu perfil por deporte del último año: ritmos de natación y pulso medio corriendo
        year_ago = (date.today() - timedelta(days=365)).isoformat()
        swim = []
        for a in acts:
            if (a.get("activityType") or {}).get("typeKey") == "lap_swimming" and (a.get("distance") or 0) >= 600 \
                    and (a.get("startTimeLocal") or "") >= year_ago:
                p = (a.get("movingDuration") or a.get("duration") or 0) / (a["distance"] / 100)
                if 60 <= p <= 300:
                    swim.append(p)
        runs_hr = [a["averageHR"] for a in acts
                   if (a.get("activityType") or {}).get("typeKey") in ("running", "treadmill_running", "trail_running")
                   and a.get("averageHR") and (a.get("duration") or 0) >= 1200 and (a.get("startTimeLocal") or "") >= year_ago]
        prof = {"night_pending": night_pending, "goal_ramp": st.get("subida_forma", 3),
                "feelings": recent_feelings(acts, 3), "malo": episodios, "alarma_ok": load_config().get("alarma_ok"),
                "malo_notas": recent_feelings(acts, malo.VUELTA_MAX + 1)}
        try:
            tw = test_watts(ftp)
            prof["test"] = {"watts": tw, "last": last_test_day(tw)}
        except Exception:
            log("ERROR", "Prueba de referencia: error al buscar la última", exc=True)
        if len(swim) >= 5:
            q = statistics.quantiles(swim, n=20)
            prof.update(swim_fast=q[3], swim_mid=statistics.median(swim), swim_easy=q[15])
        if len(runs_hr) >= 5:
            prof["run_hr"] = statistics.median(runs_hr)
        # Pulso de bici: tu relación pulso–potencia de las últimas semanas de bici, no tus zonas generales
        try:
            prof["bike_hr"] = forma.bike_hr_model(acts, date.today())
        except Exception:
            log("ERROR", "Relación pulso–potencia de bici: error al calcularla", exc=True)
        try:
            prof["bike_check"] = forma.bike_hr_check(acts, date.today())
        except Exception:
            log("ERROR", "Comparación de pulso real y esperado en bici: error al calcularla", exc=True)
        # Desacople o deriva de las sesiones de los últimos días: si fue alto, al día siguiente toca corta
        try:
            prof["drift"] = recent_drift(acts)
        except Exception:
            log("ERROR", "Desacople de los últimos días: error al calcularlo", exc=True)
        plan = forma.recommend(rows, info, date.today().isoformat(), zones, ftp, prof)
        if plan:
            plan["ftp_src"] = ftp_src
            try:
                plan["send"] = intervals.options(plan)      # qué se puede enviar al Edge
            except Exception:
                log("ERROR", "Entreno para el Edge: error al prepararlo", exc=True)
            try:
                plan["night"] = night_status(rows, night_pending)
            except Exception:
                log("ERROR", "Estado de los datos de esta noche: error al calcularlo", exc=True)
            try:
                save_plan(plan)
            except Exception:
                log("ERROR", "No se pudo guardar el entreno propuesto del día", exc=True)
        val = {
            "rows": rows, "readiness": forma.readiness(rows), "acts": info, "trimps": trimps, "plan": plan,
            "reliable_from": (date.fromisoformat(min(loads)) + timedelta(days=42)).isoformat() if loads else None,
            "params": {"hr_max": hr_max, "hr_max_src": hr_max_src,
                       "hr_rest": recent_rest,
                       "hr_rest_src": "tu ajuste" if st["fc_reposo"] else "mediana de tus últimos 30 días",
                       "sexo": st["sexo"], "acts_with_hr": len(trimps) - estimated,
                       "acts_estimated": estimated, "acts_est_tss": est_tss, "acts_without_hr": no_hr,
                       "ratio": round(ratio, 3), "ratio_src": ratio_src},
        }
    _FIT_CACHE.update(key=key, val=val)
    return val


def best_marks(rows):
    """Mejor valor de todo el histórico y su día: la referencia de las tarjetas de «Cómo estás»."""
    out = {}
    for k in ("ctl", "vo2_run", "vo2_bike"):
        r = max((r for r in rows if r.get(k)), key=lambda r: r[k], default=None)
        if r:
            out[k] = {"v": r[k], "day": r["day"]}
    return out


def fitness(start, end):
    f = fitness_data()
    rows = [r for r in f["rows"] if start <= r["day"] <= end]
    acts = [a for a in f["acts"] if start <= a["day"] <= end]
    return {"rows": rows, "readiness": f["readiness"], "params": f["params"],
            "reliable_from": f["reliable_from"], "weeks": forma.weekly(acts),
            "today": f["rows"][-1] if f["rows"] else None, "plan": f.get("plan"),
            "recent": f["rows"][-15:], "marks": best_marks(f["rows"])}


def all_fields():
    con = db()
    out = {}
    for (ds,) in con.execute("SELECT DISTINCT dataset FROM daily").fetchall():
        for (js,) in con.execute("SELECT json FROM daily WHERE dataset=? ORDER BY day DESC LIMIT 120", (ds,)):
            for k in flatten(json.loads(js)):
                out[f"{ds}:{k}"] = out.get(f"{ds}:{k}", 0) + 1
    con.close()
    return out


def resolve_presets(fields):
    res = []
    for p in PRESETS:
        found = None
        for cand in p["cands"]:
            ds, suffix = cand.split(":", 1)
            matches = [f for f in fields if f.startswith(ds + ":") and
                       (f.split(":", 1)[1] == suffix or f.endswith("." + suffix))]
            if matches:
                found = max(matches, key=lambda f: fields[f])
                break
        if found:
            res.append({"id": p["id"], "label": p["label"], "unit": p["unit"], "dec": p["dec"],
                        "scale": p.get("scale", 1), "grams": p.get("grams", False), "field": found})
    return res


def night_pending_info(day):
    """¿Falta la noche de ese día? Sí si Garmin aún no tiene el sueño de ese día (va por fecha de
    despertar) y el resumen diario cubre menos de 4 h: el reloj no ha sincronizado la noche.
    Devuelve {"minutes": minutos que cubre el resumen} o None."""
    con = db()
    rows = dict(con.execute("SELECT dataset, json FROM daily WHERE day=? AND dataset IN ('summary','sleep')",
                            (day,)).fetchall())
    con.close()
    if "summary" not in rows:
        return None
    sl = flatten(json.loads(rows["sleep"])) if "sleep" in rows else {}
    if sl.get("sleepTimeSeconds"):
        return None
    ms = flatten(json.loads(rows["summary"])).get("wellnessChronology.totalDurationInMillis")
    if ms is None or ms >= 4 * 3600 * 1000:
        return None
    return {"minutes": round(ms / 60000)}


def test_watts(ftp=None):
    """Potencia fija de la prueba de referencia. La primera vez sale del 70 % del FTP (redondeado a
    10 W) y se guarda: tiene que ser siempre la misma para poder comparar. Se cambia en Ajustes."""
    cfg = load_config()
    if cfg.get("prueba_w"):
        return int(cfg["prueba_w"])
    if not ftp:
        return None
    w = int(round(0.7 * ftp / 10) * 10)
    cfg["prueba_w"] = w
    save_config(cfg)
    log("INFO", f"Prueba de referencia: potencia fijada en {w} W (70 % del FTP de {ftp} W)")
    return w


def last_test_day(watts, days=120):
    """Día de la última prueba de referencia (30 min seguidos a esa potencia en bici) de los últimos 120 días."""
    if not watts:
        return None
    since = (date.today() - timedelta(days=days)).isoformat()
    con = db()
    rows = con.execute("""SELECT s.day, s.json, a.json FROM streams s JOIN activities a ON a.id = s.id
                          WHERE s.status = 'ok' AND s.day >= ? ORDER BY s.day DESC""", (since,)).fetchall()
    con.close()
    for day, sj, aj in rows:
        a = json.loads(aj)
        if forma.sport_group((a.get("activityType") or {}).get("typeKey")) != "Ciclismo":
            continue
        if sesion.find_test(json.loads(sj), watts):
            return day
    return None


def load_feelings():
    con = db()
    out = {i: {"day": d, "rpe": r, "pain": bool(p), "note": n or ""}
           for i, d, r, p, n in con.execute("SELECT id, day, rpe, pain, note FROM feelings")}
    con.close()
    return out


def load_sick():
    con = db()
    out = [{"start": s, "end": e, "skip": bool(k)} for s, e, k in con.execute("SELECT start, end, skip FROM sick ORDER BY start")]
    con.close()
    return out


@db_retry
def save_sick(body):
    """«Estoy malo» (con el día en que empezó), «Ya estoy bien», «He recaído», saltar la vuelta, o
    «no era nada» para callar una alarma."""
    que, hoy = body.get("que"), date.today()
    eps = load_sick()
    ult = eps[-1] if eps else None
    if que == "alarma_ok":
        cfg = load_config()
        cfg["alarma_ok"] = _past_day(body.get("day"))
        save_config(cfg)
        log("INFO", f"Alarma del {cfg['alarma_ok']}: dices que no estabas malo")
        return {"ok": True}
    borra, nuevo = [ult["start"]] if ult else [], None
    if que == "malo":
        desde = _past_day(body.get("desde"))
        if (hoy - date.fromisoformat(desde)).days > 60:
            raise ApiError("Elige un día de los últimos dos meses.", 400)
        # Si se pisa o se toca con otro episodio, es el mismo: se junta
        antes = (date.fromisoformat(desde) - timedelta(days=1)).isoformat()
        borra = [e["start"] for e in eps if e["end"] is None or e["end"] >= antes]
        nuevo = (min([desde] + borra), None, 0)
        msg = f"Marcado: malo desde el {nuevo[0]}"
    elif que == "bien":
        if not ult or ult["end"] is not None:
            raise ApiError("No tenías marcado que estabas malo.", 400)
        fin = (hoy - timedelta(days=1)).isoformat()
        if fin >= ult["start"]:
            nuevo, msg = (ult["start"], fin, 0), f"Marcado: recuperado (malo del {ult['start']} al {fin})"
        else:
            msg = "Quitado «Estoy malo» (marcado hoy mismo)"
    elif que in ("recaida", "saltar"):
        if not ult or ult["end"] is None:
            raise ApiError("No hay ninguna vuelta en marcha.", 400)
        nuevo = (ult["start"], None, 0) if que == "recaida" else (ult["start"], ult["end"], 1)
        msg = "Marcado: recaída, otra vez malo" if que == "recaida" else "Vuelta gradual saltada"
    else:
        raise ApiError("No entiendo la petición.", 400)
    con = db()
    with con:
        for s in borra:
            con.execute("DELETE FROM sick WHERE start=?", (s,))
        if nuevo:
            con.execute("INSERT OR REPLACE INTO sick(start, end, skip, updated) VALUES (?,?,?,?)", (*nuevo, time.time()))
    con.close()
    log("INFO", msg)
    return {"ok": True}


def recent_feelings(acts, days):
    """Lo que anotaste de las actividades de los últimos días, con el tipo de sesión que fue."""
    since = (date.today() - timedelta(days=days)).isoformat()
    fe = load_feelings()
    out = []
    for a in acts:
        f = fe.get(a.get("activityId"))
        if f and f["day"] >= since:
            out.append({**f, "done": sesion.done_kind(a)})
    return out


@db_retry
def save_feeling(body):
    """Guarda (o borra, si viene vacío) cómo te sentiste en una actividad."""
    try:
        aid = int(body.get("id"))
    except (TypeError, ValueError):
        raise ApiError("Falta la actividad.", 400)
    con = db()
    row = con.execute("SELECT day FROM activities WHERE id=?", (aid,)).fetchone()
    if not row:
        con.close()
        raise ApiError("No encuentro esa actividad.", 404)
    rpe = body.get("rpe")
    if rpe in ("", None):
        rpe = None
    else:
        try:
            rpe = int(rpe)
        except (TypeError, ValueError):
            con.close()
            raise ApiError("El esfuerzo tiene que ser un número del 1 al 10.", 400)
        if not 1 <= rpe <= 10:
            con.close()
            raise ApiError("El esfuerzo tiene que ser un número del 1 al 10.", 400)
    pain = 1 if body.get("pain") else 0
    note = str(body.get("note") or "").strip()[:300]
    with con:
        if rpe is None and not pain and not note:
            con.execute("DELETE FROM feelings WHERE id=?", (aid,))
        else:
            con.execute("INSERT OR REPLACE INTO feelings(id, day, rpe, pain, note, updated) VALUES (?,?,?,?,?,?)",
                        (aid, row[0], rpe, pain, note, time.time()))
    con.close()
    log("INFO", f"Sensaciones guardadas: actividad {aid} ({row[0]}), esfuerzo {rpe}, molestias {'sí' if pain else 'no'}")
    return {"ok": True}


def week_data(day):
    """La semana (lunes a domingo) que contiene `day`: qué tocaba, qué hiciste, carga y objetivo."""
    d = parse_day(day, date.today())
    monday = d - timedelta(days=d.weekday())
    f = fitness_data()
    rows = f.get("rows") or []
    R = {r["day"]: r for r in rows}
    days_an = sessions_data()["days"]
    con = db()
    plans = {k: json.loads(j) for k, j in con.execute("SELECT day, json FROM plans WHERE day BETWEEN ? AND ?",
                                                     (monday.isoformat(), (monday + timedelta(days=6)).isoformat()))}
    con.close()
    today = date.today()
    plan_now = f.get("plan") or {}
    episodios = load_sick()
    out = []
    for i in range(7):
        x = monday + timedelta(days=i)
        ds = x.isoformat()
        pl = plans.get(ds)
        if not pl and plan_now.get("day") == ds:
            pl = plan_now
        an = days_an.get(ds)
        out.append({"day": ds, "today": x == today, "future": x > today,
                    "malo": x <= today and malo.en_malo(episodios, ds),
                    "planned": {"kind": pl.get("kind"), "dose": pl.get("dose"), "title": pl.get("title")} if pl else None,
                    "done": {k: an.get(k) for k in ("verdict", "level", "minutes", "no_hr", "body")}
                    | {"types": [a["type"] for a in an.get("acts", [])]} if an else None,
                    "load": round(R[ds]["load"]) if R.get(ds) and R[ds].get("load") else None})
    ramp = get_settings().get("subida_forma", 3)
    goal = None
    if ramp:
        g = forma.weekly_goal(rows, min(max(monday, today if monday <= today else monday), monday + timedelta(days=6)), ramp)
        if g:
            done = sum(x["load"] or 0 for x in out if x["day"] <= today.isoformat())
            last = min(monday + timedelta(days=6), today)
            ctl_now = (R.get(last.isoformat()) or {}).get("ctl")
            goal = {"week_load": g["week_load"], "done": round(done), "ctl_start": g["ctl_start"], "ctl_goal": g["ctl_goal"],
                    "ctl_now": round(ctl_now, 1) if ctl_now is not None else None, "deload": g["deload"],
                    "status": g["status"] if monday <= today <= monday + timedelta(days=6) else
                    ("cumplido" if done >= g["week_load"] else "no_cumplido") if monday + timedelta(days=6) < today else "futura"}
    if goal and any(x["malo"] for x in out):
        goal["status"] = "malo"
    return {"monday": monday.isoformat(), "days": out, "goal": goal,
            "prev": (monday - timedelta(days=7)).isoformat(), "next": (monday + timedelta(days=7)).isoformat(),
            "is_current": monday <= today <= monday + timedelta(days=6)}


@db_retry
def save_plan(plan):
    """Guarda el entreno que se propone para su día (se sobrescribe hasta que entrenas: queda el
    último que viste antes de entrenar). Así luego se compara lo que hiciste con lo que tocaba."""
    keep = {k: plan.get(k) for k in ("day", "label", "kind", "dose", "title", "summary", "minutes", "power", "hr")}
    keep["sports"] = [{k: v.get(k) for k in ("sport", "minutes", "minutes_range", "power", "hr", "pace", "ok")}
                      for v in plan.get("sports") or []]
    g = plan.get("goal")
    keep["goal"] = {k: g.get(k) for k in ("week_load", "status", "deload")} if g else None
    con = db()
    with con:
        con.execute("INSERT OR REPLACE INTO plans(day, json, updated) VALUES (?,?,?)",
                    (plan["day"], json.dumps(keep, ensure_ascii=False), time.time()))
    con.close()


_SES_CACHE = {"key": None, "val": None}


def sessions_data():
    """Análisis de cada día con actividades del último año (con caché). Ver sesion.analyze_day."""
    f = fitness_data()
    con = db()
    key = (id(f), con.execute("SELECT count(*), max(updated) FROM streams").fetchone(),
           con.execute("SELECT count(*), max(updated) FROM plans").fetchone(),
           con.execute("SELECT count(*), max(updated) FROM feelings").fetchone())
    if _SES_CACHE["key"] == key:
        con.close()
        return _SES_CACHE["val"]
    since = date.today() - timedelta(days=STREAM_DAYS)
    ctx_since = (since - timedelta(days=120)).isoformat()
    acts = forma.mark_after_load([json.loads(j) for (j,) in
                                  con.execute("SELECT json FROM activities WHERE day >= ? ORDER BY day", (ctx_since,))])
    streams = {i: json.loads(j) for i, j in con.execute("SELECT id, json FROM streams WHERE status='ok' AND day >= ?",
                                                        (since.isoformat(),))}
    plans = {d: json.loads(j) for d, j in con.execute("SELECT day, json FROM plans")}
    con.close()
    by_day = {}
    for a in acts:
        d = (a.get("startTimeLocal") or "")[:10]
        if d >= since.isoformat():
            by_day.setdefault(d, []).append(a)
    loads = {i: v["v"] for i, v in (f.get("trimps") or {}).items()}
    feelings = load_feelings()
    con = db()
    every = [json.loads(j) for (j,) in con.execute("SELECT json FROM activities")]
    con.close()
    prior = stats.prior_bests(every)
    tw = (f.get("plan") or {}).get("ftp") and test_watts((f.get("plan") or {}).get("ftp"))
    tst = stats.tests(acts, streams, tw) if tw else []
    rows = f.get("rows") or []
    st = get_settings()
    ramp = st.get("subida_forma", 3)
    # Umbral de pulso: el último que midió Garmin; si no hay, el inicio de tu zona 5 o el 90 % de la FC máxima
    every.sort(key=lambda a: a.get("startTimeLocal") or "")
    lthr = (next((a["lactateThresholdBpm"] for a in reversed(every) if a.get("lactateThresholdBpm")), None)
            or (st.get("zones") or {}).get("z5")
            or round(0.9 * (st.get("fc_max") or forma.estimate_hrmax([a.get("maxHR") for a in every])[0] or 0)) or None)
    out = {}
    episodios = load_sick()
    for d in sorted(by_day, reverse=True):
        try:
            goal = forma.weekly_goal(rows, date.fromisoformat(d), ramp) if ramp else None
            ctx = {"all_acts": acts, "loads": loads, "goal": goal, "feelings": feelings,
                   "prior_best": prior, "test_watts": tw, "tests": tst, "every": every, "lthr": lthr,
                   "malo": malo.en_malo(episodios, d)}
            out[d] = sesion.analyze_day(d, by_day[d], streams, plans.get(d), ctx)
        except Exception as ex:
            log("ERROR", f"Análisis de sesiones: error al analizar el {d}", exc=True)
            out[d] = {"day": d, "verdict": "No se pudo analizar este día", "level": "warn", "error": repr(ex), "acts": []}
    con = db()
    done_ids = {i for (i,) in con.execute("SELECT id FROM streams")}
    con.close()
    pending = sum(1 for a in acts if (a.get("startTimeLocal") or "")[:10] >= since.isoformat()
                  and (a.get("activityType") or {}).get("typeKey") in STREAM_TYPES and a.get("activityId") not in done_ids)
    val = {"days": out, "pending": pending}
    _SES_CACHE.update(key=key, val=val)
    return val


def sessions_list():
    """Lista de días con su veredicto (sin las series)."""
    d = sessions_data()
    days = []
    for x in d["days"].values():
        item = {k: x.get(k) for k in ("day", "verdict", "level", "body", "minutes", "load", "planned", "done")}
        item["purpose"] = (x.get("purpose") or {}).get("title")
        item["acts"] = [{"type": a["type"], "minutes": a["minutes"]} for a in x.get("acts", [])]
        days.append(item)
    return {"days": days, "pending": d["pending"]}


def session_day(day):
    """Análisis completo de un día (con las series para la gráfica)."""
    x = sessions_data()["days"].get(day)
    if not x:
        raise ApiError("No hay actividades ese día.", 404)
    return x


def evolution(start, end):
    """Gráficas de «¿Sube la forma de verdad?»: eficiencia, pulso a potencia fija y desacople."""
    f = fitness_data()
    con = db()
    acts = forma.mark_after_load([json.loads(j) for (j,) in con.execute("SELECT json FROM activities ORDER BY day")])
    con.close()
    first = min(((a.get("startTimeLocal") or "")[:10] for a in acts if a.get("startTimeLocal")), default=end)
    start = max(start, first)
    ref = test_watts((f.get("plan") or {}).get("ftp")) or 140    # la misma potencia que la prueba de referencia
    days = sessions_data()["days"]
    rows = sesion.evolution(acts, days, start, end, ref)
    return {"rows": rows, "ref_watts": ref, "summary": sesion.evolution_summary(rows, ref)}


_STATS_CACHE = {"key": None, "val": None}


def stats_data():
    """Curva de potencia, tu mejor versión, pruebas de referencia, año contra año y récords."""
    f = fitness_data()
    sd = sessions_data()
    key = (id(f), id(sd))
    if _STATS_CACHE["key"] == key:
        return _STATS_CACHE["val"]
    con = db()
    acts = forma.mark_after_load([json.loads(j) for (j,) in con.execute("SELECT json FROM activities ORDER BY day")])
    streams = {i: json.loads(j) for i, j in con.execute("SELECT id, json FROM streams WHERE status='ok'")}
    con.close()
    today = date.today()
    rows = f.get("rows") or []
    ftp = (f.get("plan") or {}).get("ftp")
    tw = test_watts(ftp) or 140
    first = min((a.get("startTimeLocal") or "")[:10] for a in acts) if acts else today.isoformat()
    curve = stats.power_curve(acts, today)
    evo = sesion.evolution(acts, sd["days"], first, today.isoformat(), tw)
    val = {"curve": curve, "ftp": ftp, "test_watts": tw,
           "best": stats.best_version(evo, rows, tw, acts, today),
           "tests": stats.tests([a for a in acts if (a.get("activityId") in streams)], streams, tw),
           "years": stats.year_compare(acts, rows, today),
           "records": stats.records(acts, rows, curve, today)}
    _STATS_CACHE.update(key=key, val=val)
    return val


def night_status(rows, pending):
    """Qué hay descargado de la noche de hoy (sueño, VFC, FC en reposo) y a qué hora se descargó.

    status: "ok" (hay sueño o VFC de hoy), "pending" (el reloj aún no ha sincronizado la noche)
    o "missing" (no hay nada de esta noche, por ejemplo si dormiste sin el reloj).
    """
    today = date.today().isoformat()
    r = next((x for x in rows if x.get("day") == today), {}) or {}
    con = db()
    up = con.execute("SELECT max(updated) FROM daily WHERE day=? AND dataset IN ('sleep','hrv','summary')",
                     (today,)).fetchone()[0]
    con.close()
    out = {"day": today, "sleep": r.get("sleep"), "hrv": r.get("hrv"), "rhr": r.get("rhr"),
           "at": datetime.fromtimestamp(up).strftime("%H:%M") if up else None}
    if pending:
        out["status"] = "pending"
    elif out["sleep"] is not None or out["hrv"] is not None:
        out["status"] = "ok"
    else:
        out["status"] = "missing"
    return out


def series(field, start, end):
    ds, path = field.split(":", 1)
    con = db()
    rows = con.execute("SELECT day, json FROM daily WHERE dataset=? AND day BETWEEN ? AND ? ORDER BY day",
                       (ds, start, end)).fetchall()
    con.close()
    pts = []
    for day, js in rows:
        v = flatten(json.loads(js)).get(path)
        if v is not None:
            pts.append([day, v])
    return pts


def overview(start, end):
    fields = all_fields()
    presets = resolve_presets(fields)
    for p in presets:
        p["points"] = series(p["field"], start, end)
    return {"presets": presets, "fields": sorted(fields)}


def activities(start, end):
    con = db()
    rows = con.execute("SELECT json FROM activities WHERE day BETWEEN ? AND ? ORDER BY day DESC, id DESC",
                       (start, end)).fetchall()
    vo2 = dict(con.execute("SELECT id, vo2 FROM fitdata WHERE vo2 IS NOT NULL AND day BETWEEN ? AND ?", (start, end)).fetchall())
    con.close()
    trimps = fitness_data()["trimps"]
    out = []
    for (js,) in rows:
        a = json.loads(js)
        t = a.get("activityType") or {}
        out.append({
            "id": a.get("activityId"), "name": a.get("activityName") or "",
            "start": a.get("startTimeLocal") or a.get("startTimeGMT") or "",
            "type": t.get("typeKey") if isinstance(t, dict) else str(t),
            "distance": a.get("distance"), "duration": a.get("duration") or a.get("movingDuration"),
            "avgHR": a.get("averageHR"), "maxHR": a.get("maxHR"), "calories": a.get("calories"),
            "elev": a.get("elevationGain"), "avgSpeed": a.get("averageSpeed"),
            "load": (trimps.get(a.get("activityId")) or {}).get("v"),
            "load_est": (trimps.get(a.get("activityId")) or {}).get("est", False),
            "vo2": vo2.get(a.get("activityId")),
        })
    return out


def raw(dataset, day):
    con = db()
    if dataset == "activity":
        row = con.execute("SELECT json FROM activities WHERE id=?", (int(day),)).fetchone()
    else:
        row = con.execute("SELECT json FROM daily WHERE dataset=? AND day=?", (dataset, day)).fetchone()
    con.close()
    return json.loads(row[0]) if row else None


# ---------------------------------------------------------------- servidor web

class Handler(BaseHTTPRequestHandler):
    server_version = "GarminLocal/1.0"

    def log_message(self, fmt, *args):
        if os.environ.get("GARMIN_LOCAL_VERBOSE"):
            super().log_message(fmt, *args)

    def send_json(self, obj, status=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, msg, status=400):
        self.send_json({"error": msg}, status)

    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except ValueError:
            return {}

    def host_ok(self):
        # Solo atiende peticiones dirigidas a este ordenador
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in ("127.0.0.1", "localhost"):
            return False
        if TOKEN:
            sent = self.headers.get("X-MF-Token") or ""
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "mf_token":
                    sent = v
            return hmac.compare_digest(sent, TOKEN)
        return True

    def do_GET(self):
        if not self.host_ok():
            return self.error("Acceso no permitido", 403)
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        today = date.today().isoformat()
        start, end = q.get("start", "2000-01-01"), q.get("end", today)
        try:
            self._get(u, q, start, end, today)
        except ApiError as e:
            log("ERROR", f"GET {u.path}: {e}")
            self.error(str(e), 502 if e.status else 503)
        except (KeyError, ValueError) as e:
            log("ERROR", f"GET {u.path}: petición incorrecta: {e!r}", exc=True)
            self.error(f"Petición incorrecta: {e}")
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass   # la página se cerró o recargó antes de recibir la respuesta
        except Exception as e:
            log("ERROR", f"GET {u.path}: error inesperado", exc=True)
            self._fail(e)

    # Los datos se calculan enteros antes de empezar a responder, así que repetir es seguro
    @db_retry
    def _get(self, u, q, start, end, today):
        if u.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/status":
            self.send_json(get_status())
        elif u.path == "/api/overview":
            self.send_json(overview(start, end))
        elif u.path == "/api/series":
            self.send_json({"field": q.get("field"), "points": series(q["field"], start, end)})
        elif u.path == "/api/fitness":
            self.send_json(fitness(start, end))
        elif u.path == "/api/activities":
            self.send_json(activities(start, end))
        elif u.path == "/api/sessions":
            self.send_json(sessions_list())
        elif u.path == "/api/stats":
            self.send_json(stats_data())
        elif u.path == "/api/weight":
            self.send_json(weight_data())
        elif u.path == "/api/habits":
            self.send_json(habits_data())
        elif u.path in ("/api/figure", "/api/figure/skin", "/api/figure/relief"):
            skin = u.path != "/api/figure"
            data = figura.datos() if not skin else figura.piel() if u.path.endswith("skin") else figura.relieve()
            self.send_response(200)
            self.send_header("Content-Type", "image/jpeg" if skin else "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif u.path == "/api/week":
            self.send_json(week_data(q.get("day", "")))
        elif u.path == "/api/evolution":
            self.send_json(evolution(start, end))
        elif u.path == "/api/session":
            self.send_json(session_day(q.get("day", "")))
        elif u.path == "/api/raw":
            self.send_json(raw(q.get("dataset", ""), q.get("day", "")))
        elif u.path.startswith("/api/activity/") and u.path.endswith("/download"):
            aid = int(u.path.split("/")[3])
            data, headers = G.request(f"/download-service/files/activity/{aid}", binary=True)
            ctype = headers.get("Content-Type") or "application/zip"
            ext = ".fit" if "fit" in ctype.lower() else ".zip"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Disposition", f'attachment; filename="actividad_{aid}{ext}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif u.path == "/api/update/check":
            self.send_json(check_update())
        elif u.path == "/api/export":
            data = export_backup()
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="garmin-local-copia-{today}.zip"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif u.path == "/api/log":
            body = read_log().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif u.path == "/api/probe":
            path = q.get("path", "")
            if not path.startswith("/") or "//" in path:
                return self.error("Escribe una ruta que empiece por /")
            self.send_json({"path": path, "result": G.request(path)})
        else:
            self.error("No encontrado", 404)

    def _fail(self, e):
        try:
            self.error(f"Error inesperado: {e!r}. Queda anotado en datos/registro.log.", 500)
        except Exception:
            pass

    def do_POST(self):
        if not self.host_ok():
            return self.error("Acceso no permitido", 403)
        u = urlparse(self.path)
        if u.path == "/api/import":
            n = int(self.headers.get("Content-Length") or 0)
            if not 0 < n <= 500 * 1024 * 1024:
                return self.error("Archivo vacío o demasiado grande.")
            try:
                done = import_backup(self.rfile.read(n))
                log("INFO", f"Copia importada: {', '.join(done)}")
                self.send_json({"ok": True, "imported": done})
            except ApiError as e:
                log("ERROR", f"Importar copia: {e}")
                self.error(str(e), e.status or 400)
            except Exception as e:
                log("ERROR", "Importar copia: error inesperado", exc=True)
                self._fail(e)
            return
        body = self.read_body()
        try:
            if u.path == "/api/key":
                key = (body.get("key") or "").strip()
                if not key:
                    return self.error("Pega tu clave antes de guardar.")
                cfg = load_config()
                cfg["api_key"] = key
                save_config(cfg)
                G.reset()
                G.get_token()
                self.send_json({"ok": True})
            elif u.path == "/api/key/delete":
                cfg = load_config()
                cfg.pop("api_key", None)
                save_config(cfg)
                G.reset()
                self.send_json({"ok": True})
            elif u.path == "/api/update":
                self.send_json({"ok": True, "changed": apply_update()})
            elif u.path in ("/api/restart", "/api/close"):
                # La cabecera propia impide que otra página web lo pida desde el navegador
                if not self.headers.get("X-Garmin-Local"):
                    return self.error("Acceso no permitido", 403)
                if u.path == "/api/close" and os.path.normcase(body.get("data") or "") != os.path.normcase(DATA_DIR):
                    return self.error("Es otro Garmin Local, con otros datos.", 409)
                done = stop_server(restart=u.path == "/api/restart")
                log("INFO", "Reinicio pedido desde la página" if RUN["restart"] else "Se cierra: se ha abierto otra ventana de Garmin Local")
                self.send_json(done)
            elif u.path == "/api/feeling":
                self.send_json(save_feeling(body))
            elif u.path == "/api/food/estimate":
                self.send_json(estimate_meal(body))
            elif u.path == "/api/strength":
                self.send_json(save_strength(body))
            elif u.path == "/api/sick":
                self.send_json(save_sick(body))
            elif u.path == "/api/habits":
                self.send_json(save_habits(body))
            elif u.path == "/api/meal":
                self.send_json(save_meal(body))
            elif u.path == "/api/meal/delete":
                self.send_json(delete_meal(body))
            elif u.path == "/api/food":
                self.send_json(save_food(body))
            elif u.path == "/api/weight":
                self.send_json(save_weight(body))
            elif u.path == "/api/weight/plan":
                self.send_json(save_weight_plan(body))
            elif u.path == "/api/intervals/key":
                name = save_intervals_key(body.get("key"))
                self.send_json({"ok": True, "name": name, "settings": get_settings()})
            elif u.path == "/api/intervals/key/delete":
                delete_intervals_key()
                self.send_json({"ok": True, "settings": get_settings()})
            elif u.path == "/api/intervals/send":
                self.send_json(send_workout(body))
            elif u.path == "/api/settings":
                save_settings(body)
                self.send_json({"ok": True, "settings": get_settings()})
            elif u.path == "/api/sync":
                start_sync(body)
                self.send_json({"ok": True})
            else:
                self.error("No encontrado", 404)
        except ApiError as e:
            log("ERROR", f"POST {u.path}: {e}")
            self.error(str(e), e.status if e.status in (400, 409) else 502)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:
            log("ERROR", f"POST {u.path}: error inesperado", exc=True)
            self._fail(e)


def main():
    db().close()
    again = os.environ.pop("GARMIN_LOCAL_REINICIO", None)
    before = None if again else close_previous(PORT)
    if before == "sigue":
        log("AVISO", f"Ya había otro Garmin Local en marcha en el puerto {PORT} y no se ha cerrado: se usa otro puerto")
        print("OJO: hay otra ventana de Garmin Local abierta, seguramente de una versión anterior. Ciérrala.")
    server = None
    for port in range(PORT, PORT + 10):
        for _ in range(12 if port == PORT and (again or before == "cerrado") else 1):   # el puerto tarda un poco en soltarse
            try:
                server = Server((HOST, port), Handler)
                break
            except OSError:
                time.sleep(0.25)
        if server:
            break
    if not server:
        print(f"No hay ningún puerto libre entre {PORT} y {PORT + 9}.")
        sys.exit(1)
    RUN["server"] = server
    url = f"http://localhost:{server.server_address[1]}/"
    log("INFO", f"Aplicación {'reiniciada' if again else 'iniciada'} ({PLATFORM}{f' 1.0.{BUILD}' if BUILD else ''}, "
                f"Python {sys.version.split()[0]}) en {url}")
    print("Garmin Local en marcha:", url)
    print("Deja esta ventana abierta mientras lo uses. Para cerrarlo, pulsa Ctrl+C.")
    t = threading.Timer(5, daily_copy)      # la copia del día, sin retrasar el arranque
    t.daemon = True
    t.start()
    if not again and not os.environ.get("GARMIN_LOCAL_NO_BROWSER"):
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
        server.server_close()
        if RUN["restart"]:                  # la versión nueva, en esta misma ventana
            print("Reiniciando…")
            sys.exit(subprocess.call([sys.executable, os.path.join(HERE, "app.py")],
                                     env={**os.environ, "GARMIN_LOCAL_REINICIO": "1"}))
        print("Cerrado: se ha abierto otra ventana de Garmin Local.")
    except KeyboardInterrupt:
        print("\nCerrado.")


if __name__ == "__main__":
    main()
