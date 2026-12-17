"""Enviar al ciclocomputador el entreno recomendado, a través de Intervals.icu.

La Personal API de Garmin es de solo lectura: no deja crear entrenos. Intervals.icu sí puede
(tiene permiso de Garmin para ello): la app crea el entreno en su calendario y, si en la conexión
con Garmin está marcada «Upload planned workouts», él lo pasa a Garmin Connect y de ahí llega al
Edge al sincronizar. Solo sube los de los 7 días siguientes.

Solo la versión de rodillo: cada paso lleva sus vatios y el Edge, en modo ERG, pone la resistencia.
Formato del entreno: el texto de Intervals.icu («- Bloque 10m 230w», repeticiones «Main Set 3x»).
"""
import base64
import http.client
import json
import math
import os
import ssl
import urllib.error
import urllib.request

BASE = os.environ.get("INTERVALS_API_BASE", "https://intervals.icu").rstrip("/")
VOLUME = ("recuperacion", "suave", "aerobico", "larga")   # sesiones de un solo bloque: la duración se puede cambiar


class IntervalsError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


# ---------------------------------------------------------------- el entreno

def _r5(x):
    return int(5 * round(x / 5))


def _low(lo, hi):
    """Parte baja del rango, en múltiplos de 5 y un poco por encima del mínimo: en ERG la potencia
    baila 1–2 W y, justo en el mínimo, la mitad de la sesión contaría como por debajo."""
    return min(int(5 * math.ceil((lo + 2) / 5)), hi)


def rodillo(plan):
    """La versión de rodillo del entreno recomendado, si la hay y tiene potencia."""
    v = next((s for s in (plan or {}).get("sports") or [] if s.get("sport") == "Rodillo"), None)
    return v if v and v.get("ok", True) and v.get("power") and v.get("minutes") else None


def options(plan):
    """Qué se puede enviar y con qué valores de partida, o None (descanso, sin FTP…).

    Vatios: en las sesiones de volumen, la parte baja del rango (es fácil pasarse y la base sale
    igual); en las de series, el centro. Minutos: los del plan (el centro si es un rango); en las
    de series los marca la estructura."""
    v, ftp = rodillo(plan), (plan or {}).get("ftp")
    if not v or not ftp:
        return None
    lo, hi = v["power"]
    if plan.get("is_test"):
        return {"watts": lo, "lo": lo, "hi": hi, "minutes": 45, "edit_minutes": False, "edit_watts": False}
    vol = plan["kind"] in VOLUME
    m = v["minutes"]
    out = {"watts": _low(lo, hi) if vol else round((lo + hi) / 2), "lo": lo, "hi": hi, "edit_watts": True, "edit_minutes": vol}
    out["minutes"] = _r5(sum(m) / 2) if vol else total_minutes(blocks(plan, None, out["watts"]))
    return out


def blocks(plan, minutes, watts):
    """El entreno por bloques: [(título, repeticiones, [(segundos, vatios, texto)])]."""
    kind, ftp, w = plan["kind"], plan["ftp"], int(round(watts))

    def p(x):
        return _r5(ftp * x)

    if plan.get("is_test"):
        return [("Warmup", 1, [(240, _r5(w * .75), "Calentamiento"), (180, _r5(w * .85), "Calentamiento"),
                               (180, _r5(w * .95), "Calentamiento")]),
                ("Main Set", 1, [(1800, w, "Prueba de referencia")]),
                ("Cooldown", 1, [(300, p(.5), "Soltar")])]
    if kind in VOLUME:
        soft = min(p(.5), w)
        if kind == "recuperacion":
            warm = [(300, _r5(w * .9), "Calentamiento")]
        else:
            warm = [(240, min(p(.5), w), "Calentamiento"), (180, min(p(.57), w), "Calentamiento"),
                    (180, min(_r5(w * .95), w), "Calentamiento")]
        main = int(minutes) * 60 - sum(s[0] for s in warm) - 300
        # textos sin números: Intervals.icu lee los números sueltos como parte del paso
        name = {"recuperacion": "Muy suave", "suave": "Constante y suave"}.get(kind, "Fondo constante")
        return [("Warmup", 1, warm), ("Main Set", 1, [(main, w, name)]), ("Cooldown", 1, [(300, soft, "Soltar")])]
    if kind in ("umbral", "vo2"):
        n, on, off = (3, 600, 300) if kind == "umbral" else (5, 240, 240)
        easy = p(.5)
        return [("Warmup", 1, [(480, p(.55), "Calentamiento")]),
                ("Main Set", 3, [(30, p(.95), "Acelera"), (60, p(.5), "Suave")]),
                ("Warmup", 1, [(150, p(.6), "Prepara el primer bloque")]),
                ("Main Set", n, [(on, w, "Bloque fuerte"), (off, easy, "Recupera")]),
                ("Cooldown", 1, [(600, easy, "Soltar")])]
    raise IntervalsError("Este entreno no se puede enviar al rodillo.", 400)


def total_minutes(bl):
    return round(sum(n * sum(s[0] for s in st) for _, n, st in bl) / 60)


def _dur(sec):
    m, s = divmod(int(sec), 60)
    return f"{m}m{s:02d}" if m and s else f"{m}m" if m else f"{s}s"


def to_text(bl, intro=""):
    """El entreno en el formato de texto de Intervals.icu. El primer párrafo es la descripción."""
    out = [intro.strip(), ""] if intro.strip() else []
    for title, n, steps in bl:
        out.append(f"{title} {n}x" if n > 1 else title)
        out += [f"- {text} {_dur(sec)} {w}w" for sec, w, text in steps]
        out.append("")
    return "\n".join(out).strip() + "\n"


