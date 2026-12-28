"""Cálculos de estado de forma para Garmin Local.

Cada indicador sigue un modelo publicado. Las fuentes están junto a cada función
y en la sección "Cómo se calcula" del panel.
"""
import math
import re
from datetime import date, datetime, timedelta

import malo

# ---------------------------------------------------------------- carga de cada actividad

def trimp_banister(duration_s, hr_avg, hr_max, hr_rest, sex="h"):
    """TRIMP de Banister.

    TRIMP = minutos × ΔFC × a·e^(b·ΔFC), con ΔFC = (FC media − FC reposo) / (FC máx − FC reposo).
    Hombres: a = 0.64, b = 1.92. Mujeres: a = 0.86, b = 1.67.
    Se aplica con la FC media de la sesión, como hacen intervals.icu y otras plataformas.
    """
    if not duration_s or not hr_avg or not hr_max or hr_rest is None or hr_max <= hr_rest:
        return None
    x = (hr_avg - hr_rest) / (hr_max - hr_rest)
    x = max(0.0, min(1.0, x))
    a, b = (0.86, 1.67) if sex == "m" else (0.64, 1.92)
    return duration_s / 60.0 * x * a * math.exp(b * x)


def estimate_hrmax(values):
    """FC máxima estimada a partir de las FC máximas de las actividades.

    Usa la segunda más alta para descartar un pico aislado por error del sensor.
    """
    vals = sorted(v for v in values if isinstance(v, (int, float)) and 100 <= v <= 230)
    if not vals:
        return None, None
    if len(vals) >= 5:
        return float(vals[-2]), "estimada: la segunda FC máxima más alta registrada en tus actividades"
    return float(vals[-1]), "estimada: la FC máxima más alta registrada en tus actividades (hay pocas actividades con pulso)"


SPORT_GROUPS = ["Carrera", "Ciclismo", "Natación", "Caminar y montaña", "Fuerza y otros"]


def sport_group(type_key):
    t = (type_key or "").lower()
    if "run" in t:
        return "Carrera"
    if any(k in t for k in ("cycl", "bik", "ride", "spin")):
        return "Ciclismo"
    if "swim" in t:
        return "Natación"
    if any(k in t for k in ("walk", "hik", "mountaineer")):
        return "Caminar y montaña"
    return "Fuerza y otros"


# ---------------------------------------------------------------- series diarias

def _window(arr, i, n):
    return [v for v in arr[max(0, i - n + 1):i + 1] if v is not None]


def _mean(v):
    return sum(v) / len(v) if v else None


def _sd(v):
    if len(v) < 2:
        return None
    m = _mean(v)
    return math.sqrt(sum((x - m) ** 2 for x in v) / (len(v) - 1))


def _r(v, n=2):
    return None if v is None else round(v, n)


def compute(first, last, loads, rhr, hrv, sleep_h, hr_max, vo2_run=None, vo2_bike=None):
    """Calcula los indicadores día a día entre first y last (objetos date).

    loads: {día ISO: TRIMP del día}. rhr: FC reposo diaria. hrv: VFC nocturna (ms).
    sleep_h: horas de sueño. hr_max: FC máxima (para el VO2máx estimado).
    """
    days = []
    d = first
    while d <= last:
        days.append(d.isoformat())
        d += timedelta(days=1)
    n = len(days)
    load = [float(loads.get(x, 0.0)) for x in days]
    rhr_a = [rhr.get(x) for x in days]
    hrv_ln = [math.log(hrv[x]) if hrv.get(x) and hrv[x] > 0 else None for x in days]
    sleep_a = [sleep_h.get(x) for x in days]

    # La frescura en % no es fiable hasta 6 semanas después de la primera carga
    first_load = next((i for i, v in enumerate(load) if v > 0), None)
    rows = []
    ctl = atl = 0.0
    last_run = last_bike = None   # VO2máx de Garmin: vale el último hasta que el reloj da otro
    ewma_a = ewma_c = None
    lam_a, lam_c = 2 / (7 + 1), 2 / (28 + 1)   # EWMA con N = 7 y N = 28 días
    for i, day in enumerate(days):
        L = load[i]
        if vo2_run and day in vo2_run:
            last_run = vo2_run[day]
        if vo2_bike and day in vo2_bike:
            last_bike = vo2_bike[day]
        # Forma (TSB) = forma física de ayer − fatiga de ayer
        tsb = ctl - atl
        form = tsb / ctl * 100 if ctl >= 10 and first_load is not None and i >= first_load + 42 else None
        # Modelo de rendimiento: medias exponenciales de 42 y 7 días
        ctl += (L - ctl) / 42
        atl += (L - atl) / 7
        # Ratio de carga aguda:crónica con medias exponenciales (Williams et al., 2017)
        ewma_a = L if ewma_a is None else L * lam_a + (1 - lam_a) * ewma_a
        ewma_c = L if ewma_c is None else L * lam_c + (1 - lam_c) * ewma_c
        acwr = ewma_a / ewma_c if i >= 27 and ewma_c and ewma_c >= 1 else None
        # Monotonía y tensión de Foster sobre los últimos 7 días
        w7 = load[max(0, i - 6):i + 1]
        sd7 = _sd(w7)
        mono = _mean(w7) / sd7 if len(w7) == 7 and sd7 and sum(w7) > 0 else None
        strain = sum(w7) * mono if mono is not None else None

        # VFC: media de 7 días frente a la línea base de 60 días ± cambio mínimo relevante (0,5 × DE)
        h7 = _window(hrv_ln, i, 7)
        h60 = _window(hrv_ln, i, 60)
        hrv7 = _mean(h7) if len(h7) >= 3 else None
        base = _mean(h60) if len(h60) >= 14 else None
        sd60 = _sd(h60) if len(h60) >= 14 else None
        lo = base - 0.5 * sd60 if base is not None and sd60 is not None else None
        hi = base + 0.5 * sd60 if base is not None and sd60 is not None else None
        cv7 = (_sd(h7) / _mean(h7) * 100) if len(h7) >= 3 and _sd(h7) is not None else None

        r7 = _window(rhr_a, i, 7)
        r60 = _window(rhr_a, i, 60)
        rhr7 = _mean(r7) if len(r7) >= 3 else None
        rbase = _mean(r60) if len(r60) >= 14 else None
        rsd = _sd(r60) if len(r60) >= 14 else None

        s7 = _window(sleep_a, i, 7)

        rows.append({
            "day": day, "load": _r(L, 1), "ctl": _r(ctl, 1), "atl": _r(atl, 1), "tsb": _r(tsb, 1),
            "form": _r(form, 1), "acwr": _r(acwr), "mono": _r(mono), "strain": _r(strain, 0),
            "load7": _r(sum(w7), 0),
            "hrv": _r(math.exp(hrv_ln[i]), 1) if hrv_ln[i] is not None else None,
            "hrv7": _r(math.exp(hrv7), 1) if hrv7 is not None else None,
            "hrv_lo": _r(math.exp(lo), 1) if lo is not None else None,
            "hrv_hi": _r(math.exp(hi), 1) if hi is not None else None,
            "hrv_cv7": _r(cv7, 1),
            "rhr": rhr_a[i], "rhr7": _r(rhr7, 1), "rhr_base": _r(rbase, 1), "rhr_sd": _r(rsd, 2),
            "vo2_run": last_run, "vo2_bike": last_bike,
            "sleep7": _r(_mean(s7), 2) if len(s7) >= 3 else None,
            "sleep": _r(sleep_a[i], 2) if sleep_a[i] is not None else None,
        })
    return rows


# ---------------------------------------------------------------- valoración del día

FORM_ZONES = [  # Form % = TSB / CTL. Umbrales de Joe Friel aplicados en % (como intervals.icu)
    (-1e9, -30, "Riesgo alto", "bad"),
    (-30, -10, "Carga productiva", "ok"),
    (-10, 5, "Zona neutra", "ok"),
    (5, 20, "Fresco", "ok"),
    (20, 1e9, "Transición: perdiendo forma", "info"),
]


def form_zone(form):
    if form is None:
        return None
    for lo, hi, name, level in FORM_ZONES:
        if lo <= form < hi:
            return {"name": name, "level": level}
    return None


def _latest(rows, key, max_age=3):
    for r in reversed(rows[-max_age:]):
        if r.get(key) is not None:
            return r
    return None


