"""Comparaciones contigo mismo: curva de potencia, tu mejor versión, prueba de referencia,
año contra año y récords personales. Todas las fórmulas están en «Cómo se calcula»."""
from datetime import date, timedelta

import forma
import sesion

CURVE = [(1, "1 s"), (5, "5 s"), (10, "10 s"), (30, "30 s"), (60, "1 min"), (120, "2 min"), (300, "5 min"),
         (600, "10 min"), (1200, "20 min"), (1800, "30 min"), (3600, "60 min"), (7200, "2 h")]
WALK = ("walking", "hiking")


def _type(a):
    return sesion._type(a)


def _day(a):
    return (a.get("startTimeLocal") or "")[:10]


def _month_es(d):
    return f"{forma.MESES[d.month - 1]} de {d.year}"


# ---------------------------------------------------------------- curva de potencia

def power_curve(acts, today):
    """Mejor potencia media para cada duración (de los resúmenes de Garmin: maxAvgPower_N) en los
    últimos 90 días, en el último año y en todo el histórico, con el día de la mejor marca.
    FTP estimado = el mayor de 95 % de la mejor de 20 min y la mejor de 60 min, de los últimos 90 días."""
    d90 = (today - timedelta(days=90)).isoformat()
    d365 = (today - timedelta(days=365)).isoformat()
    out = []
    for secs, label in CURVE:
        k = f"maxAvgPower_{secs}"
        best = {"d90": None, "d365": None, "all": None}
        for a in acts:
            v = a.get(k)
            if not v or forma.sport_group(_type(a)) != "Ciclismo":
                continue
            d = _day(a)
            for key, since in (("d90", d90), ("d365", d365), ("all", "")):
                if d >= since and (best[key] is None or v > best[key][0]):
                    best[key] = (v, d)
        if best["all"] is None:
            continue
        out.append({"secs": secs, "label": label,
                    **{k2: round(v[0]) if v else None for k2, v in best.items()},
                    **{k2 + "_day": v[1] if v else None for k2, v in best.items()}})
    by = {x["secs"]: x for x in out}
    ftp = None
    if by.get(1200, {}).get("d90") or by.get(3600, {}).get("d90"):
        ftp = round(max(0.95 * (by.get(1200, {}).get("d90") or 0), by.get(3600, {}).get("d90") or 0))
    return {"points": out, "ftp_est": ftp}


# ---------------------------------------------------------------- tu mejor versión

def _is_ramp(a):
    n = (a.get("activityName") or "").lower()
    return "rampa" in n or "ramp" in n


def ftp_estimates(acts):
    """FTP que sale de cada salida en bici con potencia, de la más antigua a la más reciente.
    Prueba de rampa (el nombre de la actividad lleva «rampa»): 75 % de la mejor potencia de 1 min.
    Resto: el mayor de 95 % de la mejor de 20 min y la mejor de 60 min.
    También el FTP que tenía Garmin configurado ese día (potencia normalizada / factor de intensidad)."""
    out = []
    for a in sorted(acts, key=lambda a: a.get("startTimeLocal") or ""):
        if forma.sport_group(_type(a)) != "Ciclismo":
            continue
        p1, p20, p60 = a.get("maxAvgPower_60"), a.get("maxAvgPower_1200"), a.get("maxAvgPower_3600")
        est, src = None, None
        if _is_ramp(a) and p1:
            est, src = round(0.75 * p1), "rampa"
        elif p20 or p60:
            est, src = round(max(0.95 * (p20 or 0), p60 or 0)), "20 min" if 0.95 * (p20 or 0) >= (p60 or 0) else "60 min"
        npw, ifa = a.get("normPower"), a.get("intensityFactor")
        garmin = round(npw / ifa) if npw and ifa else None
        if est or garmin:
            out.append({"day": _day(a), "est": est, "src": src, "garmin": garmin})
    return out


