"""Análisis de cada sesión: qué tal fue, comparado con lo que tocaba y contigo mismo.

1) Del .FIT de cada actividad se sacan el pulso, la potencia, la velocidad y la cadencia
   segundo a segundo, y se guardan como medias de 10 s de tiempo en movimiento (las pausas
   de más de 15 s no cuentan). Solo se guarda eso, no el archivo.
2) Con esa serie, el resumen de Garmin, el entreno que la app proponía ese día y tus sesiones
   anteriores se valora cada día: si cumpliste lo que tocaba, cómo respondió el cuerpo
   (desacople aeróbico, pulso frente al esperado, eficiencia) y qué aportó (carga, zonas).
Todas las fórmulas están en «Cómo se calcula» de la aplicación.
"""
import math
import struct
from datetime import date, timedelta

import forma

VERSION = 1          # sube si cambia lo que se guarda de cada .FIT (se vuelven a leer)
BIN = 10             # segundos por punto de la serie
PAUSE_GAP = 15       # un hueco de más de 15 s entre registros es una pausa

# ---------------------------------------------------------------- lectura del .FIT

_REC = 20            # mensaje «record» del protocolo FIT
_REC_FIELDS = {253: "ts", 3: "hr", 7: "power", 6: "speed", 73: "espeed", 4: "cad"}
_SCALE = {"speed": 1000.0, "espeed": 1000.0}
_INVALID = {1: 0xFF, 2: 0xFFFF, 4: 0xFFFFFFFF}
_FMT = {1: "B", 2: "H", 4: "I"}


def read_records(fit):
    """Registros segundo a segundo del .FIT: lista de {ts, hr, power, speed, cad}.

    Lee el protocolo FIT directamente (cabeceras normales y de marca de tiempo comprimida,
    campos de desarrollador, orden de bytes de cada mensaje). Lanza ValueError si el archivo
    no es un .FIT válido.
    """
    if len(fit) < 14 or fit[8:12] != b".FIT":
        raise ValueError("no es un archivo .FIT")
    hsize = fit[0]
    end = min(len(fit), hsize + struct.unpack_from("<I", fit, 4)[0])
    p, defs, last_ts, out = hsize, {}, None, []
    try:
        _parse(fit, p, end, defs, last_ts, out)
    except (struct.error, IndexError):
        if not out:                      # archivo cortado antes de tener datos
            raise ValueError("archivo .FIT incompleto")
    return out


def _parse(fit, p, end, defs, last_ts, out):
    """Recorre los mensajes del .FIT y añade a out los registros (ver read_records)."""
    while p < end:
        h = fit[p]
        p += 1
        comp_ts = None
        if h & 0x80:                       # cabecera de marca de tiempo comprimida
            local, is_def, dev = (h >> 5) & 3, False, False
            off = h & 0x1F
            if last_ts is not None:
                comp_ts = (last_ts & ~0x1F) + off
                if off < (last_ts & 0x1F):
                    comp_ts += 0x20
                last_ts = comp_ts
        else:
            local, is_def, dev = h & 0x0F, bool(h & 0x40), bool(h & 0x20)
        if is_def:
            arch = fit[p + 1]
            gnum = struct.unpack_from(">H" if arch else "<H", fit, p + 2)[0]
            nf = fit[p + 4]
            p += 5
            fields = []
            for _ in range(nf):
                fields.append((fit[p], fit[p + 1]))
                p += 3
            devsize = 0
            if dev:
                nd = fit[p]
                p += 1
                for _ in range(nd):
                    devsize += fit[p + 1]
                    p += 3
            defs[local] = (gnum, fields, ">" if arch else "<", devsize)
            continue
        if local not in defs:
            raise ValueError("mensaje sin definición")
        gnum, fields, end_, devsize = defs[local]
        q = p
        rec = {} if gnum == _REC else None
        for num, size in fields:
            if num == 253 and size == 4:   # cualquier mensaje con marca de tiempo la actualiza
                ts = struct.unpack_from(end_ + "I", fit, q)[0]
                if ts != 0xFFFFFFFF:
                    last_ts = ts
                    if rec is not None:
                        rec["ts"] = ts
            elif rec is not None and num in _REC_FIELDS and size in _FMT:
                v = struct.unpack_from(end_ + _FMT[size], fit, q)[0]
                if v != _INVALID[size]:
                    key = _REC_FIELDS[num]
                    rec[key] = v / _SCALE[key] if key in _SCALE else v
            q += size
        p += sum(s for _, s in fields) + devsize
        if rec is not None:
            if "ts" not in rec and comp_ts is not None:
                rec["ts"] = comp_ts
            if "ts" in rec:
                if "espeed" in rec:
                    rec["speed"] = rec.pop("espeed")
                out.append(rec)