def readiness(rows):
    reasons = []
    if not rows:
        return {"verdict": "Sin datos", "level": "info", "reasons": []}

    # VFC (guías del AIS y enfoque de Plews: media de 7 días frente a la línea base)
    r = _latest(rows, "hrv7")
    if r and r.get("hrv_lo") is not None:
        streak = 0
        for x in reversed(rows[-10:]):
            if x.get("hrv") is None:
                continue
            if x.get("hrv_lo") is not None and x["hrv"] < x["hrv_lo"]:
                streak += 1
            else:
                break
        if r["hrv7"] < r["hrv_lo"]:
            if streak >= 4:
                reasons.append(("bad", f"Tu VFC lleva {streak} días por debajo de tu rango normal. Toca uno o dos días de recuperación real y bajar la intensidad."))
            elif streak >= 2:
                reasons.append(("warn", f"Tu VFC lleva {streak} días por debajo de tu rango normal. Mejor cambiar el entreno intenso por sesiones suaves."))
            else:
                reasons.append(("warn", "Tu VFC media de 7 días está por debajo de tu rango normal."))
        elif r["hrv7"] > r["hrv_hi"]:
            reasons.append(("ok", "Tu VFC media de 7 días está por encima de tu rango normal."))
        else:
            reasons.append(("ok", "Tu VFC está dentro de tu rango normal."))
    elif _latest(rows, "hrv", 7) is None:
        reasons.append(("info", "No hay VFC reciente. Descarga los datos de VFC o usa el reloj para dormir."))
    else:
        reasons.append(("info", "Aún no hay bastantes noches de VFC para calcular tu rango normal (hacen falta 14)."))

    # Señal de posible enfermedad: VFC del día ≥15 % por debajo de su media + FC reposo alta
    rh = _latest(rows, "hrv")
    rr = _latest(rows, "rhr")
    if rh and rh.get("hrv7") and rr and rr.get("rhr_base") is not None and rr.get("rhr_sd") is not None:
        if rh["hrv"] <= rh["hrv7"] * 0.85 and rr["rhr"] > rr["rhr_base"] + rr["rhr_sd"]:
            reasons.append(("bad", "VFC muy baja y FC en reposo alta a la vez. Puede ser cansancio acumulado, estrés o el inicio de una enfermedad."))

    # Balance de carga
    f = _latest(rows, "form", 1)
    if f:
        z = form_zone(f["form"])
        text = {"Riesgo alto": "La fatiga supera mucho a tu forma física. Riesgo de sobrecarga.",
                "Carga productiva": "Estás en un bloque de carga productivo.",
                "Zona neutra": "Carga y fatiga equilibradas.",
                "Fresco": "Estás descansado: buen momento para una sesión exigente o una carrera.",
                "Transición: perdiendo forma": "Llevas tiempo con poca carga: estás perdiendo forma física."}[z["name"]]
        reasons.append((z["level"], text))

    a = _latest(rows, "acwr", 1)
    if a and a["acwr"] > 1.5:
        reasons.append(("warn", f"Has subido la carga muy deprisa (ratio agudo:crónico {a['acwr']:.2f}). Por encima de 1,5 aumentan las lesiones."))

    levels = [lv for lv, _ in reasons]
    if "bad" in levels:
        verdict, level = "Prioriza recuperar", "bad"
    elif "warn" in levels:
        verdict, level = "Entrena suave", "warn"
    elif any(lv == "ok" for lv in levels):
        verdict, level = "Listo para entrenar", "ok"
    else:
        verdict, level = "Faltan datos", "info"
    return {"verdict": verdict, "level": level, "reasons": [{"level": lv, "text": t} for lv, t in reasons]}


# ---------------------------------------------------------------- entreno recomendado

DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
MESES = ["enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
         "septiembre", "octubre", "noviembre", "diciembre"]


def _es(v, dec):
    return f"{v:.{dec}f}".replace(".", ",")


def default_zones(hr_max):
    """Zonas de pulso por % de FC máxima (las de Garmin por defecto) si no hay otras."""
    if not hr_max:
        return None
    return {"z1": round(hr_max * .5), "z2": round(hr_max * .6), "z3": round(hr_max * .7),
            "z4": round(hr_max * .8), "z5": round(hr_max * .9), "source": "% de tu FC máxima"}


BIKE_HR_DAYS = 42          # semanas de bici que se miran primero (6)
BIKE_HR_DAYS_MAX = 90      # si en 6 semanas no hay bastantes sesiones, hasta 90 días
BIKE_HR_HALF_LIFE = 21     # una sesión de hace 3 semanas pesa la mitad que una de hoy


def hr_plausible(a):
    """¿Es creíble el pulso de esta sesión de bici? No si la FC media está por debajo de 100 ppm con
    un IF de 0,65 o más: a esa intensidad nadie va tan bajo, es un sensor que falla (pasó en julio
    de 2026: 96–98 ppm a 170 W)."""
    hr, ifac = a.get("averageHR") or 0, a.get("intensityFactor") or 0
    return not (hr and hr < 100 and ifac >= 0.65)


AFTER_GAP = 2 * 3600        # una sesión que empieza menos de 2 h después de otra…
AFTER_LOAD = 40            # …con esta carga de Garmin o más, empieza ya con el pulso alto


def mark_after_load(acts):
    """Marca con a["_after"] las actividades hechas justo después de otra(s) con carga.

    El pulso tarda horas en volver a su sitio tras un esfuerzo, así que la segunda sesión va más
    alta de pulso a los mismos vatios (en el histórico, unas 8 ppm de mediana en bici) y no dice
    nada de fatiga ni de forma. Marca: empieza menos de 2 h después de acabar otra u otras que
    suman 40 o más de carga de Garmin. Las sesiones marcadas no se usan para el pulso esperado ni
    para la eficiencia, pero su carga cuenta igual. acts: actividades tal como las envía Garmin
    (se modifican). Devuelve la misma lista.
    """
    evs = []
    for a in acts or []:
        a.pop("_after", None)
        try:
            t0 = datetime.fromisoformat((a.get("startTimeLocal") or "")[:19].replace(" ", "T"))
        except ValueError:
            continue
        evs.append((t0, t0 + timedelta(seconds=a.get("elapsedDuration") or a.get("duration") or 0), a))
    evs.sort(key=lambda e: e[0])
    for i, (t0, _, a) in enumerate(evs):
        prev = []
        for j in range(i - 1, -1, -1):
            p0, p1, b = evs[j]
            if (t0 - p0).total_seconds() > 86400:
                break
            gap = (t0 - p1).total_seconds()
            # hasta 5 min de solape por redondeos; más es la misma sesión grabada con dos aparatos
            if -300 <= gap < AFTER_GAP:
                prev.append((gap, b))
        load = sum(b.get("activityTrainingLoad") or 0 for _, b in prev)
        if load >= AFTER_LOAD:
            main = max((b for _, b in prev), key=lambda b: b.get("activityTrainingLoad") or 0)
            a["_after"] = {"load": round(load), "gap_min": max(0, round(min(g for g, _ in prev) / 60)),
                           "name": main.get("activityName") or ""}
    return acts


def bike_hr_model(acts, today):
    """Relación pulso–potencia de tus últimas semanas de bici, para el pulso de rodillo y bici.

    Tus zonas de pulso de Garmin son generales (salen sobre todo de correr) y en bici el pulso
    va más bajo a igual esfuerzo. Por eso, en bici el pulso objetivo se saca de tus propias
    sesiones recientes: regresión lineal ponderada pulso = a + b × vatios, con la FC media y la
    potencia media de cada sesión (las dos cuentan los ratos sin pedalear de la misma forma) de bici de 20 min o más con pulso y potencia.
    Peso de cada sesión = minutos × 0,5^(días / 21). Se descartan una vez las sesiones a más de
    15 ppm de la recta (sensor que falla) y se recalcula. La pendiente se limita a 0,15–0,8 ppm/W.
    Mira las últimas 6 semanas; si hay menos de 3 sesiones, o todas a potencias parecidas (menos
    de 20 W entre la más suave y la más fuerte), mira hasta 90 días. Si las sesiones siguen a
    potencias parecidas, usa una pendiente típica de 0,4 ppm/W que pasa por tu media. Con menos
    de 3 sesiones, devuelve None. No cuentan las hechas justo después de otra (mark_after_load)
    ni las hechas estando malo (_malo): subirían el pulso «normal».
    acts: actividades tal como las envía Garmin. today: date o 'AAAA-MM-DD'.
    """
    if isinstance(today, str):
        today = date.fromisoformat(today)

    def points(days):
        since = (today - timedelta(days=days)).isoformat()
        out = []
        for a in acts or []:
            typ = a.get("activityType") or {}
            key = typ.get("typeKey") if isinstance(typ, dict) else str(typ)
            if sport_group(key) != "Ciclismo" or a.get("_after") or a.get("_malo"):
                continue
            day = (a.get("startTimeLocal") or "")[:10]
            if not day or day < since or day > today.isoformat():
                continue
            hr, dur = a.get("averageHR"), a.get("duration") or 0
            pw = a.get("avgPower") or a.get("normPower")
            if not hr or not pw or dur < 1200 or not 80 <= hr <= 220 or not 40 <= pw <= 600 or not hr_plausible(a):
                continue
            age = (today - date.fromisoformat(day)).days
            out.append({"day": day, "p": float(pw), "hr": float(hr),
                        "w": dur / 60 * 0.5 ** (age / BIKE_HR_HALF_LIFE)})
        return out

    def fit(pts):
        W = sum(x["w"] for x in pts)
        mp = sum(x["w"] * x["p"] for x in pts) / W
        mh = sum(x["w"] * x["hr"] for x in pts) / W
        var = sum(x["w"] * (x["p"] - mp) ** 2 for x in pts)
        if not varied(pts) or not var:
            return mh - 0.4 * mp, 0.4          # todas a la misma potencia: pendiente típica
        b = sum(x["w"] * (x["p"] - mp) * (x["hr"] - mh) for x in pts) / var
        b = max(0.15, min(0.8, b))
        return mh - b * mp, b

    def varied(pts):
        return max(x["p"] for x in pts) - min(x["p"] for x in pts) >= 20

    def enough(pts):
        return len(pts) >= 3

    days = BIKE_HR_DAYS
    pts = points(days)
    if not (enough(pts) and varied(pts)):
        wider = points(BIKE_HR_DAYS_MAX)
        if len(wider) > len(pts) and (not enough(pts) or varied(wider)):
            days, pts = BIKE_HR_DAYS_MAX, wider
    if not enough(pts):
        return None
    a, b = fit(pts)
    kept = [x for x in pts if abs(x["hr"] - (a + b * x["p"])) <= 15]
    if len(kept) < len(pts) and enough(kept):
        pts = kept
        a, b = fit(pts)
    res = [x["hr"] - (a + b * x["p"]) for x in pts]
    return {"a": a, "b": b, "fixed_slope": not varied(pts), "n": len(pts), "days": days, "since": min(x["day"] for x in pts),
            "spread": round(math.sqrt(sum(r * r for r in res) / len(res)), 1),
            "sessions": [{"day": x["day"], "power": round(x["p"]), "hr": round(x["hr"])} for x in pts]}


