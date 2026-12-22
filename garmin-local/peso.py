"""Control del peso: cuánto puedes comer para bajar al ritmo elegido.

De lunes a jueves hay un tope para cada día. Viernes, sábado y domingo comparten una bolsa,
porque es cuando hay más caprichos. Todo sale de lo que gastas de verdad (calorías diarias de
Garmin) menos el recorte que hace falta. Son estimaciones, no un plan médico.
"""
from datetime import date, timedelta

KCAL_KG = 7700          # calorías de un kilo de peso perdido (aproximación clásica)
SEMANAS_GASTO = 8       # el gasto normal de cada día de la semana: media de las últimas 8 semanas
AHORRO_MAX = 150        # lo que comas de menos un día solo suma esto al finde: pasar hambre no «paga»
AJUSTE_MAX = 700        # tope del ajuste por entrenar más o menos de lo normal
MARGEN_JUSTO = 0.25     # recorte de lunes a jueves a partir del cual avisa de que vas demasiado justo
DEFECTO = {"meta": 74.0, "ritmo": 0.4, "inicio": "2027-01-07", "reparto": 85}
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def _d(s):
    return date.fromisoformat(s)


def _mil(n):
    return f"{round(n):,}".replace(",", ".")


def _es(x, dec=1):
    return f"{x:.{dec}f}".replace(".", ",")