def series(records):
    """Medias de 10 s de tiempo en movimiento: {"hr": [...], "power": [...], "speed": [...], "cad": [...]}.

    Las pausas (huecos de más de 15 s entre registros) se quitan. Velocidad en km/h.
    """
    recs = sorted((r for r in records if "ts" in r), key=lambda r: r["ts"])
    if not recs:
        return None
    t, prev = 0, recs[0]["ts"]
    bins = {}
    for r in recs:
        gap = r["ts"] - prev
        if 0 < gap <= PAUSE_GAP:
            t += gap
        prev = r["ts"]
        b = bins.setdefault(t // BIN, {"hr": [], "power": [], "speed": [], "cad": []})
        for k in b:
            if r.get(k) is not None:
                b[k].append(r[k])
    n = max(bins) + 1
    out = {k: [] for k in ("hr", "power", "speed", "cad")}
    for i in range(n):
        b = bins.get(i)
        for k in out:
            vals = b[k] if b else []
            if not vals:
                out[k].append(None)
            elif k == "speed":
                out[k].append(round(sum(vals) / len(vals) * 3.6, 1))
            else:
                out[k].append(round(sum(vals) / len(vals)))
    for k in list(out):            # sin ningún dato: fuera
        if all(v is None for v in out[k]):
            out[k] = None
    out["bin"] = BIN
    out["seconds"] = t
    return out


# ---------------------------------------------------------------- utilidades

SPORT_VERSION = {   # deporte de Garmin → versión del entreno con la que se compara
    "indoor_cycling": "Rodillo", "virtual_ride": "Rodillo",
    "cycling": "Bici", "road_biking": "Bici", "gravel_cycling": "Bici", "mountain_biking": "Bici",
    "elliptical": "Elíptica", "indoor_cardio": "Elíptica",
    "running": "Carrera", "street_running": "Carrera", "trail_running": "Carrera", "track_running": "Carrera",
    "treadmill_running": "Cinta",
    "lap_swimming": "Natación", "open_water_swimming": "Natación",
}
SPORT_NAME = {"Rodillo": "Rodillo", "Bici": "Bici", "Elíptica": "Elíptica", "Carrera": "Carrera",
              "Cinta": "Cinta", "Natación": "Natación"}
KIND_NAME = {"descanso": "descanso", "recuperacion": "recuperación", "suave": "rodaje suave",
             "aerobico": "zona 2", "larga": "salida larga", "umbral": "umbral", "vo2": "VO2máx"}
LEVELS = {"ok": 0, "warn": 1, "bad": 2}


def _type(a):
    t = a.get("activityType") or {}
    return t.get("typeKey") if isinstance(t, dict) else str(t)


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def _pct(n, d):
    return round(100 * n / d) if d else None


def _es(v, dec=0):
    return f"{v:.{dec}f}".replace(".", ",")


def _fmt_min(sec):
    return f"{round(sec / 60)} min"


def _pace(sec_per_100):
    m, s = divmod(round(sec_per_100), 60)
    return f"{m}:{s:02d}"


def _middle(n, seconds):
    """Índices de la parte central: sin los 10 primeros min ni los 5 últimos (sesiones de 40 min o más)."""
    if seconds >= 40 * 60:
        return range(600 // BIN, max(600 // BIN, n - 300 // BIN))
    return range(min(n, 300 // BIN), n)


def decoupling(s, out_key):
    """Desacople aeróbico (Friel): cuánto baja la relación salida/pulso en la segunda mitad.

    Parte central de la sesión (sin calentamiento ni vuelta a la calma), dividida en dos mitades;
    EF = media de la salida (vatios o km/h) / media del pulso en cada mitad;
    desacople = (EF1 − EF2) / EF1 × 100. Solo en sesiones constantes de 40 min o más.
    """
    hr, out = s.get("hr"), s.get(out_key)
    if not hr or not out or s.get("seconds", 0) < 40 * 60:
        return None
    idx = [i for i in _middle(len(hr), s["seconds"]) if hr[i] and out[i] is not None]
    if len(idx) < 120:            # al menos 20 min útiles
        return None
    vals = [out[i] for i in idx]
    m = _mean(vals)
    if not m:
        return None
    # Constante: variación de la salida por bloques de 1 min por debajo del 15 %
    blocks = [_mean(vals[i:i + 6]) for i in range(0, len(vals) - 5, 6)]
    sd = math.sqrt(sum((b - m) ** 2 for b in blocks) / len(blocks)) if blocks else 0
    if m <= 0 or sd / m > 0.15:
        return None
    half = len(idx) // 2
    a, b = idx[:half], idx[half:]
    ef1 = _mean([out[i] for i in a]) / _mean([hr[i] for i in a])
    ef2 = _mean([out[i] for i in b]) / _mean([hr[i] for i in b])
    return round((ef1 - ef2) / ef1 * 100, 1) if ef1 else None


def hr_drift(s):
    """Deriva de pulso, para lo que no mide potencia ni velocidad (elíptica, cinta, cardio): cuánto
    sube el pulso medio de la segunda mitad de la parte central frente a la primera, en %.
    Solo tiene sentido si mantuviste el mismo esfuerzo; sesiones de 40 min o más."""
    hr = s.get("hr") if s else None
    if not hr or s.get("seconds", 0) < 40 * 60:
        return None
    idx = [i for i in _middle(len(hr), s["seconds"]) if hr[i]]
    if len(idx) < 120:
        return None
    half = len(idx) // 2
    h1, h2 = _mean([hr[i] for i in idx[:half]]), _mean([hr[i] for i in idx[half:]])
    return round((h2 - h1) / h1 * 100, 1) if h1 else None


def in_range(s, key, lo, hi):
    """% del tiempo de la parte central dentro, por debajo y por encima del rango [lo, hi]."""
    vals = s.get(key) if s else None
    if not vals or (lo is None and hi is None):
        return None
    idx = [i for i in _middle(len(vals), s.get("seconds", 0)) if vals[i] is not None]
    if key == "power":            # sin pedalear (0 W) no cuenta para el rango
        idx = [i for i in idx if vals[i] > 0]
    if len(idx) < 30:
        return None
    below = sum(1 for i in idx if lo is not None and vals[i] < lo)
    above = sum(1 for i in idx if hi is not None and vals[i] > hi)
    n = len(idx)
    return {"in": _pct(n - below - above, n), "below": _pct(below, n), "above": _pct(above, n),
            "lo": lo, "hi": hi, "key": key}


def done_kind(a):
    """Qué tipo de sesión fue. Con potencia (bici), por el factor de intensidad (IF): 0,88 o más =
    calidad, 0,80–0,88 = tempo, menos de 0,60 = suave, y en medio zona 2 (las zonas de pulso de Garmin salen de correr y
    en bici marcan de menos). Sin potencia, por el efecto anaeróbico y el tiempo en zonas de pulso."""
    ifac = a.get("intensityFactor") or 0
    an = a.get("anaerobicTrainingEffect") or 0
    if ifac:
        return ("calidad" if ifac >= 0.88 or an >= 2.0 else "tempo" if ifac >= 0.80
                else "suave" if ifac < 0.6 else "aerobico")
    zs = [a.get(f"hrTimeInZone_{i}") or 0 for i in range(1, 6)]
    tot = sum(zs) or (a.get("duration") or 0)
    high = (zs[3] + zs[4]) / tot if tot else 0
    if an >= 2.0 or high >= 0.15:
        return "calidad"
    low = zs[0] / tot if tot else 0
    if low >= 0.7:
        return "suave"
    if tot and zs[2] / tot >= 0.4:
        return "tempo"
    return "aerobico"


TEST_MIN = 30            # prueba de referencia: minutos seguidos a su potencia
TEST_MEAN_TOL = 0.03     # la media del bloque, a ±3 % de la potencia de la prueba
TEST_BIN_TOL = 0.08      # y el 85 % de los tramos de 10 s, a ±8 %


def find_test(s, watts):
    """Busca en una sesión de bici (serie de 10 s) 30 min seguidos a la potencia de la prueba: media
    a ±3 % y el 85 % de los tramos de 10 s a ±8 %. Devuelve el resultado o None.
    Resultado: pulso medio de los minutos 10–30 del bloque (el pulso ya estabilizado), desacople
    del bloque (sesion.decoupling sobre sus dos mitades) y potencia media."""
    p, hr = (s or {}).get("power"), (s or {}).get("hr")
    if not p or not hr or not watts:
        return None
    n = TEST_MIN * 60 // BIN
    for start in range(0, len(p) - n + 1, 6):
        win = p[start:start + n]
        if any(v is None for v in win):
            continue
        m = sum(win) / n
        if abs(m - watts) / watts > TEST_MEAN_TOL:
            continue
        if sum(1 for v in win if abs(v - watts) / watts <= TEST_BIN_TOL) < 0.85 * n:
            continue
        hrs = [hr[i] for i in range(start + 60, start + n) if hr[i]]
        if len(hrs) < 90:
            return None
        h1 = [(p[i], hr[i]) for i in range(start, start + n // 2) if hr[i]]
        h2 = [(p[i], hr[i]) for i in range(start + n // 2, start + n) if hr[i]]
        ef1 = sum(x for x, _ in h1) / sum(y for _, y in h1)
        ef2 = sum(x for x, _ in h2) / sum(y for _, y in h2)
        return {"power": round(m), "hr": round(sum(hrs) / len(hrs)),
                "decoupling": round((ef1 - ef2) / ef1 * 100, 1), "start_min": start * BIN // 60}
    return None



# ---------------------------------------------------------------- para qué sirvió

# Franjas de intensidad: % del umbral de pulso (casi las de Friel) o de la FTP en bici (Coggan)
BANDS = ("recuperacion", "base", "tempo", "umbral", "vo2")
HR_CUT = (0.75, 0.87, 0.95, 1.03)
PW_CUT = (0.55, 0.76, 0.91, 1.06)
DOSE = {"base": 40, "tempo": 25, "umbral": 15, "vo2": 8}      # minutos que ya son un estímulo claro
BAND_NAME = {"recuperacion": "Muy suave", "base": "Base", "tempo": "Tempo", "umbral": "Umbral", "vo2": "VO2máx"}
USE_NAME = {"base": "base aeróbica", "tempo": "tempo", "umbral": "umbral", "vo2": "VO2máx",
            "anaerobico": "capacidad anaeróbica", "fondo": "resistencia de fondo"}
USE_WHY = {"base": "El corazón y los músculos aprenden a gastar menos al mismo ritmo; es lo que sostiene todo lo demás.",
           "tempo": "Aguantar a ritmo medio-alto. Cansa más que la zona 2 y sube el umbral menos que las series.",
           "umbral": "Sube el ritmo fuerte que puedes aguantar mucho rato.",
           "vo2": "Sube tu techo: el oxígeno que puedes usar cuando vas casi a tope.",
           "anaerobico": "Esfuerzos cortos y muy fuertes: cambios de ritmo, repechos y finales.",
           "fondo": "Aguantar más tiempo en marcha con el cansancio encima."}
GARMIN_USE = {"RECOVERY": "recuperación", "AEROBIC_BASE": "base aeróbica", "TEMPO": "tempo",
              "LACTATE_THRESHOLD": "umbral", "VO2MAX": "VO2máx", "ANAEROBIC_CAPACITY": "capacidad anaeróbica",
              "SPEED": "velocidad"}
_GARMIN_BAND = {"AEROBIC_BASE": "base", "TEMPO": "tempo", "LACTATE_THRESHOLD": "umbral", "VO2MAX": "vo2",
                "ANAEROBIC_CAPACITY": "anaerobico", "SPEED": "anaerobico", "RECOVERY": "recuperacion"}


def _band(v, cuts):
    return BANDS[sum(1 for c in cuts if v >= c)]


def intensity(a, s, lthr):
    """Minutos de una actividad en cada franja de intensidad, y de dónde salen.

    Bici con potencia: media de 1 min frente a la FTP que usó Garmin ese día (NP / IF). Resto: el
    pulso de la serie frente al umbral. Sin serie (natación): las zonas de Garmin; la Z5 empieza en
    el umbral, así que solo cuenta como VO2máx si Garmin la etiquetó así o como anaeróbica."""
    out = dict.fromkeys(BANDS, 0.0)
    ifac, np_ = a.get("intensityFactor") or 0, a.get("normPower") or 0
    step = BIN / 60
    if s and s.get("power") and ifac > 0.3 and np_ and forma.sport_group(_type(a)) == "Ciclismo":
        ftp, p = np_ / ifac, s["power"]
        for i in range(len(p)):
            w = _mean(p[max(0, i - 3):i + 3])
            if w is not None:
                out[_band(w / ftp, PW_CUT)] += step
        return out, "power", ftp
    if s and s.get("hr") and lthr:
        for h in s["hr"]:
            if h:
                out[_band(h / lthr, HR_CUT)] += step
        if sum(out.values()) >= 5:
            return out, "hr", lthr
        out = dict.fromkeys(BANDS, 0.0)
    z = [(a.get(f"hrTimeInZone_{i}") or 0) / 60 for i in range(1, 6)]
    if sum(z) >= 5:
        for k, m in zip(BANDS, z[:4]):
            out[k] += m
        out["vo2" if a.get("trainingEffectLabel") in ("VO2MAX", "ANAEROBIC_CAPACITY") else "umbral"] += z[4]
        return out, "zones", None
    return None, None, None


def best_km(s):
    """El kilómetro más rápido de la serie: (pulso medio, pulso máximo) mientras lo corrías."""
    v, hr = (s or {}).get("speed"), (s or {}).get("hr")
    if not v or not hr:
        return None
    d, i, best = 0.0, 0, None
    for j in range(len(v)):
        d += (v[j] or 0) / 3.6 * BIN
        while d - (v[i] or 0) / 3.6 * BIN >= 1000:
            d -= (v[i] or 0) / 3.6 * BIN
            i += 1
        if d >= 1000 and (best is None or (j - i + 1) / d < best[0]):
            best = ((j - i + 1) / d, i, j)
    hs = [h for h in hr[best[1]:best[2] + 1] if h] if best else []
    return (round(sum(hs) / len(hs)), max(hs)) if hs else None


RUN_SPLITS = ((1000, "1 km"), (1609, "1 milla"), (5000, "5 km"))
OUTDOOR_RUN = ("running", "street_running", "trail_running", "track_running")


def _when(day, ref):
    d = date.fromisoformat(day)
    return f"{d.day} de {forma.MESES[d.month - 1]}" + (f" de {d.year}" if day[:4] != ref[:4] else "")


def run_marks(a, acts, s=None):
    """Mejores parciales de una carrera en exterior frente a las anteriores: solo si es lo más rápido
    que hay guardado o lo más rápido en 60 días o más. Garmin no da el parcial de todas las carreras:
    por eso se dice desde cuándo hay dato. acts: todas las actividades."""
    day = (a.get("startTimeLocal") or "")[:10]
    if _type(a) not in OUTDOOR_RUN:
        return []
    best, recent, first = [], [], None
    for m, label in RUN_SPLITS:
        v = a.get(f"fastestSplit_{m}")
        prev = sorted(((b.get("startTimeLocal") or "")[:10], b[f"fastestSplit_{m}"]) for b in acts
                      if _type(b) in OUTDOOR_RUN and b.get(f"fastestSplit_{m}") and (b.get("startTimeLocal") or "")[:10] < day)
        if not v or len(prev) < 3:
            continue
        faster = [d for d, x in prev if x <= v]
        if not faster:
            bd, bv = min(prev, key=lambda x: x[1])
            first = min(first or prev[0][0], prev[0][0])
            best.append(f"{label} en {_pace(v)} (antes {_pace(bv)}, el {_when(bd, day)})")
        elif (date.fromisoformat(day) - date.fromisoformat(faster[-1])).days >= 60:
            recent.append(f"{label} en {_pace(v)} (desde el {_when(faster[-1], day)})")
    out = []
    if best:
        out.append(f"Lo más rápido desde que hay dato ({_when(first, day)}): " + ", ".join(best) + ".")
    if recent:
        out.append("Lo más rápido en meses: " + ", ".join(recent) + ".")
    h = best_km(s) if any("1 km en" in x for x in out) else None
    if h:
        out[0] += f" Ese kilómetro, a {h[0]} ppm de media."
    return out


def _join(xs):
    return xs[0] if len(xs) == 1 else ", ".join(xs[:-1]) + (" e " if xs[-1].startswith("i") else " y ") + xs[-1]


def purpose(acts, streams, ctx, planned=None):
    """Para qué sirvió lo que hiciste en el día: qué capacidad trabajaste más y con qué datos.

    Minutos en cada franja (intensity) / minutos que ya son un estímulo claro (DOSE); la mayor
    proporción es lo principal y las que pasan de la mitad, lo secundario. El efecto anaeróbico de
    Garmin (2 o más) añade la capacidad anaeróbica, y 90 min o más, la resistencia de fondo."""
    lthr = ctx.get("lthr")
    tot, srcs, hr_top, secs, ftp = dict.fromkeys(BANDS, 0.0), set(), 0, 0, None
    strength = [a for a in acts if _type(a) == "strength_training"]
    train = [a for a in acts if _type(a) not in ("walking", "hiking", "strength_training")]
    marks = []
    for a in train:
        s = streams.get(a.get("activityId"))
        m, src, ref = intensity(a, s, lthr)
        secs += a.get("movingDuration") or a.get("duration") or 0
        hr_top = max(hr_top, a.get("maxHR") or 0)
        marks += run_marks(a, ctx.get("every") or [], s)
        if m:
            srcs.add(src)
            ftp = ref if src == "power" else ftp
            for k in BANDS:
                tot[k] += m[k]
    if not train:
        if strength:
            return {"title": "Fuerza", "main": "fuerza", "why": "Músculo y articulaciones más resistentes: protege del desgaste "
                    "de correr y ayuda a no perder músculo al bajar de peso. Casi no cuenta para la forma aeróbica.", "facts": [], "bands": []}
        return None
    if not srcs:
        return {"title": "No se puede saber", "main": None, "why": "Sin pulso ni potencia no hay forma de medir qué trabajaste.",
                "facts": marks, "bands": []}
    te_aer = max((a.get("aerobicTrainingEffect") or 0) for a in train)
    te_an = max((a.get("anaerobicTrainingEffect") or 0) for a in train)
    score = {k: tot[k] / d for k, d in DOSE.items()}
    # Con una dosis completa de umbral y VO2máx entre los dos, manda eso: el rato a ritmo medio de
    # alrededor (calentar, recuperar entre esfuerzos) no es para lo que sirvió la sesión
    main = max(("vo2", "umbral") if score["vo2"] + score["umbral"] >= 1 else score, key=score.get)
    if te_an >= 3 and te_an > te_aer:
        main, score["anaerobico"] = "anaerobico", 9
    small = score[main] < 0.5
    also = []
    if not small:
        hard = main in ("vo2", "umbral", "anaerobico")
        also = sorted((k for k, v in score.items() if k != main and v >= 0.5
                       and not (hard and k in ("tempo", "base"))), key=lambda k: -score[k])
        if te_an >= 2 and main != "anaerobico":
            also.append("anaerobico")
        if secs >= 90 * 60:
            also.append("fondo")
    n = {k: round(v) for k, v in tot.items()}
    if small:
        easy = tot["recuperacion"] >= 0.5 * sum(tot.values())
        title = "Base aeróbica ligera" if te_aer >= 3 else "Recuperación" if easy else "Estímulo pequeño"
        why = ("Casi todo a pulso bajo: suma volumen y ayuda a mantener la base, sin tocar el umbral ni el VO2máx." if te_aer >= 3 else
               "Moverte sin cansarte. No sube la forma, ayuda a llegar descansado a la siguiente." if easy else
               f"Poco rato en cualquier intensidad como para mejorar algo en concreto; suma volumen (lo que más, {n[main]} min de {USE_NAME[main]}).")
    else:
        title = USE_NAME[main][0].upper() + USE_NAME[main][1:]
        if also:
            title += "; también " + _join([USE_NAME[k] for k in also])
        why = USE_WHY[main]
    facts = []

    def rng(k):
        """El rango de la franja, si todo el día se midió igual."""
        if len(srcs) != 1 or "zones" in srcs:
            return ""
        cuts, ref, u = (PW_CUT, ftp, "W") if "power" in srcs else (HR_CUT, lthr, "ppm")
        i = BANDS.index(k)
        lo = math.ceil(cuts[i - 1] * ref)
        return f" a {lo} {u} o más" if i == 4 else f" entre {lo} y {math.ceil(cuts[i] * ref) - 1} {u}"
    if not small:
        for k in [main] + also:
            if k in DOSE:
                top = f", con un máximo de {round(hr_top)}" if k == "vo2" and srcs == {"hr"} else ""
                facts.append(f"{USE_NAME[k][0].upper() + USE_NAME[k][1:]}: {n[k]} min{rng(k)}{top}."
                             + ("" if k == main else " " + USE_WHY[k]))
            elif k == "anaerobico":
                facts.append(f"Capacidad anaeróbica: efecto {_es(te_an, 1)} de 5 según Garmin, "
                             + ("de los que mantienen." if te_an < 3 else "de los que mejoran.")
                             + ("" if k == main else " " + USE_WHY[k]))
            else:
                facts.append(f"Resistencia de fondo: {round(secs / 60)} min en marcha. " + USE_WHY[k])
    if planned in ("aerobico", "larga") and main in ("vo2", "umbral", "tempo", "anaerobico") and tot["base"] < 0.5 * DOSE["base"]:
        facts.append(f"Base aeróbica, que era lo que tocaba: solo {n['base']} min.")
    facts += marks
    if te_aer:
        eff = ("excesivo: pide más descanso del normal" if te_aer >= 5 else "de los que mejoran mucho la forma" if te_aer >= 4
               else "de los que mejoran la forma" if te_aer >= 3 else "de los que mantienen la forma, sin subirla" if te_aer >= 2
               else "poco efecto en la forma" if te_aer >= 1 else "sin efecto en la forma")
        txt = f"Tamaño del estímulo: efecto aeróbico {_es(te_aer, 1)} de 5 según Garmin, {eff}."
        lab = max(train, key=lambda a: a.get("activityTrainingLoad") or 0).get("trainingEffectLabel")
        if lab in GARMIN_USE and not small and _GARMIN_BAND[lab] != main:
            txt += f" Garmin la etiqueta como {GARMIN_USE[lab]}."
        facts.append(txt)
    on = {main, *also} if not small else set()
    return {"title": title, "main": None if small else main, "why": why, "facts": facts,
            "bands": [{"key": k, "name": BAND_NAME[k], "min": n[k], "on": k in on} for k in BANDS]}


# ---------------------------------------------------------------- valoración de un día

def analyze_day(day, acts, streams, plan, ctx):
    """Valora las actividades de un día.

    acts: resúmenes de Garmin de ese día. streams: {id: serie de 10 s}. plan: entreno que la app
    proponía para ese día (o None). ctx: {"all_acts", "loads" {id: carga}, "goal", "prof"}.
    """
    acts = sorted(acts, key=lambda a: a.get("startTimeLocal") or "")
    out_acts, notes = [], []
    planned = plan.get("kind") if plan else None
    versions = {v["sport"]: v for v in (plan or {}).get("sports") or []}
    has_swim = any(SPORT_VERSION.get(_type(a)) == "Natación" for a in acts)
    day_d = date.fromisoformat(day)
    total_sec = 0
    for a in acts:
        t = _type(a)
        ver_name = SPORT_VERSION.get(t)
        # con natación, la elíptica o la cinta de después es parte de la misma sesión
        if has_swim and ver_name in ("Elíptica", "Cinta"):
            ver_name = "Natación"
        ver = versions.get(ver_name) or (versions.get("Bici" if ver_name == "Rodillo" else "Rodillo")
                                          if ver_name in ("Rodillo", "Bici") else None)
        s = streams.get(a.get("activityId"))
        dur = a.get("movingDuration") or a.get("duration") or 0
        if t not in ("walking", "hiking"):      # caminar no cuenta como entreno del día
            total_sec += dur
        x = {"id": a.get("activityId"), "type": t, "name": a.get("activityName") or t,
             "start": (a.get("startTimeLocal") or "")[11:16], "minutes": round(dur / 60),
             "load": round(ctx["loads"].get(a.get("activityId")) or 0) or None,
             "hr": round(a["averageHR"]) if a.get("averageHR") else None,
             "hr_max": round(a["maxHR"]) if a.get("maxHR") else None,
             "power": round(a["avgPower"]) if a.get("avgPower") else None,
             "np": round(a["normPower"]) if a.get("normPower") else None,
             "te_aer": a.get("aerobicTrainingEffect"), "te_an": a.get("anaerobicTrainingEffect"),
             "zones": [round((a.get(f"hrTimeInZone_{i}") or 0) / 60) for i in range(1, 6)],
             "done": done_kind(a), "items": [], "has_series": bool(s),
             "feeling": (ctx.get("feelings") or {}).get(a.get("activityId"))}
        # Sin pulso: la carga es estimada y casi no se puede analizar (¿banda o reloj sin poner?)
        if (t in SPORT_VERSION and t not in ("lap_swimming", "open_water_swimming")
                and not a.get("averageHR") and dur >= 900):
            x["no_hr"] = True
        group = forma.sport_group(t)
        # Cumplimiento: tiempo dentro del rango del entreno (potencia en bici, pulso en el resto)
        if ver and s:
            r = None
            if ver_name in ("Rodillo", "Bici") and ver.get("power") and s.get("power"):
                r = in_range(s, "power", *ver["power"])
            elif ver.get("hr") and s.get("hr") and t not in ("lap_swimming", "open_water_swimming"):
                r = in_range(s, "hr", *ver["hr"])   # con natación, el pulso es para la parte de seco
            if r:
                x["range"] = r
        # Desacople aeróbico (bici por potencia; carrera en exterior por velocidad)
        if s:
            key = "power" if group == "Ciclismo" else "speed" if t in ("running", "street_running", "trail_running", "track_running") else None
            if key:
                dc = decoupling(s, key)
                if dc is not None:
                    x["decoupling"] = dc
            elif t in ("elliptical", "indoor_cardio", "treadmill_running"):
                dr = hr_drift(s)
                if dr is not None:
                    x["drift"] = dr
            x["series"] = {k: s.get(k) for k in ("hr", "power", "speed")}
            x["series"]["bin"] = s.get("bin", BIN)
        # Bici: pulso frente al esperado y eficiencia (vatios por latido) frente a tus 90 días
        if group == "Ciclismo" and a.get("averageHR") and (a.get("avgPower") or a.get("normPower")):
            pw = a.get("avgPower") or a.get("normPower")
            model = forma.bike_hr_model(ctx["all_acts"], day_d - timedelta(days=1))
            exp = forma.bike_hr(model, pw)
            if exp is not None and dur >= 1200:
                x["hr_expected"] = exp
                x["hr_diff"] = round(a["averageHR"] - exp)
                if a.get("_after"):
                    x["after"] = a["_after"]
            ef = pw / a["averageHR"]
            x["ef"] = round(ef, 2)
            ifac = a.get("intensityFactor")
            if ifac and 0.55 <= ifac <= 0.8 and dur >= 1800 and not a.get("_after"):
                since = (day_d - timedelta(days=90)).isoformat()
                prev = [_ef(b) for b in ctx["all_acts"]
                        if since <= (b.get("startTimeLocal") or "")[:10] < day and _bike_z2(b)]
                if len(prev) >= 3:
                    m = sum(prev) / len(prev)
                    x["ef_mean"] = round(m, 2)
                    x["ef_diff"] = round((ef - m) / m * 100, 1)
            # récords personales (todo el histórico) y mejores potencias de los 90 días anteriores
            prior = (ctx.get("prior_best") or {}).get(a.get("activityId")) or {}
            recs = []
            for secs, label in ((5, "5 s"), (60, "1 min"), (300, "5 min"), (1200, "20 min"), (3600, "60 min")):
                v = a.get(f"maxAvgPower_{secs}")
                if v and secs in prior and v > prior[secs][0]:
                    pd_ = date.fromisoformat(prior[secs][1])
                    recs.append(f"{label}: {round(v)} W (antes {round(prior[secs][0])} W, {forma.MESES[pd_.month - 1]} de {pd_.year})")
            if recs:
                x["records"] = recs
            # prueba de referencia: 30 min seguidos a su potencia
            if s and ctx.get("test_watts"):
                tr = find_test(s, ctx["test_watts"])
                if tr:
                    prev = [t for t in ctx.get("tests") or [] if t["day"] < day]
                    if prev:
                        tr["hr_change"] = tr["hr"] - prev[-1]["hr"]
                        tr["prev_day"] = prev[-1]["day"]
                    x["test"] = tr
            best = []
            for secs, label in ((5, "5 s"), (60, "1 min"), (300, "5 min"), (1200, "20 min"), (3600, "60 min")):
                v = a.get(f"maxAvgPower_{secs}")
                if not v:
                    continue
                since = (day_d - timedelta(days=90)).isoformat()
                prev = [b.get(f"maxAvgPower_{secs}") for b in ctx["all_acts"]
                        if since <= (b.get("startTimeLocal") or "")[:10] < day and b.get(f"maxAvgPower_{secs}")]
                if prev and v > max(prev) and not any(r.startswith(label + ":") for r in x.get("records", [])):
                    best.append(f"{label}: {round(v)} W")
            if best:
                x["bests"] = best
        # Natación: ritmo por 100 m, SWOLF y brazadas por largo frente a tus últimos 90 días
        if t in ("lap_swimming", "open_water_swimming") and a.get("distance"):
            secs = a.get("movingDuration") or a.get("duration")
            pace = secs / a["distance"] * 100
            x["pace"] = _pace(pace)
            x["distance"] = round(a["distance"])
            since = (day_d - timedelta(days=90)).isoformat()
            prev = [b for b in ctx["all_acts"] if _type(b) == t and since <= (b.get("startTimeLocal") or "")[:10] < day
                    and b.get("distance")]
            if len(prev) >= 3:
                pp = sorted((b.get("movingDuration") or b.get("duration")) / b["distance"] * 100 for b in prev)
                med = pp[len(pp) // 2]
                x["pace_med"] = _pace(med)
                x["pace_diff"] = round(pace - med)
                sw = sorted(b["averageSwolf"] for b in prev if b.get("averageSwolf"))
                if a.get("averageSwolf") and len(sw) >= 3:
                    x["swolf"] = round(a["averageSwolf"])
                    x["swolf_med"] = sw[len(sw) // 2]
                st = sorted(b["avgStrokes"] for b in prev if b.get("avgStrokes"))
                if a.get("avgStrokes") and len(st) >= 3:
                    x["strokes"] = round(a["avgStrokes"], 1)
                    x["strokes_med"] = round(st[len(st) // 2], 1)
        out_acts.append(x)

    # ---- valoración de cada actividad
    for x in out_acts:
        if x.get("no_hr"):
            x["items"].append(("bad", "Sesión sin pulso: ¿llevabas la banda o el reloj bien puesto? Sin pulso, su carga es "
                                      "estimada y no se puede comparar con lo que tocaba ni con tus otras sesiones."))
        fe = x.get("feeling") or {}
        if fe.get("rpe"):
            r_, kname = fe["rpe"], {"aerobico": "zona 2", "suave": "rodaje suave", "tempo": "tempo", "calidad": "calidad"}.get(x["done"], "sesión")
            if x["done"] in ("aerobico", "suave") and r_ >= 7:
                x["items"].append(("warn", f"Te costó un {r_}/10 en una sesión de {kname}: más de lo normal, puede ser fatiga acumulada."))
            elif x["done"] in ("calidad", "tempo") and r_ <= 4:
                x["items"].append(("ok", f"Una sesión de {kname} que te resultó fácil ({r_}/10): buena señal."))
            else:
                x["items"].append(("ok", f"Esfuerzo percibido: {r_}/10."))
        if fe.get("pain"):
            x["items"].append(("warn", "Anotaste molestias" + (f": «{fe['note']}»" if fe.get("note") else "") + "."))
        elif fe.get("note"):
            x["items"].append(("ok", f"Tu nota: «{fe['note']}»."))
        r = x.get("range")
        if r:
            what = "la potencia" if r["key"] == "power" else "el pulso"
            unit = "W" if r["key"] == "power" else "ppm"
            rng = (f"{r['lo']}–{r['hi']} {unit}" if r["lo"] is not None and r["hi"] is not None
                   else f"hasta {r['hi']} {unit}" if r["hi"] is not None else f"desde {r['lo']} {unit}")
            lvl = "ok" if r["in"] >= 70 else "warn"
            extra = (f"; {r['above']} % por encima" if r["above"] >= 15 else "") + (f"; {r['below']} % por debajo" if r["below"] >= 15 else "")
            x["items"].append((lvl, f"{r['in']} % del tiempo con {what} en el rango del entreno ({rng}){extra}."))
        dc = x.get("decoupling")
        # En una sesión de calidad el ritmo cambia a propósito: el desacople no dice nada
        if dc is not None and x["done"] != "calidad":
            if dc < 5:
                x["items"].append(("ok", f"Desacople aeróbico del {_es(dc, 1)} %: el pulso aguantó estable hasta el final."))
            elif dc < 8:
                x["items"].append(("warn", f"Desacople aeróbico del {_es(dc, 1)} %: el pulso se fue subiendo en la segunda mitad."))
            else:
                x["items"].append(("bad", f"Desacople aeróbico del {_es(dc, 1)} %: el pulso se disparó en la segunda mitad (cansancio, calor o poca hidratación)."))
        if "drift" in x:
            dr = x["drift"]
            if dr < 5:
                x["items"].append(("ok", f"Deriva de pulso del {_es(dr, 1)} %: con el mismo esfuerzo, el pulso aguantó estable."))
            elif dr < 8:
                x["items"].append(("warn", f"Deriva de pulso del {_es(dr, 1)} %: el pulso se fue subiendo en la segunda mitad (si mantuviste el mismo esfuerzo)."))
            else:
                x["items"].append(("bad", f"Deriva de pulso del {_es(dr, 1)} %: el pulso se disparó en la segunda mitad (si mantuviste el mismo esfuerzo: cansancio, calor o poca hidratación)."))
        if forma.sport_group(x["type"]) != "Ciclismo" and sum(x["zones"]) >= 10:
            tot = sum(x["zones"])
            parts = [f"Z{i + 1} {round(100 * m / tot)} %" for i, m in enumerate(x["zones"]) if m and round(100 * m / tot) >= 3]
            x["items"].append(("ok", "Tiempo por zonas de pulso: " + " · ".join(parts) + "."))
        if "hr_diff" in x:
            d = x["hr_diff"]
            if x.get("after") and d >= 6:
                x["items"].append(("ok", f"Pulso medio {x['hr']} ppm a {x['power']} W, {d} más de lo habitual ({x['hr_expected']} ppm): "
                                         "es normal, porque venías de otra sesión y empezaste con el pulso ya alto. No cuenta como señal de fatiga."))
            elif d >= 10:
                x["items"].append(("bad", f"Pulso medio {x['hr']} ppm: {d} más de lo normal para ti a {x['power']} W (sueles ir a {x['hr_expected']} ppm)."))
            elif d <= -10:
                x["items"].append(("ok", f"Pulso medio {x['hr']} ppm: {-d} menos de lo normal para ti a {x['power']} W (sueles ir a {x['hr_expected']} ppm). "
                                         "buena señal si te sentías bien; si te costaba subir el pulso, puede ser fatiga acumulada."))
            else:
                x["items"].append(("ok", f"Pulso medio {x['hr']} ppm: el normal para ti a {x['power']} W (sueles ir a {x['hr_expected']} ppm)."))
        if "ef_diff" in x:
            d = x["ef_diff"]
            lvl = "ok" if d > -5 else "warn"
            how = "más que" if d >= 3 else "menos que" if d <= -5 else "en línea con"
            x["items"].append((lvl, f"Eficiencia de {_es(x['ef'], 2)} W por latido, {how} tu media de zona 2 de 90 días ({_es(x['ef_mean'], 2)}; {'+' if d > 0 else ''}{_es(d, 1)} %)."))
        if x.get("records"):
            x["items"].append(("ok", "¡Récord personal! " + "; ".join(x["records"]) + "."))
        if x.get("test"):
            tr = x["test"]
            ch = ""
            if "hr_change" in tr:
                pd_ = date.fromisoformat(tr["prev_day"])
                c_ = tr["hr_change"]
                ch = (f"{abs(c_)} ppm {'menos' if c_ < 0 else 'más'} que en la anterior ({pd_.day} de {forma.MESES[pd_.month - 1]})"
                      if c_ else f"el mismo pulso que en la anterior ({pd_.day} de {forma.MESES[pd_.month - 1]})")
                ch += ": " + ("vas mejor." if c_ <= -2 else "vas algo peor." if c_ >= 2 else "estable.")
            else:
                ch = "es tu primera prueba, la referencia para las siguientes."
            x["items"].append(("ok" if tr.get("hr_change", 0) < 2 else "warn",
                               f"Prueba de referencia a {tr['power']} W: pulso medio de {tr['hr']} ppm (minutos 10–30) y "
                               f"desacople del {_es(tr['decoupling'], 1)} %; {ch}"))
        if x.get("bests"):
            x["items"].append(("ok", "Mejor potencia de los últimos 90 días en " + ", ".join(x["bests"]) + "."))
        if "pace_diff" in x:
            d = x["pace_diff"]
            txt = f"Ritmo de {x['pace']} /100 m ({x['distance']} m), {'igual que' if abs(d) <= 2 else f'{abs(d)} s más rápido que' if d < 0 else f'{d} s más lento que'} tu ritmo habitual ({x['pace_med']})."
            x["items"].append(("ok", txt))
            if "swolf" in x:
                ds = x["swolf"] - x["swolf_med"]
                x["items"].append(("ok" if ds <= 2 else "warn",
                                   f"SWOLF {x['swolf']} (tu habitual, {round(x['swolf_med'])}): {'más eficiente' if ds < -1 else 'igual de eficiente' if ds <= 2 else 'menos eficiente'} que de costumbre."))
        x["items"] = [{"level": l, "text": t_} for l, t_ in x["items"]]
        x["level"] = max((i["level"] for i in x["items"]), key=lambda l: LEVELS[l], default="ok")

    # ---- veredicto del día
    train = [x for x in out_acts if x["type"] not in ("walking", "hiking")] or out_acts
    main = max(train, key=lambda x: x["minutes"]) if train else None
    done = ("calidad" if any(x["done"] == "calidad" for x in train)
            else "tempo" if any(x["done"] == "tempo" for x in train) else (main["done"] if main else None))
    minutes = round(total_sec / 60)
    verdict, level = None, "ok"
    if planned:
        ver = versions.get(SPORT_VERSION.get(main["type"]) if not has_swim else "Natación") if main else None
        rng = (ver or {}).get("minutes_range") or (ver or {}).get("minutes")
        if planned == "descanso":
            verdict, level = "Tocaba descanso y entrenaste", "warn"
        elif planned in ("aerobico", "larga", "suave", "recuperacion") and done == "calidad":
            verdict, level = f"Más dura de lo previsto: tocaba {KIND_NAME[planned]}", "warn"
        elif planned in ("aerobico", "larga", "suave", "recuperacion") and done == "tempo":
            verdict, level = f"Más intensa de lo previsto (ritmo de tempo): tocaba {KIND_NAME[planned]}", "warn"
        elif planned in ("umbral", "vo2") and done != "calidad":
            verdict, level = f"Más suave de lo previsto: tocaba {KIND_NAME[planned]}", "ok"
        elif rng and minutes < 0.8 * rng[0]:
            verdict, level = f"Más corta de lo previsto: {minutes} min de {rng[0]}–{rng[1]}", "warn"
        elif rng and minutes > 1.25 * rng[1] and planned in ("suave", "recuperacion"):
            verdict, level = f"Más larga de lo previsto para un día de {KIND_NAME[planned]}: {minutes} min", "warn"
        else:
            r = main.get("range") if main else None
            if r and r["above"] >= 30:
                verdict, level = f"{KIND_NAME[planned].capitalize()} hecha, pero por encima del rango buena parte del tiempo", "warn"
            else:
                verdict = f"Sesión cumplida: {KIND_NAME[planned]}"
                if rng:
                    verdict += f", {minutes} min"
    else:
        verdict = {"calidad": "Sesión de calidad", "tempo": "Sesión de tempo", "suave": "Sesión suave",
                   "aerobico": "Sesión de zona 2"}.get(done, "Sesión")
        verdict += f" de {minutes} min"
    if ctx.get("malo") and main:
        verdict, level = f"Entrenaste estando malo, {minutes} min", "warn"
    # lo más destacado del cuerpo
    worst = [i for x in out_acts for i in x["items"] if i["level"] != "ok" and "rango" not in i["text"]]
    good = [i for x in out_acts for i in x["items"] if i["level"] == "ok" and ("más que tu media" in i["text"] or "Mejor potencia" in i["text"] or "Desacople" in i["text"])]
    if worst:
        worst.sort(key=lambda i: -LEVELS[i["level"]])          # lo más grave, primero
        level = max([level] + [i["level"] for i in worst], key=lambda l: LEVELS[l])
        body = worst[0]["text"]
    elif good:
        body = good[0]["text"]
    else:
        body = None
    load = sum(x["load"] or 0 for x in out_acts)
    goal = ctx.get("goal")
    if any(x.get("no_hr") for x in out_acts):
        level = "bad" if level != "bad" else level
    res = {"day": day, "verdict": verdict, "level": level, "body": body, "minutes": minutes,
           "no_hr": any(x.get("no_hr") for x in out_acts),
           "load": round(load) if load else None, "planned": planned,
           "planned_title": (plan or {}).get("title"), "done": done, "acts": out_acts}
    res["purpose"] = purpose(acts, streams, ctx, planned)
    if goal and goal.get("week_load") and load:
        res["goal_pct"] = round(load / goal["week_load"] * 100)
    return res


# ---------------------------------------------------------------- evolución: ¿sube la forma de verdad?

EVO_WINDOW = 42          # mediana móvil de 6 semanas
EVO_MIN = 3              # sesiones mínimas en la ventana para dar media


def _bike_z2(a):
    """Sesión de bici de zona 2 apta para la eficiencia: IF 0,55–0,80, 30 min o más, pulso y potencia
    creíbles (forma.hr_plausible: descarta el pulso de un sensor que falla) y que no se hiciera justo
    después de otra sesión (forma.mark_after_load: el pulso ya empieza alto)."""
    ifac = a.get("intensityFactor") or 0
    return (forma.sport_group(_type(a)) == "Ciclismo" and a.get("averageHR") and a.get("avgPower")
            and not a.get("_after") and 0.55 <= ifac <= 0.8 and (a.get("duration") or 0) >= 1800 and forma.hr_plausible(a))


def _ef(a):
    """Eficiencia: potencia media / pulso medio (W por latido). La media, no la normalizada, para que
    las salidas en exterior (con bajadas sin pedalear) se comparen bien con el rodillo."""
    return a["avgPower"] / a["averageHR"]


def evolution(acts, session_days, start, end, ref_watts):
    """Series diarias (de start a end) para ver si la forma sube de verdad.

    ef: eficiencia de cada sesión de bici en zona 2 (potencia media / FC media, W por latido);
    ef_avg: su mediana de las 6 semanas anteriores (con 3 sesiones o más; la mediana no se deja
    arrastrar por una sesión rara).
    hr_ref: pulso esperado a ref_watts con tu relación pulso–potencia de bici de ese momento
            (forma.bike_hr_model, recalculada cada semana): si baja, mueves esos vatios con menos pulso.
    dc: desacople aeróbico de la sesión (bici o carrera); drift: deriva de pulso (elíptica, cinta);
    dc_avg: mediana de 6 semanas de los dos. dc_lo/dc_hi: franja buena (0–5 %).
    acts: resúmenes de Garmin; session_days: {día: análisis del día} (analyze_day).
    """
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    first = d0 - timedelta(days=EVO_WINDOW)
    ef_by_day = {}
    for a in acts:
        d = (a.get("startTimeLocal") or "")[:10]
        if d and first.isoformat() <= d <= end and _bike_z2(a):
            ef_by_day.setdefault(d, []).append(_ef(a))
    dc_by_day, dr_by_day = {}, {}
    for d, x in session_days.items():
        for a in x.get("acts") or []:
            if a.get("decoupling") is not None:
                dc_by_day.setdefault(d, []).append(a["decoupling"])
            if a.get("drift") is not None:
                dr_by_day.setdefault(d, []).append(a["drift"])
    bikes = [a for a in acts if forma.sport_group(_type(a)) == "Ciclismo" and a.get("averageHR")
             and (a.get("avgPower") or a.get("normPower")) and forma.hr_plausible(a)]
    rows, hr_ref, d = [], None, d0
    days = []
    while d <= d1:
        days.append(d)
        d += timedelta(days=1)
    for i, d in enumerate(days):
        ds = d.isoformat()
        if i == 0 or d.weekday() == 6 or d == d1:            # cada domingo (y el primer y último día)
            m = forma.bike_hr_model(bikes, d)
            hr_ref = forma.bike_hr(m, ref_watts) if m else None
        lo = (d - timedelta(days=EVO_WINDOW - 1)).isoformat()
        efw = sorted(v for k, vs in ef_by_day.items() if lo <= k <= ds for v in vs)
        dcw = sorted(v for src in (dc_by_day, dr_by_day) for k, vs in src.items() if lo <= k <= ds for v in vs)
        ef = ef_by_day.get(ds)
        dc = dc_by_day.get(ds)
        dr = dr_by_day.get(ds)
        rows.append({"day": ds,
                     "ef": round(sum(ef) / len(ef), 3) if ef else None,
                     "ef_avg": round(_median(efw), 3) if len(efw) >= EVO_MIN else None,
                     "hr_ref": hr_ref,
                     "dc": round(sum(dc) / len(dc), 1) if dc else None,
                     "drift": round(sum(dr) / len(dr), 1) if dr else None,
                     "dc_avg": round(_median(dcw), 1) if len(dcw) >= EVO_MIN else None,
                     "dc_lo": 0, "dc_hi": 5})
    return rows


def _median(xs):
    xs = sorted(xs)
    n = len(xs)
    return (xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2) if n else None


def evolution_summary(rows, ref_watts):
    """Lectura en una frase: el valor de ahora frente al de hace 6 semanas (o, si entonces no
    había datos, frente al último que haya de antes, diciendo de cuándo es)."""
    if not rows:
        return None
    last = rows[-1]
    limit = (date.fromisoformat(last["day"]) - timedelta(days=EVO_WINDOW)).isoformat()

    def back(key):
        return next((r for r in reversed(rows) if r["day"] <= limit and r.get(key) is not None), None)

    def when(r):
        d = date.fromisoformat(r["day"])
        return "" if r["day"] >= (date.fromisoformat(limit) - timedelta(days=7)).isoformat() \
            else f" (frente a {forma.MESES[d.month - 1]} de {d.year}, lo último comparable)"
    out, parts, score = {"ref_watts": ref_watts}, [], 0
    b = back("ef_avg")
    if last.get("ef_avg") and b:
        ch = (last["ef_avg"] - b["ef_avg"]) / b["ef_avg"] * 100
        out["ef_change"] = round(ch, 1)
        score += 1 if ch >= 2 else -1 if ch <= -2 else 0
        parts.append(f"tu eficiencia en zona 2 {'ha subido' if ch >= 2 else 'ha bajado' if ch <= -2 else 'se mantiene'}"
                     + (f" un {_es(abs(ch), 0)} %" if abs(ch) >= 2 else "") + when(b))
    b = back("hr_ref")
    if last.get("hr_ref") is not None and b:
        ch = last["hr_ref"] - b["hr_ref"]
        out["hr_change"] = ch
        score += 1 if ch <= -3 else -1 if ch >= 3 else 0
        parts.append(f"a {ref_watts} W vas {'con ' + str(-ch) + ' pulsaciones menos' if ch <= -3 else 'con ' + str(ch) + ' pulsaciones más' if ch >= 3 else 'con el mismo pulso'}" + when(b))
    if last.get("dc_avg") is not None:
        parts.append(f"tu pulso se desacopla de media un {_es(last['dc_avg'], 1)} %"
                     + (" (buena base aeróbica)" if last["dc_avg"] < 5 else " (por encima del 5 %: aún hay margen en la base)"))
    if not parts:
        return None
    lead = ("La forma sube de verdad" if score >= 1 else "La forma baja" if score <= -1 else "La forma se mantiene")
    out["level"] = "ok" if score >= 1 else "warn" if score <= -1 else ""
    out["text"] = f"{lead}: " + "; ".join(parts) + "."
    return out