def build_event(plan, minutes=None, watts=None):
    """Evento de calendario para Intervals.icu. Devuelve (evento, minutos, vatios)."""
    opt = options(plan)
    if not opt:
        raise IntervalsError("Hoy no hay sesión de rodillo con potencia que enviar (descanso, o falta tu FTP en Ajustes).", 400)
    w = opt["watts"] if watts is None or not opt["edit_watts"] else watts
    m = opt["minutes"] if minutes is None or not opt["edit_minutes"] else minutes
    try:
        w, m = int(round(float(w))), int(round(float(m)))
    except (TypeError, ValueError):
        raise IntervalsError("Los vatios y los minutos tienen que ser números.", 400)
    # margen amplio, pero sin dejar enviar una errata (2300 W, 800 min)
    top = round(plan["ftp"] * 1.3)
    if not 50 <= w <= top:
        raise IntervalsError(f"Vatios: tienen que estar entre 50 y {top}.", 400)
    if not 20 <= m <= 300:
        raise IntervalsError("Minutos: tienen que estar entre 20 y 300.", 400)
    bl = blocks(plan, m, w)
    m = total_minutes(bl)
    intro = f"{plan['title']} de MyFitness. {plan.get('summary') or ''}".strip()
    return {"category": "WORKOUT", "type": "Ride", "indoor": True,
            "start_date_local": f"{plan['day']}T00:00:00",
            "name": f"{plan['title']} {m} min · {w} W",
            "description": to_text(bl, intro), "moving_time": m * 60,
            "external_id": f"myfitness-{plan['day']}"}, m, w


# ---------------------------------------------------------------- la conexión

def _fetch_root_cert():
    """Windows: a Python le puede faltar el certificado raíz del sitio (ya pasó con GitHub). Una
    visita con PowerShell, sin enviar ninguna clave, hace que Windows lo descargue a su almacén."""
    import subprocess
    script = ("$ProgressPreference='SilentlyContinue';"
              "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12;"
              f"try{{Invoke-WebRequest -UseBasicParsing -Uri '{BASE}/' -TimeoutSec 20 | Out-Null}}catch{{}}")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], capture_output=True,
                       timeout=45, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass


def _open(req, timeout):
    """urlopen con un segundo intento si en Windows falta el certificado raíz."""
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError:
        raise
    except urllib.error.URLError as e:
        if not (isinstance(e.reason, ssl.SSLCertVerificationError) and os.name == "nt"):
            raise
    _fetch_root_cert()
    return urllib.request.urlopen(req, timeout=timeout, context=ssl.create_default_context())


def _call(key, method, path, body=None, timeout=30):
    auth = base64.b64encode(f"API_KEY:{key}".encode("utf-8")).decode("ascii")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method, headers={
        "Authorization": "Basic " + auth, "Accept": "application/json", "User-Agent": "garmin-local/1.0",
        **({"Content-Type": "application/json; charset=utf-8"} if data else {})})
    try:
        with _open(req, timeout) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        try:
            detail = e.read()[:300].decode("utf-8", "replace").strip()
        except Exception:
            detail = ""
        if detail.startswith("<"):
            detail = ""
        if e.code in (401, 403):
            raise IntervalsError("Intervals.icu no acepta la clave. Cópiala otra vez de Settings → Developer Settings "
                                 "y guárdala en Ajustes.", e.code)
        if e.code == 429:
            raise IntervalsError("Intervals.icu limita las peticiones. Espera un minuto y vuelve a intentarlo.", 429)
        if e.code >= 500:
            raise IntervalsError(f"Intervals.icu no responde ahora mismo (error {e.code}). Inténtalo en un rato.", e.code)
        raise IntervalsError(f"Intervals.icu respondió {e.code}" + (f": {detail}" if detail else "."), e.code)
    except urllib.error.URLError as e:
        raise IntervalsError(f"No se pudo conectar con Intervals.icu ({e.reason}). Revisa tu conexión a internet.", 0)
    except (OSError, http.client.HTTPException) as e:
        raise IntervalsError(f"Se cortó la conexión con Intervals.icu ({e.__class__.__name__}).", 0)
    if not raw.strip():
        return None
    try:
        return json.loads(raw)
    except ValueError:
        raise IntervalsError("Intervals.icu devolvió una respuesta que no se entiende.", 502)


def check_key(key):
    """Comprueba la clave. Devuelve (nombre, {opciones de Garmin sí/no que cuente la cuenta})."""
    a = _call(key, "GET", "/api/v1/athlete/0")
    a = a if isinstance(a, dict) else {}
    flags = {k: v for k, v in a.items() if "garmin" in k.lower() and isinstance(v, bool)}
    return a.get("name") or "", flags


def send(key, event, known_id=None):
    """Crea el entreno en el calendario, o lo cambia si ya se envió uno para ese día (desde este
    equipo o desde el otro). Devuelve (respuesta, "creado" | "cambiado")."""
    day, eid = event["start_date_local"][:10], None
    items = _call(key, "GET", f"/api/v1/athlete/0/events?oldest={day}&newest={day}")
    for it in items if isinstance(items, list) else []:
        if isinstance(it, dict) and it.get("id") and (
                it.get("external_id") == event["external_id"] or (known_id and it["id"] == known_id)):
            eid = it["id"]
            break
    if eid:
        return _call(key, "PUT", f"/api/v1/athlete/0/events/{eid}", event) or {"id": eid}, "cambiado"
    return _call(key, "POST", "/api/v1/athlete/0/events", event) or {}, "creado"