def gasto_normal(spend, monday):
    """Gasto medio de cada día de la semana. spend: {día: (reposo, actividad)}. Sin contar días
    a medias (el reloj se quitó o no sincronizó), que se notan porque el reposo sale bajo."""
    ini = (monday - timedelta(days=7 * SEMANAS_GASTO)).isoformat()
    v = {d: s for d, s in spend.items() if ini <= d < monday.isoformat() and s[0]}
    if len(v) < 7:
        return None
    med = sorted(s[0] for s in v.values())[len(v) // 2]
    v = {d: s for d, s in v.items() if s[0] >= 0.93 * med}
    if len(v) < 7:
        return None
    by = [[s for d, s in v.items() if _d(d).weekday() == k] for k in range(7)]
    todos = list(v.values())
    out = []
    for g in by:
        g = g if len(g) >= 3 else todos
        out.append({"total": sum(a + b for a, b in g) / len(g), "act": sum(b for a, b in g) / len(g)})
    return {"dias": out, "reposo": med, "n": len(v), "media": sum(a + b for a, b in todos) / len(todos) if todos else 0}


def recta(pts):
    """Recta de mínimos cuadrados. pts: [(x, y)]. Devuelve (pendiente, valor en x=0)."""
    n = len(pts)
    mx, my = sum(x for x, _ in pts) / n, sum(y for _, y in pts) / n
    sxx = sum((x - mx) ** 2 for x, _ in pts)
    b = sum((x - mx) * (y - my) for x, y in pts) / sxx if sxx else 0.0
    return b, my - b * mx


def tendencia(weights, today, desde=None):
    """Peso «de verdad» hoy, sin los sube y baja del agua: recta de las últimas 3 semanas.
    Con menos de 3 pesajes, el último. kg_sem (4 semanas) solo con 4 pesajes en 14 días o más."""
    if not weights:
        return None
    t = _d(today)
    # un pesaje en el futuro no cuenta; el día 0 es hoy
    w = [((_d(d) - t).days, kg, d) for d, kg in weights if d <= today]
    if not w:
        return None
    rec = [(x, kg) for x, kg, d in w if x >= -21 and (not desde or d >= desde)]
    out = {"kg": w[-1][1], "last": w[-1][2], "last_kg": w[-1][1], "n": len(rec), "kg_sem": None}
    if len(rec) >= 3 and rec[-1][0] - rec[0][0] >= 5:
        b, a = recta(rec)
        lo, hi = min(k for _, k in rec), max(k for _, k in rec)
        out["kg"] = min(max(a, lo), hi)
    mes = [(x, kg) for x, kg, d in w if x >= -28 and (not desde or d >= desde)]
    if len(mes) >= 4 and mes[-1][0] - mes[0][0] >= 14:
        out["kg_sem"], out["dias"] = recta(mes)[0] * 7, mes[-1][0] - mes[0][0]
    return out


def calibracion(spend, meals, weights, inicio, today):
    """Corrige el gasto con tus resultados: si comes X y el peso se mueve Y, el gasto real es
    X - Y×7.700. Absorbe a la vez lo que falla el reloj y lo que se te olvida apuntar.
    Usa 4 semanas, sin la primera de dieta (se pierde sobre todo agua), y solo aplica la mitad."""
    ini = max(_d(inicio) + timedelta(days=7), _d(today) - timedelta(days=28))
    fin = _d(today) - timedelta(days=1)
    dias = (fin - ini).days + 1
    base = {"f": 1.0, "ok": False, "faltan": max(0, 21 - max(dias, 0))}
    if dias < 21:
        return base
    r = [(ini + timedelta(days=i)).isoformat() for i in range(dias)]
    com = [d for d in r if d in meals and d in spend and spend[d][0] and meals[d]["kcal"] >= 0.5 * sum(spend[d])]
    w = [((_d(d) - ini).days, kg) for d, kg in weights if ini.isoformat() <= d <= today]
    if len(com) < 0.75 * dias or len(w) < 5 or w[-1][0] - w[0][0] < 18:
        return {**base, "faltan": 0, "dias": len(com), "de": dias, "pesajes": len(w)}
    comido = sum(meals[d]["kcal"] for d in com) / len(com)
    garmin = sum(sum(spend[d]) for d in com) / len(com)
    real = comido - recta(w)[0] * KCAL_KG
    f = min(max(1 + 0.5 * (real / garmin - 1), 0.85), 1.12)
    return {"f": round(f, 3), "ok": True, "faltan": 0, "comido": round(comido), "garmin": round(garmin), "real": round(real)}


def plan(today, spend, meals, weights, cfg=None, cuerpo=None):
    """Todo lo que enseña la pestaña Peso.

    spend: {día: (reposo, actividad)} de Garmin. meals: {día: {kcal, prot}}. weights: [(día, kg)].
    cuerpo: tipo de entreno recomendado hoy, si descansa porque el cuerpo lo pide.
    """
    c = {**DEFECTO, **{k: v for k, v in (cfg or {}).items() if v is not None}}
    t = _d(today)
    monday = t - timedelta(days=t.weekday())
    week = [(monday + timedelta(days=i)).isoformat() for i in range(7)]
    empezado = today >= c["inicio"]
    tend = tendencia(weights, today, c["inicio"] if empezado else None)
    out = {"today": today, "cfg": c, "empezado": empezado, "tend": tend, "avisos": [], "week": None}
    g = gasto_normal(spend, monday)
    if not g:
        out["falta"] = "Faltan días de Garmin para saber cuánto gastas: descarga al menos las dos últimas semanas."
        return out
    cal = calibracion(spend, meals, weights, c["inicio"], today)
    f = cal["f"]
    exp = [x["total"] * f for x in g["dias"]]
    kg = tend["kg"] if tend else None
    mantener = kg is not None and kg <= c["meta"] + 0.2
    # en los últimos 600 g el recorte se suaviza, para no pasar de golpe de recortar a mantener
    cerca = min(1, max(0.5, (kg - c["meta"]) / 0.6)) if kg is not None else 1
    recorte = 0 if mantener else c["ritmo"] * KCAL_KG * cerca
    share = c["reparto"] / 100
    lj, vd = sum(exp[:4]), sum(exp[4:])
    minimo = 0.8 * g["reposo"] * f             # nunca propone comer menos de esto en un día
    base_lj = max((lj - share * recorte) / 4, g["reposo"] * f)
    base_vd = vd - (1 - share) * recorte
    out.update(mantener=mantener, calibracion=cal, gasto={"semana": round(sum(exp)), "media": round(sum(exp) / 7), "reposo": round(g["reposo"] * f)},
               base={"lj": round(base_lj), "finde": round(base_vd), "finde_dia": round(base_vd / 3), "recorte": round(recorte),
                     "gasto_lj": round(lj / 4), "gasto_vd": round(vd / 3), "corte_pct": round(100 * (1 - base_lj / (lj / 4)))})

    def ajuste(i):
        """Entrenar bastante más (o menos) de lo normal ese día cambia lo que puedes comer ese día."""
        s = spend.get(week[i])
        if not s or not s[0]:
            return 0
        if week[i] == today:            # el día va a medias: solo cuenta lo que ya pasa de lo normal
            x = (s[1] - g["dias"][i]["act"]) * f
            x = max(x, 0)
        else:
            if s[0] < 0.93 * g["reposo"]:
                return 0
            x = (s[0] + s[1]) * f - exp[i]
        return 0 if abs(x) < 100 else max(-AJUSTE_MAX, min(AJUSTE_MAX, x))

    dias, bolsa, comido_finde = [], base_vd, 0
    for i, d in enumerate(week):
        m = meals.get(d) or {"kcal": 0, "prot": 0}
        cuenta = d >= c["inicio"] or not empezado     # la semana en que empiezas, solo desde ese día
        aj = ajuste(i) if d <= today else 0
        x = {"day": d, "dow": i, "kcal": round(m["kcal"]), "prot": round(m["prot"]), "ajuste": round(aj), "cuenta": cuenta,
             "gasto": round(sum(spend[d]) * f) if d < today and spend.get(d) and spend[d][0] else None, "gasto_normal": round(exp[i])}
        if i < 4:
            x["tope"] = round(base_lj + aj)
            dif = x["tope"] - m["kcal"]
            if d > today:
                x["estado"] = "futuro"
            elif d == today:
                x["estado"] = "hoy"
                if cuenta and dif < 0:
                    bolsa += dif
            elif m["kcal"] < 0.5 * x["tope"]:
                x["estado"] = "sin"      # sin apuntar o a medias: se cuenta como cumplido
            else:
                x["estado"] = "pasado" if dif < -50 else "bien"
                if cuenta:
                    bolsa += min(dif, AHORRO_MAX)
        else:
            x["tope"] = None
            bolsa += aj if cuenta else 0
            comido_finde += m["kcal"] if d <= today else 0
            x["estado"] = "futuro" if d > today else "hoy" if d == today else "sin" if m["kcal"] < 0.4 * base_vd / 3 else "bien"
            if x["estado"] == "sin" and cuenta:   # un día del finde sin apuntar se cuenta como un día normal
                comido_finde += base_vd / 3 - m["kcal"]
        dias.append(x)
    suelo = 3 * 0.95 * g["reposo"] * f         # el finde no baja de aquí por mucho que te pases: nada de compensar ayunando
    al_suelo = bolsa < suelo
    bolsa = max(bolsa, suelo)
    out["week"] = dias
    wd = t.weekday()
    h = dias[wd]
    out["bolsa"] = {"total": round(bolsa), "comido": round(comido_finde), "queda": round(bolsa - comido_finde),
                    "dif": round(bolsa - base_vd), "suelo": al_suelo, "dias": 7 - max(wd, 4), "por_dia": None}
    av = lambda nivel, texto: out["avisos"].append({"level": nivel, "text": texto})
    if wd < 4:
        out["bolsa"]["por_dia"] = round(bolsa / 3)
        queda = h["tope"] - h["kcal"]
        out["hoy"] = {"modo": "dia", "tope": h["tope"], "comido": h["kcal"], "queda": queda, "prot": h["prot"], "ajuste": h["ajuste"],
                      "nivel": "bad" if queda < -50 else "warn" if queda < 0.15 * h["tope"] and h["kcal"] else "ok"}
        if queda < -50:
            av("bad", f"Hoy te has pasado en {_mil(-queda)} kcal: salen de tu bolsa del finde, que queda en {_mil(bolsa)}.")
        elif out["hoy"]["nivel"] == "warn":
            av("warn", f"Vas cerca del tope de hoy: te quedan {_mil(max(queda, 0))} kcal.")
    else:
        queda = bolsa - comido_finde
        rest = 7 - wd
        # lo que ya se ha comido hoy cuenta: el reparto es para lo que falta de finde
        ref = base_vd / 3
        antes = comido_finde - (h["kcal"] if h["estado"] != "sin" else 0)
        hoy_ref = (bolsa - antes) / rest
        nivel = "bad" if queda < -50 else "warn" if queda < (rest - 1) * 0.8 * ref else "ok"
        out["bolsa"]["por_dia"] = round(max(queda, 0) / rest)
        out["hoy"] = {"modo": "finde", "tope": round(hoy_ref), "comido": h["kcal"], "queda": round(queda), "prot": h["prot"],
                      "ajuste": h["ajuste"], "nivel": nivel}
        if nivel == "bad":
            av("bad", f"Has gastado la bolsa del finde y {_mil(-queda)} kcal más. No lo compenses ayunando: el lunes sigues con tu plan normal.")
        elif hoy_ref < minimo:
            out["hoy"]["nivel"] = "warn"
            out["hoy"]["tope"] = round(minimo)
            av("warn", f"Con {_mil(queda)} kcal tocaría comer muy poco. No bajes de unas {_mil(round(minimo, -1))} al día aunque te pases de la bolsa: se recupera en las próximas semanas.")
        elif nivel == "warn":
            av("warn", f"Has gastado buena parte de la bolsa: quedan {_mil(queda)} kcal y {'aún falta el domingo' if rest == 2 else 'aún faltan el sábado y el domingo'}.")
    if al_suelo:
        av("warn", "Esta semana te has pasado bastante, pero la bolsa del finde no baja más: recortar de golpe suele acabar mal. Se recupera poco a poco.")
    if h["ajuste"] > 0:
        av("ok", f"Hoy has gastado más de lo normal: puedes comer {_mil(h['ajuste'])} kcal más.")

    # --- protección: también avisa si comes de menos o bajas demasiado rápido
    if not mantener and out["base"]["corte_pct"] > 100 * MARGEN_JUSTO:
        av("warn", f"De lunes a jueves comerías un {out['base']['corte_pct']} % menos de lo que gastas: es mucho entrenando tanto. "
                   "Baja el ritmo o deja menos para el finde.")
    ks = tend and tend["kg_sem"]
    if empezado and ks is not None and (t - _d(c["inicio"])).days >= 14:
        if ks < -0.01 * kg:
            av("bad", f"Estás bajando {_es(-ks)} kg por semana, demasiado rápido: perderías músculo y forma. Come unas 300 kcal más al día.")
        elif not mantener and ks > -0.3 * c["ritmo"] and (t - _d(c["inicio"])).days >= 28:
            av("warn", "El peso casi no baja desde hace un mes. Lo normal es que falte algo por apuntar (aceite, salsas, picoteo o bebidas).")
    if empezado:
        pocos = [x for x in dias if x["dow"] < 4 and x["day"] < today and x["estado"] == "bien" and x["kcal"] < 0.75 * x["tope"]]
        if len(pocos) >= 2:
            av("warn", f"{len(pocos)} días de esta semana has comido bastante menos del tope. Si está todo apuntado, come más: te hace falta para entrenar.")
    if cuerpo and not mantener:
        av("warn", "Tu recuperación (VFC, pulso en reposo o sueño) sale floja: hoy no es día de recortar. Puedes comer unas 300 kcal más.")

    # --- proteína y previsión
    if kg:
        out["prot"] = {"min": round(1.6 * kg / 5) * 5, "max": round(2.4 * kg / 5) * 5}
        if not mantener:
            sem = (kg - c["meta"]) / c["ritmo"]
            desde = max(t, _d(c["inicio"]))
            out["prevision"] = {"plan": (desde + timedelta(days=round(7 * sem))).isoformat(), "real": None}
            if empezado and ks is not None and ks < -0.1 and tend["dias"] >= 21:
                out["prevision"]["real"] = (t + timedelta(days=round(7 * (kg - c["meta"]) / -ks))).isoformat()
    return out