def bike_hr(model, watts):
    """Pulso esperado en bici a esa potencia según tu relación pulso–potencia reciente."""
    return round(model["a"] + model["b"] * watts) if model and watts else None


BIKE_CHECK_DAYS = 14   # sesiones de bici que se revisan
BIKE_CHECK_WARN = 10   # ppm de diferencia para avisar
BIKE_CHECK_NOTE = 6    # ppm de diferencia para marcarlo como «algo»


def bike_hr_check(acts, today):
    """Compara el pulso real de cada sesión de bici reciente con el esperado a esa potencia.

    Para cada sesión de bici de los últimos 14 días (20 min o más, con pulso y potencia), el
    pulso esperado sale de bike_hr_model con las sesiones de los días ANTERIORES (la propia
    sesión no cuenta, para que no se compare consigo misma). Diferencia = FC media real −
    esperada a su potencia media. Con 10 ppm o más de diferencia se avisa; con 6–9, «algo».
    Pulso alto para la potencia: fatiga, calor, deshidratación o el inicio de una enfermedad.
    Pulso bajo: puede ser fatiga acumulada (el pulso no sube) o el sensor leyendo mal.
    Si la sesión se hizo justo después de otra (mark_after_load), el pulso alto no es un aviso.
    Devuelve la lista de la más reciente a la más antigua.
    """
    if isinstance(today, str):
        today = date.fromisoformat(today)
    since = (today - timedelta(days=BIKE_CHECK_DAYS)).isoformat()
    out = []
    for a in acts or []:
        typ = a.get("activityType") or {}
        key = typ.get("typeKey") if isinstance(typ, dict) else str(typ)
        if sport_group(key) != "Ciclismo":
            continue
        start = a.get("startTimeLocal") or ""
        day = start[:10]
        hr, dur = a.get("averageHR"), a.get("duration") or 0
        pw = a.get("avgPower") or a.get("normPower")
        if not day or day < since or day > today.isoformat() or not hr or not pw or dur < 1200:
            continue
        model = bike_hr_model(acts, date.fromisoformat(day) - timedelta(days=1))
        exp = bike_hr(model, pw)
        if exp is None:
            continue
        diff = round(hr - exp)
        after = a.get("_after")
        if after and diff >= BIKE_CHECK_NOTE:
            level, text = "info", "pulso alto por la sesión anterior"
        elif diff >= BIKE_CHECK_WARN:
            level, text = "bad", "pulso alto para esa potencia"
        elif diff >= BIKE_CHECK_NOTE:
            level, text = "warn", "pulso algo alto para esa potencia"
        elif diff <= -BIKE_CHECK_WARN:
            level, text = "warn", "pulso bajo para esa potencia"
        elif diff <= -BIKE_CHECK_NOTE:
            level, text = "warn", "pulso algo bajo para esa potencia"
        else:
            level, text = "ok", "pulso normal para esa potencia"
        out.append({"day": day, "start": start, "minutes": round(dur / 60), "power": round(pw),
                    "hr": round(hr), "expected": exp, "diff": diff, "level": level, "text": text,
                    "n": model["n"], "after": after})
    out.sort(key=lambda x: x["start"], reverse=True)
    return out


def _is_hard(a):
    """¿Sesión dura? Por el efecto de Garmin (aeróbico 4 o más, o anaeróbico 2 o más) o, en bici,
    por intensidad: IF de 0,88 o más durante 20 min o más. El efecto aeróbico solo no basta: una
    prueba de rampa al límite es corta y Garmin le da 3,1 (17 de diciembre de 2026)."""
    if (a.get("te_aer") or 0) >= 4 or (a.get("te_ana") or 0) >= 2:
        return True
    return (sport_group(a.get("type")) == "Ciclismo" and (a.get("if") or 0) >= 0.88
            and (a.get("duration") or 0) >= 1200)


def _pace(sec):
    sec = round(sec)
    return f"{sec // 60}:{sec % 60:02d}"