def _ftp_item(acts, today):
    """FTP ahora frente al mejor de tu histórico. Ahora: la última prueba de rampa de los últimos
    90 días; si no hay, el mayor estimado de los últimos 90 días. Mejor: el mayor estimado de siempre."""
    rows = ftp_estimates(acts)
    est = [r for r in rows if r["est"]]
    if not est:
        return None
    d90 = (today - timedelta(days=90)).isoformat()
    recent = [r for r in est if r["day"] >= d90]
    ramps = [r for r in recent if r["src"] == "rampa"]
    now = ramps[-1] if ramps else (max(recent, key=lambda r: r["est"]) if recent else None)
    if not now:
        return None
    best = max(est, key=lambda r: (r["est"], r["day"]))
    d = date.fromisoformat(now["day"])
    when = f"{d.day} de {forma.MESES[d.month - 1]}"
    if now["src"] == "rampa":
        how = f"Ahora sale de tu prueba de rampa del {when} (75 % de tu mejor minuto)."
    else:
        how = (f"Ahora sale de tus mejores {now['src']} de los últimos 90 días ({when}): si no has apretado "
               f"{now['src']} seguidos, se queda corto. La prueba de rampa lo afina.")
    g = [r for r in rows if r["garmin"]]
    if g:
        gb = max(g, key=lambda r: r["garmin"])
        how += (f" En Garmin tienes {g[-1]['garmin']} W; el más alto que llegó a tener fue "
                f"{gb['garmin']} W en {_month_es(date.fromisoformat(gb['day']))}.")
    return {"key": "ftp", "label": "FTP", "unit": "W", "dec": 0, "now": now["est"], "best": best["est"],
            "best_day": best["day"], "pct": round(now["est"] / best["est"] * 100), "note": how}


def best_version(evo_rows, fit_rows, ref_watts, acts=None, today=None):
    """Ahora frente a tu mejor marca histórica en eficiencia de zona 2 (mediana de 6 semanas, la
    más alta), pulso a la potencia de referencia (el más bajo) y VO2máx de bici de Garmin (el más
    alto), y FTP (el estimado de tus salidas o de la prueba de rampa, el más alto).
    % de cada una: ahora / mejor (pulso: mejor / ahora); la global es la media."""
    def last_of(rows, k, max_age=60):
        if not rows:
            return None
        lim = (date.fromisoformat(rows[-1]["day"]) - timedelta(days=max_age)).isoformat()
        return next((r for r in reversed(rows) if r.get(k) is not None and r["day"] >= lim), None)

    items = []
    ef_now = last_of(evo_rows, "ef_avg")
    ef_vals = [r for r in evo_rows if r.get("ef_avg") is not None]
    if ef_now and ef_vals:
        b = max(ef_vals, key=lambda r: r["ef_avg"])
        items.append({"key": "ef", "label": "Eficiencia en zona 2", "unit": "W/latido", "dec": 2,
                      "now": ef_now["ef_avg"], "best": b["ef_avg"], "best_day": b["day"],
                      "pct": round(ef_now["ef_avg"] / b["ef_avg"] * 100)})
    hr_now = last_of(evo_rows, "hr_ref")
    hr_vals = [r for r in evo_rows if r.get("hr_ref") is not None]
    if hr_now and hr_vals:
        b = min(hr_vals, key=lambda r: r["hr_ref"])
        items.append({"key": "hr", "label": f"Pulso a {ref_watts} W", "unit": "ppm", "dec": 0,
                      "now": hr_now["hr_ref"], "best": b["hr_ref"], "best_day": b["day"],
                      "pct": round(b["hr_ref"] / hr_now["hr_ref"] * 100), "lower": True})
    vo_now = last_of(fit_rows, "vo2_bike", 90)
    vo_vals = [r for r in fit_rows if r.get("vo2_bike")]
    if vo_now and vo_vals:
        b = max(vo_vals, key=lambda r: r["vo2_bike"])
        items.append({"key": "vo2", "label": "VO2máx bici (Garmin)", "unit": "ml/kg/min", "dec": 0,
                      "now": vo_now["vo2_bike"], "best": b["vo2_bike"], "best_day": b["day"],
                      "pct": round(vo_now["vo2_bike"] / b["vo2_bike"] * 100)})
    if acts:
        f = _ftp_item(acts, today or date.today())
        if f:
            items.append(f)
    if not items:
        return None
    pct = round(sum(i["pct"] for i in items) / len(items))
    for i in items:
        i["best_when"] = _month_es(date.fromisoformat(i["best_day"]))
    return {"pct": pct, "items": items}


# ---------------------------------------------------------------- prueba de referencia

def tests(acts, streams, watts):
    """Todas las pruebas de referencia (las que propone la app y cualquier rodillo con 30 min seguidos
    a esa potencia), de la más antigua a la más reciente, con el cambio frente a la anterior."""
    out = []
    for a in sorted(acts, key=lambda a: a.get("startTimeLocal") or ""):
        if forma.sport_group(_type(a)) != "Ciclismo":
            continue
        r = sesion.find_test(streams.get(a.get("activityId")), watts)
        if r:
            r.update(day=_day(a), id=a.get("activityId"))
            if out:
                r["hr_change"] = r["hr"] - out[-1]["hr"]
            out.append(r)
    return out


