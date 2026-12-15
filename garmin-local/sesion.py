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
             "done": done_kind(a), "items": [], "has_series": bool(s)}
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
            ef = (a.get("normPower") or pw) / a["averageHR"]
            x["ef"] = round(ef, 2)
            ifac = a.get("intensityFactor")
            if ifac and 0.55 <= ifac <= 0.8 and dur >= 1800:
                since = (day_d - timedelta(days=90)).isoformat()
                prev = [(b.get("normPower") or b.get("avgPower")) / b["averageHR"] for b in ctx["all_acts"]
                        if forma.sport_group(_type(b)) == "Ciclismo" and since <= (b.get("startTimeLocal") or "")[:10] < day
                        and b.get("averageHR") and (b.get("normPower") or b.get("avgPower"))
                        and 0.55 <= (b.get("intensityFactor") or 0) <= 0.8 and (b.get("duration") or 0) >= 1800]
                if len(prev) >= 3:
                    m = sum(prev) / len(prev)
                    x["ef_mean"] = round(m, 2)
                    x["ef_diff"] = round((ef - m) / m * 100, 1)
            # mejores potencias de los 90 días anteriores
            best = []
            for secs, label in ((5, "5 s"), (60, "1 min"), (300, "5 min"), (1200, "20 min"), (3600, "60 min")):
                v = a.get(f"maxAvgPower_{secs}")
                if not v:
                    continue
                since = (day_d - timedelta(days=90)).isoformat()
                prev = [b.get(f"maxAvgPower_{secs}") for b in ctx["all_acts"]
                        if since <= (b.get("startTimeLocal") or "")[:10] < day and b.get(f"maxAvgPower_{secs}")]
                if prev and v > max(prev):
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
        r = x.get("range")
        if r:
            what = "potencia" if r["key"] == "power" else "pulso"
            unit = "W" if r["key"] == "power" else "ppm"
            rng = (f"{r['lo']}–{r['hi']} {unit}" if r["lo"] is not None and r["hi"] is not None
                   else f"hasta {r['hi']} {unit}" if r["hi"] is not None else f"desde {r['lo']} {unit}")
            lvl = "ok" if r["in"] >= 70 else "warn"
            extra = (f"; {r['above']} % por encima" if r["above"] >= 15 else "") + (f"; {r['below']} % por debajo" if r["below"] >= 15 else "")
            x["items"].append((lvl, f"{r['in']} % del tiempo con la {what} en el rango del entreno ({rng}){extra}."))
        dc = x.get("decoupling")
        if dc is not None:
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
            if d >= 10:
                x["items"].append(("bad", f"Pulso medio {x['hr']} ppm, {d} más de lo normal para ti a esa potencia ({x['hr_expected']})."))
            elif d <= -10:
                x["items"].append(("ok", f"Pulso medio {x['hr']} ppm, {-d} menos de lo normal para ti a esa potencia ({x['hr_expected']}): "
                                         "buena señal si te sentías bien; si te costaba subir el pulso, puede ser fatiga acumulada."))
            else:
                x["items"].append(("ok", f"Pulso medio {x['hr']} ppm, el normal para ti a esa potencia ({x['hr_expected']})."))
        if "ef_diff" in x:
            d = x["ef_diff"]
            lvl = "ok" if d > -5 else "warn"
            how = "más que" if d >= 3 else "menos que" if d <= -5 else "en línea con"
            x["items"].append((lvl, f"Eficiencia de {_es(x['ef'], 2)} W por latido, {how} tu media de zona 2 de 90 días ({_es(x['ef_mean'], 2)}; {'+' if d > 0 else ''}{_es(d, 1)} %)."))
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
    # lo más destacado del cuerpo
    worst = [i for x in out_acts for i in x["items"] if i["level"] != "ok" and "rango" not in i["text"]]
    good = [i for x in out_acts for i in x["items"] if i["level"] == "ok" and ("más que tu media" in i["text"] or "Mejor potencia" in i["text"] or "Desacople" in i["text"])]
    if worst:
        level = max(level, worst[0]["level"], key=lambda l: LEVELS[l])
        body = worst[0]["text"]
    elif good:
        body = good[0]["text"]
    else:
        body = None
    load = sum(x["load"] or 0 for x in out_acts)
    goal = ctx.get("goal")
    res = {"day": day, "verdict": verdict, "level": level, "body": body, "minutes": minutes,
           "load": round(load) if load else None, "planned": planned,
           "planned_title": (plan or {}).get("title"), "done": done, "acts": out_acts}
    if goal and goal.get("week_load") and load:
        res["goal_pct"] = round(load / goal["week_load"] * 100)
    return res