def sport_versions(kind, z, ftp, prof, run_block):
    """La sesión del día en cada deporte: rodillo, elíptica, carrera, cinta y natación.

    Bici por potencia (FTP) y pulso; elíptica, carrera y cinta por pulso (tus zonas de Garmin);
    natación por tus ritmos por 100 m del último año (el pulso de muñeca en el agua no es fiable)
    y siempre seguida de elíptica o cinta, como sesión completa.
    """
    if kind == "descanso":
        return []
    z2, z3, z4, z5 = z.get("z2"), z.get("z3"), z.get("z4"), z.get("z5")

    def hr(a, b):
        return [a, b] if (a or b) else None

    def pw(a, b):
        return [round(ftp * a), round(ftp * b)] if ftp else None

    bm = prof.get("bike_hr")

    def bhr(a, b, fallback, floor=True, ceil=True):
        """Pulso de bici para ese rango de % de FTP, con tu relación pulso–potencia de bici.

        Sin sesiones de bici recientes con pulso y potencia, tus zonas de Garmin, pero sin
        mínimo: en bici el pulso suele ir más bajo que corriendo y manda la potencia.
        """
        p = pw(a, b)
        if not p:
            return fallback
        if bm:
            r = [bike_hr(bm, p[0]) if floor else None, bike_hr(bm, p[1]) if ceil else None]
            return r if (r[0] or r[1]) else None
        return hr(None, fallback[1]) if fallback and fallback[1] else None

    bike_note = ("Si vas en el rango de potencia y el pulso no cuadra, manda la potencia."
                 if bm and ftp else None)
    bike_note_int = ("En las series el pulso tarda 1–2 min en subir: manda la potencia y el pulso es orientativo."
                     if bm and ftp else None)

    easy_cap = hr(None, z2 - 1 if z2 else None)
    zone2 = hr(z2, z3 - 1 if z3 else None)
    zone4 = hr(z4, z5 - 1 if z5 else None)
    zone5 = hr(z5, None)
    sw_easy, sw_mid, sw_fast = prof.get("swim_easy"), prof.get("swim_mid"), prof.get("swim_fast")

    def swim_pace(kind_):
        if not sw_mid:
            return None
        return {"recuperacion": f"{_pace(sw_easy + 5)} o más lento",
                "suave": f"{_pace(sw_easy)} o más lento",
                "aerobico": f"{_pace(sw_mid)}–{_pace(sw_easy)}",
                "larga": f"{_pace(sw_mid)}–{_pace(sw_easy)}",
                "umbral": f"{_pace(sw_fast - 4)}–{_pace(sw_fast)}",
                "vo2": f"{_pace(sw_fast - 10)}–{_pace(sw_fast - 5)}"}[kind_]

    def v(sport, minutes=None, power=None, heart=None, pace=None, steps=(), note=None, ok=True, hr_label=None):
        return {"sport": sport, "minutes": minutes, "power": power, "hr": heart, "pace": pace,
                "steps": list(steps), "note": note, "ok": ok, "hr_label": hr_label}

    run_hr = prof.get("run_hr")
    run_note = (f"Ve por pulso: tus carreras del último año van de media a {round(run_hr)} ppm, así que irás bastante más lento de lo habitual. Si hace falta para no pasarte, camina a ratos."
                if run_hr and z2 and run_hr >= z2 else None)

    def running(sport, minutes, heart, steps, incline=None):
        if run_block:
            if sport == "Cinta":
                return v(sport, [40, 50], None, easy_cap, None,
                         ["Caminar a paso vivo con 6–10 % de inclinación.", "Sin correr: mueves el cuerpo sin impacto."],
                         f"Hoy sin correr: {run_block}. En su lugar, caminata inclinada.")
            return v(sport, None, None, None, None, [], f"Hoy no: {run_block}.", ok=False)
        st_ = list(steps)
        if incline:
            st_.insert(0, f"Pon la cinta al {incline} de inclinación (simula el aire de la calle).")
        return v(sport, minutes, None, heart, None, st_, run_note if kind in ("suave", "aerobico", "larga") else None)

    def swim(swim_min, swim_steps, dry_min, dry_hr, dry_steps, walk=False):
        """Natación y, después, elíptica o cinta (o repartido entre las dos): sesión completa.

        El ritmo es para la piscina; el pulso, para la elíptica o la cinta (en el agua el
        pulso de muñeca no es fiable). La duración es el total de las dos partes.
        """
        if run_block and not walk:
            cinta = f"solo caminando con 6–10 % de inclinación (hoy sin correr: {run_block})"
        elif walk:
            cinta = "caminando con 5–8 % de inclinación"
        else:
            cinta = "trote con 1 % de inclinación"
        # Las líneas que acaban en «:» son encabezados de cada parte (la pantalla no las numera)
        st_ = [f"Piscina, {swim_min[0]}–{swim_min[1]} min:"] + list(swim_steps)
        st_ += [f"Después, {dry_min[0]}–{dry_min[1]} min en elíptica o cinta, o repartidos entre las dos:"]
        st_ += list(dry_steps) + [f"Si eliges cinta: {cinta}."]
        return v("Natación", [swim_min[0] + dry_min[0], swim_min[1] + dry_min[1]], None, dry_hr,
                 swim_pace(kind), st_,
                 "Sesión completa: piscina y después elíptica o cinta. El ritmo es para la piscina y el pulso para la elíptica o la cinta.",
                 hr_label="Pulso en elíptica / cinta")

    if kind == "recuperacion":
        return [
            v("Rodillo", [30, 45], pw(.50, .60), bhr(.50, .60, easy_cap, floor=False), None, ["Muy suave, cadencia alta y cómoda.", "Sin ningún cambio de ritmo."]),
            v("Elíptica", [30, 40], None, easy_cap, None, ["Resistencia baja y movimiento fluido.", "Debes poder hablar sin esfuerzo."]),
            v("Carrera", None, None, None, None, [], "Hoy no: el impacto de correr no ayuda a recuperar.", ok=False),
            v("Cinta", [30, 40], None, easy_cap, None, ["Caminar a paso vivo con 5–8 % de inclinación.", "Sin correr."]),
            swim([20, 25], ["Nado continuo muy suave, con algún largo de técnica o espalda.", "Respiración cómoda cada 3 brazadas."],
                 [15, 20], easy_cap, ["Muy suave, resistencia baja: solo soltar piernas."], walk=True),
        ]
    if kind == "suave":
        return [
            v("Rodillo", [60, 75], pw(.58, .70), bhr(.58, .70, easy_cap, floor=False), None, ["10 min de calentamiento progresivo.", "45–60 min constantes en la parte baja del rango.", "5 min soltando."]),
            v("Elíptica", [50, 60], None, easy_cap, None, ["10 min suaves para entrar en calor.", "40–50 min constantes, resistencia moderada.", "Debes poder hablar todo el rato."]),
            running("Carrera", [35, 45], easy_cap, ["Trote muy suave y constante.", "Si el pulso se pasa del límite, camina hasta que baje."]),
            running("Cinta", [35, 45], easy_cap, ["Trote muy suave y constante.", "Si el pulso se pasa del límite, baja la velocidad o camina."], "1 %"),
            swim([25, 30], ["Nado continuo y relajado, sin series.", "Si quieres, 4 × 50 m de técnica a mitad."],
                 [25, 30], easy_cap, ["Constante y fácil, debajo del pulso indicado."]),
        ]
    if kind == "aerobico":
        return [
            v("Rodillo", [75, 90], pw(.65, .75), bhr(.65, .75, zone2), None, ["10 min de calentamiento.", "60–75 min en zona 2 sin picos.", "5 min soltando."], bike_note),
            v("Elíptica", [60, 75], None, zone2, None, ["10 min de calentamiento.", "45–60 min en zona 2, resistencia constante.", "5 min soltando."]),
            running("Carrera", [45, 60], zone2, ["10 min de trote muy suave.", "30–45 min en zona 2.", "5 min caminando."]),
            running("Cinta", [45, 60], zone2, ["10 min de trote muy suave.", "30–45 min en zona 2.", "5 min caminando."], "1 %"),
            swim([30, 35], ["200 m suaves de calentamiento.", "3 × 400 m con 30 s de descanso, a ritmo constante.", "100 m suaves."],
                 [35, 45], zone2, ["Zona 2 constante desde el principio: ya vienes caliente.", "5 min soltando al final."]),
        ]
    if kind == "larga":
        return [
            v("Bici", [120, 180], pw(.60, .72), bhr(.60, .72, hr(None, z3 - 1 if z3 else None), floor=False), None,
              ["Mejor en exterior. Ritmo cómodo todo el tiempo, sin cebarte en las subidas.", "Come algo cada 45 min y bebe cada 15–20 min."]),
            v("Rodillo", [90, 120], pw(.65, .75), bhr(.65, .75, hr(None, z3 - 1 if z3 else None), floor=False), None,
              ["10 min de calentamiento.", "75–105 min constantes en zona 2, sin picos: en rodillo no hay bajadas, por eso es más corto y algo más intenso que en exterior.",
               "Cada 20 min, 1 min de pie y cambia de postura.", "Ventilador, bebe cada 15 min y come algo pasada la hora.", "5 min soltando."], bike_note),
            v("Elíptica", [75, 90], None, zone2, None, ["Ritmo constante en zona 2.", "Bebe cada 15–20 min."]),
            running("Carrera", [70, 90], hr(None, z3 - 1 if z3 else None), ["Muy tranquilo, la mayor parte en zona 2.", "Bebe si pasa de 75 min."]),
            running("Cinta", [60, 75], zone2, ["Constante en zona 2.", "Cambia la inclinación entre 1 y 3 % cada 10 min para no cargar siempre igual."], "1 %"),
            swim([40, 50], ["Nado continuo largo, o 3 × 600 m con 45 s de descanso."],
                 [50, 70], zone2, ["Zona 2 constante; si repartes, por ejemplo 30 min de elíptica y 30 de cinta.", "Bebe cada 15–20 min."]),
        ]
    if kind == "umbral":
        return [
            v("Rodillo", [70, 80], pw(.95, 1.00), bhr(.95, 1.00, zone4), None,
              ["15 min de calentamiento con 3 aceleraciones de 30 s.", "3 × 10 min al rango indicado, con 5 min muy suaves entre bloques.", "10–15 min soltando."], bike_note_int),
            v("Elíptica", [60, 70], None, zone4, None,
              ["15 min de calentamiento.", "3 × 10 min en zona 4 subiendo resistencia, con 4 min suaves entre bloques.", "10 min soltando."]),
            running("Carrera", [55, 65], zone4,
                    ["15 min de trote suave con 4 aceleraciones cortas.", "3 × 8 min en zona 4, con 3 min de trote suave entre series.", "10 min soltando."]),
            running("Cinta", [55, 65], zone4,
                    ["15 min de trote suave.", "3 × 8 min en zona 4, con 3 min de trote suave entre series.", "10 min soltando."], "1 %"),
            swim([40, 45], ["300 m suaves y 4 × 50 m progresivos.", "5 × 200 m al ritmo indicado, con 30 s de descanso.", "200 m suaves."],
                 [20, 30], zone2, ["La parte dura ya está hecha en el agua: aquí, zona 2 sin series."]),
        ]
    if kind == "vo2":
        return [
            v("Rodillo", [65, 75], pw(1.10, 1.18), bhr(1.10, 1.18, zone5, ceil=False), None,
              ["15 min de calentamiento con 3 aceleraciones de 30 s.", "5 × 4 min al rango indicado, con 4 min muy suaves entre series.", "10–15 min soltando."], bike_note_int),
            v("Elíptica", [55, 65], None, zone5, None,
              ["15 min de calentamiento.", "5 × 3 min muy fuertes, con 3 min suaves entre series.", "10 min soltando."]),
            running("Carrera", [50, 60], zone5,
                    ["15 min de trote suave con 4 aceleraciones cortas.", "5 × 3 min fuertes, con 3 min de trote suave entre series.", "10 min soltando."]),
            running("Cinta", [50, 60], zone5,
                    ["15 min de trote suave.", "5 × 3 min fuertes, con 3 min de trote suave entre series.", "10 min soltando."], "2 %"),
            swim([35, 45], ["300 m suaves y 4 × 50 m progresivos.", "8 × 100 m al ritmo indicado, con 20–30 s de descanso.", "200 m suaves."],
                 [20, 30], zone2, ["La parte dura ya está hecha en el agua: aquí, zona 2 sin series."]),
        ]
    return []