# ---------------------------------------------------------------- año contra año

def year_compare(acts, fit_rows, today):
    """Acumulado desde el 1 de enero de horas, km y carga, año a año, sobre el calendario del año en
    curso (el 29 de febrero se suma al 28). Horas y km: todas las actividades menos caminar.
    Forma física (CTL): no se acumula, es la de ese mismo día de cada año."""
    per = {}   # (año, "MM-DD") -> [horas, km, carga]
    ctl = {}   # (año, "MM-DD") -> forma física de ese día
    for a in acts:
        d = _day(a)
        if not d or _type(a) in WALK:
            continue
        md = d[5:] if d[5:] != "02-29" else "02-28"
        v = per.setdefault((int(d[:4]), md), [0.0, 0.0, 0.0])
        v[0] += (a.get("duration") or 0) / 3600
        v[1] += (a.get("distance") or 0) / 1000
    for r in fit_rows:
        d = r["day"]
        md = d[5:] if d[5:] != "02-29" else "02-28"
        if r.get("load"):
            per.setdefault((int(d[:4]), md), [0.0, 0.0, 0.0])[2] += r["load"]
        if r.get("ctl") is not None:
            ctl[(int(d[:4]), md)] = r["ctl"]
    years = sorted({y for y, _ in per})
    cal, d = [], date(today.year, 1, 1)
    while d.year == today.year:
        cal.append(d)
        d += timedelta(days=1)
    rows = []
    acc = {y: [0.0, 0.0, 0.0] for y in years}
    for d in cal:
        md = d.isoformat()[5:]
        row = {"day": d.isoformat()}
        for y in years:
            v = per.get((y, md))
            if v:
                acc[y] = [acc[y][i] + v[i] for i in range(3)]
            if y == today.year and d > today:
                continue
            row[f"h{y}"] = round(acc[y][0], 1)
            row[f"km{y}"] = round(acc[y][1])
            row[f"c{y}"] = round(acc[y][2])
            if (y, md) in ctl:
                row[f"f{y}"] = round(ctl[(y, md)], 1)
        rows.append(row)
    now = next((r for r in rows if r["day"] == today.isoformat()), rows[-1] if rows else {})
    return {"years": years, "rows": rows, "now": now}


# ---------------------------------------------------------------- récords personales

def records(acts, fit_rows, curve, today):
    """Récords personales de todo el histórico, con su día. «Nuevo» si es de los últimos 30 días."""
    out = []
    recent = (today - timedelta(days=30)).isoformat()

    def add(cat, name, value, day, text):
        if value:
            out.append({"cat": cat, "name": name, "value": value, "day": day, "text": text, "new": day >= recent})

    for x in curve["points"]:
        if x["secs"] in (5, 60, 300, 1200, 3600):
            add("Potencia", f"Mejor {x['label']}", x["all"], x["all_day"], f"{x['all']} W")
    bikes = [a for a in acts if forma.sport_group(_type(a)) == "Ciclismo"]
    runs = [a for a in acts if forma.sport_group(_type(a)) == "Carrera"]
    swims = [a for a in acts if _type(a) in ("lap_swimming", "open_water_swimming")]
    if bikes:
        b = max(bikes, key=lambda a: a.get("duration") or 0)
        add("Bici", "Sesión más larga", b.get("duration"), _day(b), f"{(b['duration'] or 0) / 3600:.1f} h".replace(".", ","))
        b = max(bikes, key=lambda a: a.get("distance") or 0)
        if b.get("distance"):
            add("Bici", "Más kilómetros en una salida", b["distance"], _day(b), f"{b['distance'] / 1000:.1f} km".replace(".", ","))
    if runs:
        b = max(runs, key=lambda a: a.get("distance") or 0)
        if b.get("distance"):
            add("Carrera", "Carrera más larga", b["distance"], _day(b), f"{b['distance'] / 1000:.1f} km".replace(".", ","))
    if swims:
        b = max(swims, key=lambda a: a.get("distance") or 0)
        if b.get("distance"):
            add("Natación", "Más metros en una sesión", b["distance"], _day(b), f"{round(b['distance'])} m")
    # semanas y meses
    week_h, week_c, month_h = {}, {}, {}
    for a in acts:
        d = _day(a)
        if not d or _type(a) in WALK:
            continue
        dd = date.fromisoformat(d)
        wk = (dd - timedelta(days=dd.weekday())).isoformat()
        week_h[wk] = week_h.get(wk, 0) + (a.get("duration") or 0) / 3600
        month_h[d[:7]] = month_h.get(d[:7], 0) + (a.get("duration") or 0) / 3600
    for r in fit_rows:
        dd = date.fromisoformat(r["day"])
        wk = (dd - timedelta(days=dd.weekday())).isoformat()
        week_c[wk] = week_c.get(wk, 0) + (r.get("load") or 0)
    if week_h:
        wk = max(week_h, key=week_h.get)
        add("Volumen", "Semana con más horas", week_h[wk], wk, f"{week_h[wk]:.1f} h".replace(".", ","))
    if week_c:
        wk = max(week_c, key=week_c.get)
        add("Volumen", "Semana con más carga", week_c[wk], wk, f"{round(week_c[wk])} de carga")
    if month_h:
        m = max(month_h, key=month_h.get)
        add("Volumen", "Mes con más horas", month_h[m], m + "-01", f"{month_h[m]:.1f} h".replace(".", ","))
    # racha más larga de días seguidos entrenando
    days = sorted({_day(a) for a in acts if _day(a) and _type(a) not in WALK})
    best, cur, start, best_start = 0, 0, None, None
    prev = None
    for d in days:
        dd = date.fromisoformat(d)
        if prev and (dd - prev).days == 1:
            cur += 1
        else:
            cur, start = 1, d
        if cur > best:
            best, best_start = cur, start
        prev = dd
    if best:
        add("Constancia", "Más días seguidos entrenando", best, best_start, f"{best} días")
    for key, name in (("vo2_bike", "VO2máx bici"), ("vo2_run", "VO2máx carrera")):
        vals = [r for r in fit_rows if r.get(key)]
        if vals:
            b = max(vals, key=lambda r: r[key])
            add("VO2máx", name, b[key], b["day"], f"{round(b[key])} ml/kg/min")
    return out


