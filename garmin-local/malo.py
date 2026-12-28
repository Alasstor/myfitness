"""«Estoy malo»: descanso mientras dure, vuelta gradual y alarmas que no se olvidan a la mañana siguiente.

- Lo que marcas tú manda. Mientras estás malo no se propone entreno, aunque la VFC y el pulso de la
  noche salgan normales (pasó en la gripe de Navidad de 2026: dos noches normales con síntomas).
- Al decir «Ya estoy bien» se vuelve en tres escalones. Se sube con sesiones hechas que sentaron
  bien, no con días. Cuantos más días malo, más sesiones en cada escalón.
- Una noche muy alterada (VFC muy baja y FC en reposo muy alta a la vez) sigue contando dos días más,
  y la app pregunta. No distingue un virus de una cena, alcohol o dormir poco: por eso pregunta.

Los escalones son una regla prudente de vuelta progresiva, no un tratamiento ni un diagnóstico.
"""
import re
from datetime import date, timedelta

ALARMA_VFC = 0.85      # VFC de la noche: 15 % o más por debajo de tu media de 7 días
ALARMA_FC = 2.0        # y FC en reposo a 2 desviaciones o más de tu normal (unas 5 noches al año)
ALARMA_DIAS = 2        # días que sigue contando después de esa noche
VUELTA_MAX = 14        # días tras los que la vuelta gradual termina sola
FIN_DIAS = 3           # acabada la vuelta, días sin salidas largas ni intensidad
RPE_MALO = 7           # esfuerzo a partir del cual la sesión de vuelta no sentó bien
PULSO_MALO = 10        # ppm de más para esa potencia: tampoco
ESCALONES = [          # (tipo de sesión, minutos, nombre)
    ("recuperacion", [20, 30], "20–30 min muy suaves"),
    ("suave", [40, 45], "40–45 min suaves"),
    ("aerobico", [50, 60], "50–60 min en zona 2, sin intensidad"),
]
ORDEN = ["descanso", "recuperacion", "suave", "aerobico", "larga", "umbral", "vo2"]
# En la nota de una sesión: palabras de estar enfermo, sin «ya no» ni «sin» justo delante
_NOTA = re.compile(r"(?<!\w)(ya no|sin|pasad[oa]|tras|después de)?\s*(?:la |el |tengo |de |una |un )*"
                   r"(grip[ea]|fiebre|catarr|resfria|constipa|enferm|virus|v[ií]ric|covid|trancaz|estoy mal[oa]\b)", re.I)


def _d(s):
    return date.fromisoformat(s)


def nota_enfermo(txt):
    return any(not m.group(1) for m in _NOTA.finditer(txt or ""))


def noche_alarma(r):
    """¿Fue una noche muy alterada? r: fila de forma.compute."""
    v = [r.get(k) for k in ("hrv", "hrv7", "rhr", "rhr_base", "rhr_sd")]
    if any(x is None for x in v):
        return False
    hrv, hrv7, rhr, base, sd = v
    return hrv <= hrv7 * ALARMA_VFC and rhr >= base + ALARMA_FC * sd


def en_malo(episodios, day):
    """¿Estabas malo ese día? episodios: [{start, end, skip}], end = último día malo o None."""
    return any(e["start"] <= day and (e["end"] is None or day <= e["end"]) for e in episodios or [])