def recommend(rows, acts, today, zones=None, ftp=None, prof=None):
    """Elige el entreno de hoy (o de mañana si hoy ya hay actividad).

    rows: salida de compute(). acts: [{day, duration, type, te_aer, te_ana, if}].
    zones: {z1..z5: suelo de cada zona en ppm}. ftp: vatios.
    Las reglas siguen las guías de VFC del AIS, el modelo forma/fatiga, el ratio
    agudo:crónico y la monotonía de Foster, y lo que mejor te ha funcionado en tu histórico
    (constancia, salidas largas y unas dos sesiones duras por semana).
    """
    if not rows:
        return None
    R = {r["day"]: r for r in rows}
    t = date.fromisoformat(today)
    trained_today = any(a["day"] == today for a in acts)
    target = t + timedelta(days=1) if trained_today else t
    last = target - timedelta(days=1)          # último día que cuenta como pasado
    lastd = last.isoformat()

    by_day = {}
    for a in acts:
        by_day.setdefault(a["day"], []).append(a)

    def window(n):
        return [(last - timedelta(days=i)).isoformat() for i in range(n)]

    streak = 0
    d = last
    while by_day.get(d.isoformat()):
        streak += 1
        d -= timedelta(days=1)
    hard3 = sum(1 for x in window(3) for a in by_day.get(x, []) if _is_hard(a))
    hard7 = sum(1 for x in window(7) for a in by_day.get(x, []) if _is_hard(a))
    hard_yday = any(_is_hard(a) for a in by_day.get(lastd, []))
    hard_days = sorted({a["day"] for a in acts if _is_hard(a) and a["day"] <= lastd})
    days_since_hard = (target - date.fromisoformat(hard_days[-1])).days if hard_days else 99
    long_days = sorted({a["day"] for a in acts if (a.get("duration") or 0) >= 7200 and a["day"] <= lastd})
    days_since_long = (target - date.fromisoformat(long_days[-1])).days if long_days else 99

    # «Estoy malo», vuelta gradual o alarma reciente (ver malo.py)
    enf = malo.estado((prof or {}).get("malo"), rows, target,
                      [a["day"] for a in acts if (a.get("type") or "") not in ("walking", "hiking")],
                      (prof or {}).get("malo_notas") or [], (prof or {}).get("bike_check"), (prof or {}).get("alarma_ok"))
    fase = enf["fase"] if enf else None

    # Estado: la fila del último día pasado (forma, fatiga, ratio, monotonía al cierre de ese día)
    st = R.get(lastd) or rows[-1]
    form = None
    if st.get("ctl") and st["ctl"] >= 10:
        form = (st["ctl"] - st["atl"]) / st["ctl"] * 100   # frescura al empezar el día objetivo
    # Recuperación: la noche más reciente medida (hoy por la mañana, o la última que haya)
    morning = R.get(target.isoformat()) if not trained_today else None
    rec = morning if morning and morning.get("hrv") is not None else R.get(today) or st
    # Sin VFC ni FC en reposo de la noche (el reloj aún no ha sincronizado): la última noche medida
    pend = (prof or {}).get("night_pending")
    if rec.get("hrv") is None and rec.get("rhr") is None:
        prev_night = next((R[x] for x in sorted(R, reverse=True) if x <= today
                           and (R[x].get("hrv") is not None or R[x].get("rhr") is not None)), None)
        if prev_night:
            rec = prev_night
    hrv, lo, hi, hrv7 = rec.get("hrv"), rec.get("hrv_lo"), rec.get("hrv_hi"), rec.get("hrv7")
    rhr, base, sd = rec.get("rhr"), rec.get("rhr_base"), rec.get("rhr_sd")
    sleep = rec.get("sleep")
    hrv_low_streak = 0
    for x in sorted(R)[::-1]:
        if x > (target.isoformat() if morning else today):
            continue
        r = R[x]
        if r.get("hrv") is None:
            continue
        if r.get("hrv_lo") is not None and r["hrv"] < r["hrv_lo"]:
            hrv_low_streak += 1
        else:
            break

    hrv_low = hrv is not None and lo is not None and hrv < lo
    hrv7_low = hrv7 is not None and lo is not None and hrv7 < lo
    hrv7_high = hrv7 is not None and hi is not None and hrv7 > hi
    rhr_high = rhr is not None and base is not None and sd is not None and rhr > base + sd
    acwr = st.get("acwr")
    mono = st.get("mono")

    why = []

    def add(level, text):
        why.append({"level": level, "text": text})

    if pend and not trained_today:
        d_ = date.fromisoformat(rec.get("day") or today)
        add("warn", f"Aún no están los datos de esta noche (el reloj no los ha sincronizado): el entreno sale "
                    f"con los de la noche del {DIAS[d_.weekday()]} {d_.day}. Sincroniza el reloj con Garmin "
                    f"Connect y vuelve a pulsar Actualizar.")

    # La frescura en % solo es fiable con algo de forma física acumulada
    form_ok = form is not None and (st.get("ctl") or 0) >= 30
    fatigued = (form_ok and form < -20) or hard3 >= 2 or hrv7_low or hrv_low
    # Descanso, recuperación y rodaje suave solo si lo pide el cuerpo (VFC, FC en reposo, sueño).
    # Las señales que salen solo de la carga quitan la intensidad, pero no el entreno: zona 2.
    body_tired = hrv7_low or hrv_low or rhr_high
    load_cap = []
    # Días seguidos y monotonía, solos, no quitan la intensidad (si no, entrenando a diario nunca
    # habría series): solo se avisan. Quitan la intensidad si además hay otra señal de carga.
    load_info = []

    # ---- elección (de más a menos restrictivo)
    kind = None
    # Descanso
    if hrv_low_streak >= 4:
        kind = "descanso"; add("bad", f"Tu VFC lleva {hrv_low_streak} noches por debajo de tu rango normal.")
    if hrv_low and rhr_high and hrv_low_streak >= 2:
        kind = "descanso"; add("bad", "VFC baja y FC en reposo alta varios días: puede ser cansancio acumulado o el inicio de una enfermedad.")
    if streak >= 6 and body_tired:
        kind = "descanso"; add("warn", f"Llevas {streak} días seguidos entrenando y tu VFC o tu FC en reposo ya lo acusan: toca un día libre para asimilar.")
    elif streak >= 6 and fatigued:
        load_cap.append(f"Llevas {streak} días seguidos y la carga acumulada es alta.")
    if form_ok and form < -30 and hrv7_low:
        kind = "descanso"; add("bad", "Mucha fatiga acumulada y la VFC ya lo acusa.")
    if sleep is not None and sleep < 5.5 and (hrv_low or rhr_high):
        kind = "descanso"; add("warn", f"Has dormido solo {_es(sleep, 1)} h y la recuperación sale baja.")

    # Recuperación activa
    if kind is None:
        triggers = []
        if 2 <= hrv_low_streak <= 3:
            triggers.append(f"Tu VFC lleva {hrv_low_streak} noches por debajo de tu rango normal.")
        if hrv_low and rhr_high and hrv_low_streak < 2:
            triggers.append("VFC baja y FC en reposo alta a la vez.")
        if form_ok and form < -40:
            if body_tired:
                triggers.append(f"La fatiga supera mucho a tu forma física (frescura {_es(form, 0)} %) y tu cuerpo lo acusa.")
            else:
                load_cap.append(f"La fatiga supera mucho a tu forma física (frescura {_es(form, 0)} %).")
        if triggers:
            kind = "recuperacion"
            for x in triggers:
                add("warn", x)

    soft = []   # señales del cuerpo: rodaje suave
    # Cómo te sentiste (lo que anotas tras cada sesión): también es el cuerpo hablando
    feel = [f for f in (prof or {}).get("feelings") or []
            if 0 < (target - date.fromisoformat(f["day"])).days <= 2]
    pain = next((f for f in sorted(feel, key=lambda f: f["day"], reverse=True) if f.get("pain")), None)
    hard_feel = next((f for f in feel if (target - date.fromisoformat(f["day"])).days == 1
                      and (f.get("rpe") or 0) >= 8 and f.get("done") in ("aerobico", "suave")), None)
    if hard_feel:
        dh = date.fromisoformat(hard_feel["day"])
        soft.append(f"El {DIAS[dh.weekday()]} {dh.day}, una sesión de {'zona 2' if hard_feel['done'] == 'aerobico' else 'rodaje suave'} "
                    f"te costó un {hard_feel['rpe']}/10: tu cuerpo va cargado.")
    if hrv_low and hrv_low_streak < 2 and not rhr_high:
        soft.append("Tu VFC de anoche está por debajo de tu rango normal.")
    if rhr_high and not hrv_low:
        soft.append("Tu FC en reposo está más alta de lo normal.")
    # señales solo de carga: sin intensidad, pero entreno normal
    if form_ok and -40 <= form < -30:
        load_cap.append(f"La fatiga supera a tu forma física (frescura {_es(form, 0)} %).")
    if acwr is not None and acwr > 1.5:
        load_cap.append(f"Has subido la carga muy deprisa (ratio agudo:crónico {_es(acwr, 2)}).")
    if streak >= 6 and not fatigued and not body_tired:
        load_info.append(f"Llevas {streak} días seguidos entrenando.")
    if pain:
        dp = date.fromisoformat(pain["day"])
        until = dp + timedelta(days=2)
        load_cap.append(f"Anotaste molestias el {DIAS[dp.weekday()]} {dp.day}"
                        + (f" («{pain['note']}»)" if pain.get("note") else "")
                        + f": sin intensidad y sin impacto (nada de carrera) hasta el {DIAS[until.weekday()]} {until.day}. "
                        "Si al día siguiente sigues notándolas, vuelve a anotarlo en la sesión de ese día.")
    if hard3 >= 2:
        load_cap.append(f"Llevas {hard3} sesiones duras en los últimos 3 días.")
    elif hard_yday:
        load_cap.append(f"{'Hoy has hecho' if trained_today else 'Ayer hiciste'} una sesión dura.")
    if mono is not None and mono > 2 and streak >= 4:
        load_info.append(f"Semana muy monótona (monotonía {_es(mono, 2)}) y {streak} días seguidos.")
    elif 5 <= streak < 6:
        load_info.append(f"Llevas {streak} días seguidos entrenando.")
    if soft and kind is None:
        kind = "suave"
    for x in soft:
        add("warn", x)
    for x in load_cap + load_info:
        add("warn", x)

    ready = ((hrv is not None or rhr is not None) and not hrv_low and not hrv7_low and not rhr_high
             and (not form_ok or form >= -20) and (acwr is None or acwr <= 1.3))
    if kind is None and target.weekday() >= 5 and days_since_long >= 6:
        kind = "larga"
        add("ok", f"Tu última salida de 2 horas o más fue hace {days_since_long if days_since_long < 99 else 'mucho'} días. Las salidas largas son lo que más te ha hecho mejorar en bici.")
    goal = weekly_goal(rows, target, (prof or {}).get("goal_ramp"))
    # La semana en la que has estado malo no se persigue la carga: el objetivo queda en pausa
    lunes = target - timedelta(days=target.weekday())
    goal_pause = bool(goal) and (fase in ("malo", "vuelta") or any(
        malo.en_malo((prof or {}).get("malo"), (lunes + timedelta(days=i)).isoformat()) for i in range(target.weekday() + 1)))
    if goal_pause:
        goal = None
    max_hard = 1 if goal and goal["deload"] else 2   # en semana de descarga, una sola sesión dura
    if kind is None and ready and not load_cap and hard7 < max_hard and days_since_hard >= 2:
        kind = "vo2" if (hrv7_high and days_since_hard >= 4) else "umbral"
        add("ok", "Estás recuperado: VFC y FC en reposo en tu rango normal.")
        add("ok", f"Llevas {hard7} sesiones duras esta semana; en tus mejores bloques hacías unas 2.")
    if kind is None:
        kind = "aerobico"
        if load_cap:
            add("ok", "Tu cuerpo no pide parar: entreno normal en zona 2, sin intensidad por la carga acumulada.")
        elif hard7 >= 2:
            add("ok", f"Ya llevas {hard7} sesiones duras esta semana: el resto, en zona 2.")
        elif not ready:
            add("ok", "Recuperación correcta, aunque no del todo para meter intensidad.")
        else:
            add("ok", "Toca volumen en zona 2, la base de tus mejores bloques.")

    # Estar malo manda sobre todo lo demás; la vuelta y la alarma solo pueden suavizar el entreno
    if fase == "malo":
        kind = "descanso"
        why[:] = []
        dm = date.fromisoformat(enf["desde"])
        add("bad", f"Marcaste que estás malo desde el {DIAS[dm.weekday()]} {dm.day}.")
        if hrv is not None and rhr is not None and not hrv_low and not rhr_high:
            add("warn", "La VFC y el pulso de la noche salen normales, pero eso no quiere decir que ya estés bien: manda cómo te notas.")
    elif enf:
        antes = kind
        kind = malo.limita(kind, enf["kind"])
        if kind != antes:
            why[:] = [w for w in why if w["level"] != "ok"]
        if fase == "vuelta":
            txt = f"Vuelta gradual tras {enf['dias']} {'día' if enf['dias'] == 1 else 'días'} malo: escalón {enf['paso']} de {enf['pasos']}, {enf['texto']}."
            if enf["repite"]:
                txt += " Lo repites porque la última sesión no te sentó bien."
        elif fase == "fin":
            txt = f"Acabas de terminar la vuelta tras estar malo: {malo.FIN_DIAS} días más sin salidas largas ni intensidad."
        elif enf.get("noche") and (target - date.fromisoformat(enf["noche"]["day"])).days <= malo.ALARMA_DIAS:
            n_ = enf["noche"]
            dn = date.fromisoformat(n_["day"])
            txt = (f"La noche del {DIAS[dn.weekday()]} {dn.day} salió muy alterada (FC en reposo {n_['rhr']}, lo tuyo es {n_['rhr_n']}; "
                   f"VFC {n_['hrv']}, con una media de {n_['hrv_n']}). Aunque las siguientes salgan bien, sigue contando {malo.ALARMA_DIAS} días.")
        else:
            txt = "Anotaste que estabas enfermo: hoy, como mucho, algo suave. Si sigues mal, márcalo y descansa."
        why.insert(0, {"level": "warn", "text": txt})

    if fase != "malo" and hrv is not None and lo is not None and not hrv_low and not any("VFC" in w["text"] for w in why):
        add("ok", "Tu VFC está dentro de tu rango normal.")
    if fase != "malo" and rhr is not None and base is not None and not rhr_high and not any("FC en reposo" in w["text"] for w in why):
        add("ok", "Tu FC en reposo está en tu nivel normal.")

    # Pulso real frente al esperado en tu última sesión de bici (si fue hace 2 días o menos).
    # Solo avisa: no cambia el entreno, porque una sola sesión puede ser calor o el sensor.
    # Las hechas justo después de otra sesión no valen: ya empiezan con el pulso alto.
    chk = [c for c in (prof or {}).get("bike_check") or [] if not c.get("after")]
    if chk and fase != "malo" and (target - date.fromisoformat(chk[0]["day"])).days <= 2:
        c = chk[0]
        d = date.fromisoformat(c["day"])
        cuando = f"{DIAS[d.weekday()]} {d.day}"
        if c["diff"] >= BIKE_CHECK_WARN:
            add("warn", f"El {cuando} fuiste a {c['hr']} ppm a {c['power']} W, {c['diff']} más de lo normal para "
                        f"ti a esa potencia ({c['expected']}): puede ser fatiga, calor, deshidratación o el inicio "
                        f"de un catarro. Si en este entreno vuelve a pasar, quédate en la parte baja de vatios o acórtalo.")
        elif c["diff"] <= -BIKE_CHECK_WARN:
            add("warn", f"El {cuando} fuiste a {c['hr']} ppm a {c['power']} W, {-c['diff']} menos de lo normal para "
                        f"ti a esa potencia ({c['expected']}): puede ser fatiga acumulada (el pulso no sube) o el sensor.")
        elif abs(c["diff"]) < BIKE_CHECK_NOTE:
            add("ok", f"El {cuando} tu pulso fue el normal para la potencia que moviste.")

    # ---- prescripción
    z = zones or {}

    def pw(a, b):
        return [round(ftp * a), round(ftp * b)] if ftp else None

    z2, z3, z4, z5 = z.get("z2"), z.get("z3"), z.get("z4"), z.get("z5")
    P = {
        "descanso": dict(title="Descanso", minutes=None, power=None, hr=None,
                         summary="Día libre. Como mucho, un paseo o movilidad suave.",
                         steps=["Sin entreno. Si te apetece moverte, paseo de 20–30 min o estiramientos."]),
        "recuperacion": dict(title="Recuperación activa", minutes=[30, 45], power=pw(.50, .60),
                             hr=[None, z2 - 1] if z2 else None,
                             summary="Muy suave y corto, para mover las piernas sin sumar fatiga.",
                             steps=["Rodillo muy suave, cadencia alta y cómoda.", "Alternativa: 20–30 min de piscina tranquila."]),
        "suave": dict(title="Rodaje suave", minutes=[60, 75], power=pw(.58, .70),
                      hr=[None, z2 - 1] if z2 else None,
                      summary="Constante y fácil: debes poder hablar todo el rato.",
                      steps=["10 min de calentamiento progresivo.", "45–60 min constantes en la parte baja del rango.", "5 min soltando."]),
        "aerobico": dict(title="Fondo aeróbico", minutes=[75, 90], power=pw(.65, .75),
                         hr=[z2, z3 - 1] if z2 and z3 else None,
                         summary="Zona 2 sostenida: la base que más te ha funcionado.",
                         steps=["10 min de calentamiento.", "60–75 min en zona 2 sin picos.", "5 min soltando."]),
        "larga": dict(title="Salida larga", minutes=[120, 180], power=pw(.60, .72),
                      hr=[None, z3 - 1] if z3 else None,
                      summary="Larga y tranquila, mejor en exterior. Come y bebe desde el principio.",
                      steps=["Ritmo cómodo todo el tiempo, sin cebarte en las subidas.", "Come algo cada 45 min y bebe cada 15–20 min."]),
        "umbral": dict(title="Umbral", minutes=[70, 80], power=pw(.95, 1.00),
                       hr=[z4, z5 - 1] if z4 and z5 else None,
                       summary="Calidad: 3 bloques de 10 minutos a tu umbral.",
                       steps=["15 min de calentamiento con 3 aceleraciones de 30 s.",
                              "3 × 10 min al rango indicado, con 5 min muy suaves entre bloques.",
                              "10–15 min soltando."]),
        "vo2": dict(title="Intervalos VO2máx", minutes=[65, 75], power=pw(1.10, 1.18),
                    hr=[z5, None] if z5 else None,
                    summary="Calidad: 5 series de 4 minutos fuertes.",
                    steps=["15 min de calentamiento con 3 aceleraciones de 30 s.",
                           "5 × 4 min al rango indicado, con 4 min muy suaves entre series.",
                           "10–15 min soltando."]),
    }[kind]
    if fase == "malo":
        P = malo.descanso_malo(enf)
    rest_if = []
    if kind not in ("descanso",):
        if lo is not None:
            rest_if.append(f"tu VFC de esa noche sale por debajo de {_es(lo, 1)} ms")
        if base is not None and sd is not None:
            rest_if.append(f"tu FC en reposo llega a {math.floor(base + sd) + 1} ppm o más")

    # Carrera: el impacto necesita unas 48 h tras una carrera dura
    RUN = ("running", "treadmill_running", "trail_running", "track_running", "street_running")
    runs2 = [a for x in window(2) for a in by_day.get(x, []) if (a.get("type") or "") in RUN]
    run_block = None
    if any(_is_hard(a) for a in runs2):
        run_block = "corriste fuerte hace menos de 48 h y el impacto necesita más recuperación"
    elif runs2 and kind in ("umbral", "vo2"):
        run_block = "corriste en los dos últimos días: mejor no sumar series de impacto"
    if fase == "vuelta" and enf["paso"] < 3:
        run_block = "vuelves de estar malo, primero sin impacto"
    if pain:
        run_block = "anotaste molestias hace poco: mejor sin impacto"
    sports = sport_versions(kind, z, ftp, prof or {}, run_block)
    apply_goal(sports, kind, goal)
    # Zona 2: corta o larga según el día anterior
    dose = None
    if fase == "vuelta" and kind == enf["kind"]:
        malo.recorta(sports, enf)
        P = dict(P, title=f"Vuelta {enf['paso']} de {enf['pasos']}: {['muy suave', 'suave', 'zona 2 corta'][enf['paso'] - 1]}",
                 minutes=enf["minutos"], summary="Corta y fácil. Si te sienta bien, la próxima sube un escalón.")
    elif kind == "aerobico":
        ref = goal["avg_day"] if goal and not goal["deload"] else st.get("ctl")
        drift = ((prof or {}).get("drift") or {}).get(lastd)
        dose, motive = pick_dose(st.get("load") if st.get("day") == lastd else 0, ref, drift)
        if fase in ("aviso", "fin"):
            dose, motive = "corta", "aviso"
        apply_dose(sports, dose, None if fase in ("aviso", "fin") else goal)
    # Prueba de referencia: en un día de zona 2, si la última fue hace 14 días o más (o nunca) y
    # el día anterior no hubo sesión dura (el pulso saldría alterado)
    tst = (prof or {}).get("test") or {}
    tw, tlast = tst.get("watts"), tst.get("last")
    is_test = bool(kind == "aerobico" and not enf and tw and ftp and days_since_hard >= 2
                   and (not tlast or (target - date.fromisoformat(tlast)).days >= 14))
    if is_test:
        for v in sports:
            if v["sport"] == "Rodillo":
                v.update(minutes=[45, 45], minutes_range=None, power=[tw, tw], hr=None, hr_label=None,
                         note="Prueba de referencia: el pulso no es un objetivo, es lo que se mide.",
                         steps=[f"10 min de calentamiento, subiendo poco a poco hasta {tw} W.",
                                f"30 min a {tw} W fijos (modo ERG si tu rodillo lo tiene), sin cambiar de postura ni de cadencia más de lo necesario.",
                                "5 min suaves.",
                                "Mismas condiciones que las otras veces: ventilador, hora parecida y sin intensidad el día anterior."])
        dl = date.fromisoformat(tlast) if tlast else None
        add("ok", f"Toca tu prueba de referencia ({'la primera' if not dl else f'la última fue el {DIAS[dl.weekday()]} {dl.day} de {MESES[dl.month - 1]}'}): "
                  f"30 min a {tw} W fijos para medir tu forma en condiciones idénticas. Si hoy haces otro deporte, te la vuelve a proponer otro día.")
        P = dict(P, title="Prueba de referencia",
                 summary=f"Zona 2 con 30 min fijos a {tw} W en rodillo: la medición más limpia de tu forma.")
    if dose and not is_test:
        P = dict(P, title=f"Fondo aeróbico {'corto' if dose == 'corta' else 'largo'}",
                 minutes=next((v["minutes"] for v in sports if v["sport"] == "Rodillo"), P["minutes"]),
                 summary="Zona 2 corta y sin intensidad, para no precipitarse." if motive == "aviso"
                 else "Zona 2 corta: menos hoy para poder hacer más el próximo día." if dose == "corta"
                 else "Zona 2 larga: el día anterior fue ligero, así que hoy toca volumen.")
        cual = "Hoy" if trained_today else "Ayer"
        if motive == "desacople":
            add("warn", f"{cual} el pulso se te fue un {_es(drift, 1)} % en la segunda mitad: toca la versión corta. "
                        "Quédate en la parte baja de vatios y mira si se repite.")
        elif motive == "aviso":
            pass
        elif motive == "lleno":
            add("ok", f"{cual} hiciste un día completo (carga {round(st.get('load') or 0)}): toca la versión corta, para no repetir la misma dosis.")
        else:
            add("ok", f"{cual} fue un día ligero o libre: toca la versión larga.")
    if goal and dose and fase not in ("aviso", "fin"):
        add("ok", {"detras": "Vas por detrás de tu objetivo de la semana: las sesiones cortas de zona 2 se alargan.",
                   "en_camino": "Vas en camino con tu objetivo de la semana.",
                   "delante": "Vas por delante de tu objetivo de la semana.",
                   "cumplido": "Ya has cumplido la carga de la semana: los días largos se acortan."}[goal["status"]]
            if not goal["deload"] else "Semana de descarga: todo más corto para asimilar lo de las últimas semanas.")
    if goal and kind == "larga":
        add("ok", {"detras": "Vas por detrás de tu objetivo de la semana: hoy, la duración larga.",
                   "en_camino": "Vas en camino con tu objetivo de la semana.",
                   "delante": "Vas por delante de tu objetivo de la semana: hoy basta con la duración corta.",
                   "cumplido": "Ya has cumplido la carga de la semana: hoy, la duración corta."}[goal["status"]]
            if not goal["deload"] else "Semana de descarga: duración corta para asimilar lo de las últimas semanas.")
    return {
        "day": target.isoformat(),
        "label": ("Hoy" if not trained_today else "Mañana") + f", {DIAS[target.weekday()]} {target.day} de {MESES[target.month - 1]}",
        "trained_today": trained_today, "kind": kind, **P, "dose": dose, "sports": sports, "is_test": is_test,
        "why": why, "rest_if": rest_if, "ftp": ftp, "zones_source": z.get("source"),
        "bike_hr": (prof or {}).get("bike_hr"), "bike_check": (prof or {}).get("bike_check"),
        "goal": goal, "goal_pause": goal_pause, "malo": enf,
        "state": {"streak": streak, "hard3": hard3, "hard7": hard7, "days_since_long": days_since_long if days_since_long < 99 else None,
                  "form": round(form, 1) if form is not None else None, "hrv": hrv, "hrv_lo": lo, "rhr": rhr},
    }