def prior_bests(acts):
    """Para cada actividad de bici, la mejor potencia de cada duración ANTES de ese día, para avisar
    de un récord personal en el análisis de la sesión. {id: {segundos: (vatios, día)}}."""
    best, out = {}, {}
    by_day = {}
    for a in acts:
        if forma.sport_group(_type(a)) == "Ciclismo":
            by_day.setdefault(_day(a), []).append(a)
    for d in sorted(by_day):
        for a in by_day[d]:
            out[a.get("activityId")] = dict(best)
        for a in by_day[d]:
            for secs, _ in CURVE:
                v = a.get(f"maxAvgPower_{secs}")
                if v and (secs not in best or v > best[secs][0]):
                    best[secs] = (v, d)
    return out


# ---------------------------------------------------------------- vatios por kilo

def peso_en(weights, day, hueco=120):
    """Peso de un día, interpolado entre los pesajes de antes y después si están a menos de `hueco` días."""
    d = date.fromisoformat(day)
    a = next(((x, k) for x, k in reversed(weights) if x <= day), None)
    b = next(((x, k) for x, k in weights if x >= day), None)
    da = (d - date.fromisoformat(a[0])).days if a else None
    db = (date.fromisoformat(b[0]) - d).days if b else None
    if a and b and da + db <= hueco * 2 and max(da, db) <= hueco:
        return a[1] if da + db == 0 else a[1] + (b[1] - a[1]) * da / (da + db)
    if a and da <= 30:
        return a[1]
    return b[1] if b and db <= 30 else None


def vatios_kilo(acts, weights, ftp, kg, meta):
    """W/kg ahora (el FTP que usa la app y tu peso de tendencia), en la meta con esos mismos vatios y
    el mejor de tu histórico: FTP estimado de cada salida entre el peso de ese día. weights: [(día, kg)]."""
    if not ftp or not kg:
        return None
    ws = sorted(weights)
    best = None
    for r in ftp_estimates(acts):
        k = peso_en(ws, r["day"]) if r["est"] else None
        if k and (best is None or r["est"] / k > best["wkg"]):
            best = {"wkg": r["est"] / k, "ftp": r["est"], "kg": round(k, 1), "day": r["day"], "when": _month_es(date.fromisoformat(r["day"]))}
    out = {"ftp": round(ftp), "kg": round(kg, 1), "wkg": round(ftp / kg, 2), "best": None, "meta": None}
    if meta and meta < kg - 0.2:
        # perder peso con los mismos vatios equivale, subiendo, a tener este FTP con el peso de hoy
        out["meta"] = {"kg": meta, "wkg": round(ftp / meta, 2), "equiv": round(ftp / meta * kg)}
    if best:
        k2 = meta if out["meta"] else kg
        best["wkg"] = round(best["wkg"], 2)
        best["faltan"] = max(0, round(best["wkg"] * k2 - ftp))
        out["best"] = best
    return out