def estado(episodios, rows, target, dias_act, feelings=(), bike_check=(), silencio=None):
    """Situación para el día `target` (date): {"fase": "malo" | "vuelta" | "fin" | "aviso", ...} o None.

    dias_act: días con sesión (paseos aparte). feelings: [{day, rpe, pain, note}].
    silencio: última alarma que dijiste que no era nada.
    """
    t = target.isoformat()
    eps = sorted((e for e in episodios or [] if e["start"] <= t), key=lambda e: e["start"])
    ep = eps[-1] if eps else None
    if ep and ep["end"] is None:
        return {"fase": "malo", "desde": ep["start"], "dias": (target - _d(ep["start"])).days + 1}
    if ep and not ep.get("skip") and (target - _d(ep["end"])).days <= VUELTA_MAX:
        dias = (_d(ep["end"]) - _d(ep["start"])).days + 1
        cada = 1 if dias <= 4 else 2 if dias <= 10 else 3
        mal = {f["day"] for f in feelings if (f.get("rpe") or 0) >= RPE_MALO or f.get("pain") or nota_enfermo(f.get("note"))}
        mal |= {c["day"] for c in bike_check or [] if c["diff"] >= PULSO_MALO and not c.get("after")}
        hechas = sorted(d for d in set(dias_act) if ep["end"] < d < t)
        bien = [d for d in hechas if d not in mal]
        if len(bien) < cada * len(ESCALONES):
            i = len(bien) // cada
            return {"fase": "vuelta", "desde": ep["start"], "hasta": ep["end"], "dias": dias, "paso": i + 1, "pasos": len(ESCALONES),
                    "cada": cada, "bien": len(bien), "total": cada * len(ESCALONES), "kind": ESCALONES[i][0],
                    "minutos": ESCALONES[i][1], "texto": ESCALONES[i][2],
                    "repite": bool(hechas) and hechas[-1] in mal}
        if (target - _d(bien[cada * len(ESCALONES) - 1])).days <= FIN_DIAS:
            return {"fase": "fin", "desde": ep["start"], "hasta": ep["end"], "kind": "aerobico"}
    # Sin nada marcado: ¿hay una alarma reciente por la que preguntar?
    libre = lambda d: not (silencio and d <= silencio) and not any(e["start"] <= d and d <= (e["end"] or t) for e in eps) \
        and not (ep and d <= ep["end"])
    ini = lambda n: (target - timedelta(days=n)).isoformat()
    noches = [r for r in rows if ini(4) <= r["day"] <= t and noche_alarma(r) and libre(r["day"])]
    notas = [f for f in feelings if ini(ALARMA_DIAS) <= f["day"] <= t and nota_enfermo(f.get("note")) and libre(f["day"])]
    viva = [r for r in noches if r["day"] >= ini(ALARMA_DIAS)]
    if not viva and not notas:
        return None
    ult = max([r["day"] for r in viva] + [f["day"] for f in notas])
    out = {"fase": "aviso", "ultima": ult, "hace": (target - _d(ult)).days,
           "desde": min([r["day"] for r in noches] + [f["day"] for f in notas])}
    if noches:
        r = noches[-1]
        out["noche"] = {"day": r["day"], "hrv": round(r["hrv"]), "hrv_n": round(r["hrv7"]), "rhr": round(r["rhr"]), "rhr_n": round(r["rhr_base"])}
    if notas:
        out["nota"] = {"day": notas[-1]["day"], "txt": notas[-1]["note"]}
    if notas:
        out["kind"] = "recuperacion" if (target - _d(notas[-1]["day"])).days <= 1 else "suave"
    else:
        out["kind"] = "suave" if out["hace"] <= 1 else "aerobico"
    return out


def limita(kind, tope):
    """El más suave de los dos."""
    return min(kind, tope, key=ORDEN.index)


def recorta(sports, st):
    """Duración y pasos de la sesión de vuelta en cada deporte."""
    lo, hi = st["minutos"]
    for v in sports:
        if not v.get("ok", True) or not v.get("minutes"):
            continue
        if v["sport"] == "Natación" and st["paso"] < 3:
            v.update(ok=False, minutes=None, minutes_range=None, pace=None, hr=None, steps=[],
                     note="Todavía no: vuelve al agua en el último escalón, cuando lo demás te siente bien.")
            continue
        v["minutes"], v["minutes_range"] = [lo, hi], None
        if v["sport"] == "Natación":
            v["steps"] = ["Piscina, 25 min:", "Nado continuo y relajado, sin series.",
                          "Después, 25–35 min en elíptica o cinta, o repartidos entre las dos:", "Zona 2 fácil, sin apretar."]
        else:
            v["steps"] = ["5 min muy suaves para empezar.",
                          "El resto, constante y fácil: debes poder hablar todo el rato."] + \
                         (["En la cinta, caminando."] if v["sport"] == "Cinta" and st["paso"] < 3 else []) + ["5 min soltando."]
        v["steps"].append("Para si el pulso va unas 10 ppm por encima de lo normal, o si te notas peor que al empezar.")


def descanso_malo(st):
    return dict(title="Descanso: estás malo", minutes=None, power=None, hr=None,
                summary="Hoy no hay entreno. Descansa, bebe y come normal.",
                steps=["Nada de entrenar con fiebre, dolor muscular, tos de pecho o mucho cansancio.",
                       "Si no tienes fiebre y te apetece, un paseo corto.",
                       "Cuando lleves al menos 24 h sin fiebre (sin tomar nada para bajarla) y te notes bien, pulsa «Ya estoy bien».",
                       "Con dolor en el pecho, palpitaciones, mareo o ahogo, ve al médico y no entrenes."])