# ---------------------------------------------------------------- objetivo: subir la forma

GOAL_K = (41 / 42) ** 7     # cuánto queda de la forma física tras 7 días sin cargar (media de 42 días)
GOAL_DELOAD = -4            # semana de descarga: la forma física baja unos 4 puntos para asimilar
GOAL_BUILD_MIN = 1.5        # una semana «de subida» es la que subió al menos 1,5 puntos
GOAL_BUILD_WEEKS = 3        # tras 3 semanas de subida seguidas, una de descarga


def weekly_goal(rows, target, ramp):
    """Objetivo de la semana para subir la forma física (CTL) unos `ramp` puntos.

    Semana de lunes a domingo. Forma física al empezar la semana = la del domingo anterior (F0).
    Como la forma física es una media exponencial de 42 días de la carga diaria, para acabar el
    domingo en F1 hace falta una carga media diaria L = (F1 − F0 × k) / (1 − k), con
    k = (41/42)^7 ≈ 0,845; carga de la semana = 7 × L. F1 = F0 + ramp, salvo en semana de
    descarga (tras 3 semanas seguidas subiendo al menos 1,5 puntos), en la que F1 = F0 − 4.
    Lo que falta se reparte entre los días que quedan (incluido el del entreno) y se compara con
    la media de la semana: 15 % o más por encima = vas por detrás; 15 % o más por debajo = vas
    por delante. target: date del entreno. Devuelve None si no hay datos o ramp es 0.
    """
    if not ramp or not rows:
        return None
    R = {r["day"]: r for r in rows}
    monday = target - timedelta(days=target.weekday())

    def ctl_at(d):
        r = R.get(d.isoformat())
        return r.get("ctl") if r else None

    f0 = ctl_at(monday - timedelta(days=1))
    if f0 is None or f0 < 10:
        return None
    builds = 0
    for w in range(1, 9):
        end = monday - timedelta(days=1 + 7 * (w - 1))
        a, b = ctl_at(end - timedelta(days=7)), ctl_at(end)
        if a is None or b is None or b - a < GOAL_BUILD_MIN:
            break
        builds += 1
    deload = builds >= GOAL_BUILD_WEEKS
    f1 = f0 + (GOAL_DELOAD if deload else ramp)
    daily = max(0.0, (f1 - f0 * GOAL_K) / (1 - GOAL_K))
    week_load = 7 * daily
    done = sum((R.get((monday + timedelta(days=i)).isoformat()) or {}).get("load") or 0
               for i in range(target.weekday()))
    days_left = 7 - target.weekday()
    need = max(0.0, week_load - done)
    per_day = need / days_left
    ratio = per_day / daily if daily else 0
    if need <= 0:
        status, bias = "cumplido", "bajo"
    elif ratio >= 1.35:
        status, bias = "detras", "muy alto"
    elif ratio >= 1.15:
        status, bias = "detras", "alto"
    elif ratio <= 0.85:
        status, bias = "delante", "bajo"
    else:
        status, bias = "en_camino", "medio"
    if deload:
        bias = "bajo"
    return {"ramp": ramp, "deload": deload, "builds": builds, "week_start": monday.isoformat(),
            "ctl_start": round(f0, 1), "ctl_goal": round(f1, 1), "ctl_now": round(ctl_at(target - timedelta(days=1)) or f0, 1),
            "week_load": round(week_load), "done": round(done), "need": round(need), "days_left": days_left,
            "per_day": round(per_day), "avg_day": round(daily), "status": status, "bias": bias}


DOSE_FULL = 0.75        # el día anterior cuenta como lleno si su carga llegó al 75 % de un día medio
DOSE_DRIFT = 8          # desacople o deriva (%) a partir de la cual al día siguiente toca la corta
# Minutos de zona 2 en rodillo según cómo vaya la semana: (corta, larga). La larga no llega a 2 h
# para que no cuente como salida larga.
DOSE = {"descarga": (40, 65), "cumplido": (50, 75), "bajo": (50, 90), "medio": (55, 115),
        "alto": (70, 115), "muy alto": (80, 115)}


def pick_dose(day_load, ref, drift=None):
    """Zona 2 corta o larga, según el día anterior: así se alternan días cargados y ligeros.

    Corta si la última sesión tuvo un desacople alto o si el día anterior fue lleno; larga si fue
    ligero o libre. Devuelve (dosis, motivo): motivo "desacople", "lleno" o "ligero".
    """
    if drift is not None and drift >= DOSE_DRIFT:
        return "corta", "desacople"
    if ref and (day_load or 0) >= DOSE_FULL * ref:
        return "corta", "lleno"
    return "larga", "ligero"


def apply_dose(versions, dose, goal):
    """Pone la duración de la zona 2 corta o larga en cada deporte, a escala de la del rodillo.

    Corriendo, la larga no pasa del máximo del rango normal, por el impacto.
    """
    g = goal or {}
    row = DOSE["descarga" if g.get("deload") else "cumplido" if g.get("status") == "cumplido" else g.get("bias", "medio")]
    for v in versions:
        m = v.get("minutes")
        if not m or not v.get("ok", True):
            continue
        lo, hi = m
        base = row[0 if dose == "corta" else 1] / 82.5          # 82,5 = mitad del rango de rodillo (75–90)
        x = 5 * round((lo + hi) / 2 * base / 5)
        run = v["sport"] in ("Carrera", "Cinta")
        if run:
            x = min(x, hi)
        x = max(x, 30)
        v["minutes"] = [x, x]
        v["minutes_range"] = [x - 5, x + 10] if dose == "corta" else [x - 15, x if run else x + 10]
        if v["sport"] == "Natación":
            pool = max(25, 5 * round(x * .45 / 5))
            head = {"Piscina": f"Piscina, {pool} min:", "Después": f"Después, {x - pool} min en elíptica o cinta, o repartidos entre las dos:"}
            v["steps"] = [head.get(t.split(",")[0], t) if t.endswith(":") else t for t in v.get("steps") or []]
            if dose == "corta":
                v["steps"] = [t.replace("3 × 400 m", "2 × 400 m") for t in v["steps"]]
        else:
            v["steps"] = [re.sub(r"\d+–\d+ min en zona 2", f"{x - 15} min en zona 2", t) for t in v.get("steps") or []]


def apply_goal(versions, kind, goal):
    """Elige la duración de la salida larga según el objetivo: por delante o en descarga, la parte
    baja del rango; en camino, el medio; por detrás, la alta. La zona 2 va por apply_dose. Las
    sesiones de calidad, suaves, de recuperación y el descanso no se tocan.
    """
    if not goal or kind != "larga":
        return
    for v in versions:
        m = v.get("minutes")
        if not m or not v.get("ok", True):
            continue
        lo, hi = m
        x = {"bajo": lo, "medio": 5 * round((lo + hi) / 10)}.get(goal["bias"], hi)
        v["minutes_range"] = [lo, hi]
        v["minutes"] = [x, x]


# ---------------------------------------------------------------- resumen semanal

def weekly(acts):
    """acts: [{day, type, duration, distance, load}] → una fila por semana (de lunes a domingo)."""
    weeks = {}
    for a in acts:
        try:
            d = date.fromisoformat(a["day"])
        except Exception:
            continue
        monday = (d - timedelta(days=d.weekday())).isoformat()
        w = weeks.setdefault(monday, {"week": monday, "n": 0, "hours": 0.0, "km": 0.0, "load": 0.0,
                                      "by": {g: 0.0 for g in SPORT_GROUPS}})
        h = (a.get("duration") or 0) / 3600
        w["n"] += 1
        w["hours"] += h
        w["km"] += (a.get("distance") or 0) / 1000
        w["load"] += a.get("load") or 0
        w["by"][sport_group(a.get("type"))] += h
    out = []
    for k in sorted(weeks):
        w = weeks[k]
        out.append({**w, "hours": round(w["hours"], 2), "km": round(w["km"], 1), "load": round(w["load"]),
                    "by": {g: round(v, 2) for g, v in w["by"].items()}})
    return out
