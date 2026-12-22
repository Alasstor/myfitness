"""Fuerza en casa sin material: dos rutinas (A y B), dos días por semana, con progresión automática.

Cada ejercicio tiene una escalera de variantes, de más fácil a más difícil, y un rango de
repeticiones. Cuando haces todas las series en lo alto del rango, la app sube de variante. Donde
hace falta peso se usa una mochila con libros o botellas de agua (1 litro = 1 kg).
"""
from datetime import date, timedelta

SEMANA = 2             # sesiones por semana
SEPARACION = 2         # días mínimos entre dos sesiones (48 h)
SERIES = 3
SERIES_INICIO = 2      # las dos primeras veces de cada rutina, para no quedarse con agujetas en la bici
DESCANSO = 45          # segundos entre series

# id: (nombre, unidad, por lado, mínimo, máximo, nivel inicial, [variantes], [cómo])
E = {
    "flexiones": ("Flexiones", "rep", False, 8, 15, 2,
                  ["Con las manos en la encimera", "Con las rodillas apoyadas", "En el suelo", "Bajando en 3 segundos", "Con los pies en una silla"],
                  "Cuerpo recto de la cabeza a los pies. Baja hasta casi tocar y sube sin arquear la espalda."),
    "silla": ("Sentadilla a la silla", "rep", False, 10, 15, 0,
              ["Hasta sentarte y levantarte", "Bajando en 3 segundos, sin dejarte caer", "Con mochila de 5 kg", "Con mochila de 10 kg"],
              "Peso en los talones y rodillas hacia la punta de los pies. Si la rodilla molesta, usa una silla más alta."),
    "sentadilla": ("Sentadilla", "rep", False, 10, 15, 1,
                   ["Libre", "Con mochila de 8 kg", "Búlgara, con un pie atrás en la silla (reps por pierna)", "Búlgara con mochila de 8 kg (reps por pierna)"],
                   "Baja hasta que los muslos queden paralelos al suelo, con el pecho alto."),
    "remo": ("Remo con mochila", "rep", True, 10, 15, 1,
             ["Mochila de 5 kg", "Mochila de 8 kg", "Mochila de 10 kg", "Mochila de 12 kg, subiendo en 1 y bajando en 3 segundos"],
             "Una mano y una rodilla en la silla, espalda plana. Lleva el codo a la cadera, sin girar el tronco."),
    "puente": ("Puente de glúteo", "rep", False, 10, 15, 1,
               ["Con los dos pies", "Con los dos pies, 3 segundos arriba", "A una pierna (reps por pierna)", "A una pierna, con el pie en una silla (reps por pierna)"],
               "Tumbado boca arriba. Sube la cadera apretando el glúteo, sin arquear la zona lumbar."),
    "plancha": ("Plancha", "s", False, 20, 60, 1,
                ["Con las rodillas apoyadas", "Con los antebrazos", "Levantando un pie, 5 segundos cada uno", "Con los brazos estirados, tocándote los hombros"],
                "Aprieta abdomen y glúteo. Si se hunde la cadera, se acabó la serie."),
    "pica": ("Flexiones en pica", "rep", False, 6, 12, 0,
             ["Con las manos en la encimera", "En el suelo, cadera alta", "Con los pies en una silla"],
             "Cadera alta, cuerpo en V invertida. Baja la cabeza hacia delante de las manos: trabaja el hombro."),
    "bisagra": ("Peso muerto con mochila", "rep", False, 10, 15, 0,
                ["Mochila de 8 kg", "Mochila de 12 kg", "A una pierna, sin peso (reps por pierna)", "A una pierna, con mochila de 8 kg (reps por pierna)"],
                "Mochila pegada al cuerpo. Lleva la cadera atrás con la espalda plana y las rodillas casi fijas."),
    "espalda": ("Elevaciones en Y", "rep", False, 10, 15, 0,
                ["Tumbado boca abajo, brazos en Y", "Con 2 segundos arriba", "Con una botella de medio litro en cada mano"],
                "Sube los brazos con los pulgares al techo y junta las escápulas. No fuerces el cuello."),
    "gemelo": ("Gemelo de pie", "rep", False, 12, 20, 1,
               ["Con los dos pies", "A una pierna (reps por pierna)", "A una pierna, en un escalón", "A una pierna, en un escalón y con mochila de 8 kg"],
               "Apóyate en la pared solo para el equilibrio. Sube del todo y baja despacio."),
    "lateral": ("Plancha lateral", "s", True, 20, 45, 1,
                ["Con las rodillas apoyadas", "Con los pies juntos", "Con la pierna de arriba levantada"],
                "Codo bajo el hombro y cuerpo en línea recta."),
}
RUTINAS = {"A": ["flexiones", "silla", "remo", "puente", "plancha"], "B": ["pica", "bisagra", "espalda", "gemelo", "lateral"]}
DIAS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def ejercicios(rut, rodilla):
    return [("sentadilla" if e == "silla" and not rodilla else e) for e in RUTINAS[rut]]


def siguiente(ex, hist):
    """Variante y objetivo de la próxima vez. hist: [{lvl, sets, sens}] de este ejercicio, de más antigua a más reciente."""
    _, uni, _, lo, hi, ini, var, _ = E[ex]
    paso = 5 if uni == "s" else 1
    if not hist:
        return {"lvl": ini, "obj": lo + (paso * 2 if uni == "rep" else 10), "nota": "Primera vez: párate cuando te queden 2 repeticiones." if uni == "rep" else "Primera vez."}
    h = hist[-1]
    lvl, peor = min(max(int(h["lvl"]), 0), len(var) - 1), min(h["sets"])
    if peor >= hi and h.get("sens") != "duro":
        if lvl < len(var) - 1:
            return {"lvl": lvl + 1, "obj": lo, "nota": "Subes de variante."}
        return {"lvl": lvl, "obj": hi, "nota": "Estás en lo más alto: mantén o añade peso."}
    if peor < lo:
        antes = hist[-2] if len(hist) > 1 else None
        if lvl and antes and antes["lvl"] == h["lvl"] and min(antes["sets"]) < lo:
            return {"lvl": lvl - 1, "obj": lo + paso * 2, "nota": "Baja una variante y consolida."}
        return {"lvl": lvl, "obj": lo, "nota": "Repite hasta llegar al mínimo."}
    if h.get("sens") == "duro":
        return {"lvl": lvl, "obj": min(peor, hi), "nota": "Igual que la última vez."}
    return {"lvl": lvl, "obj": min(peor + paso * (2 if h.get("sens") == "facil" else 1), hi), "nota": f"La última vez: {peor}{' s' if uni == 's' else ''}."}


def rutina(rut, logs, rodilla, descarga=False):
    n = sum(1 for x in logs if x["rut"] == rut)
    series = SERIES_INICIO if n < 2 or descarga else SERIES
    out = []
    for e in ejercicios(rut, rodilla):
        nom, uni, lado, lo, hi, _, var, como = E[e]
        h = [{**i, "sens": x.get("sens")} for x in logs for i in x["items"] if i["id"] == e and i.get("sets")]
        s = siguiente(e, h)
        out.append({"id": e, "nombre": nom, "uni": uni, "lado": lado, "lo": lo, "hi": hi, "variantes": var, "como": como, **s})
    # minutos: cada serie, unos 40 s (el doble si es por lado), más el descanso, y 4 min de calentamiento
    seg = sum(series * (40 * (2 if x["lado"] else 1) + DESCANSO) for x in out)
    return {"rut": rut, "series": series, "ejercicios": out, "min": round((seg / 60 + 4) / 5) * 5, "veces": n}


def estado(today, hechos, plan, dura_hoy=False, entreno_hoy=False):
    """¿Toca hoy? hechos: días con fuerza (Garmin o apuntada). plan: el entreno recomendado."""
    t = date.fromisoformat(today)
    lunes = t - timedelta(days=t.weekday())
    hs = sorted({d for d in hechos if d <= today})
    sem = [d for d in hs if d >= lunes.isoformat()]
    ult = hs[-1] if hs else None
    desde = (t - date.fromisoformat(ult)).days if ult else 99
    faltan, quedan = SEMANA - len(sem), 7 - t.weekday()
    out = {"hechas": len(sem), "meta": SEMANA, "ultima": ult, "toca": False, "opcional": False}
    kind = (plan or {}).get("kind") if not entreno_hoy else None      # si ya entrenaste, el plan es de mañana
    if ult == today:
        out["por"] = "Hecha por hoy."
    elif faltan <= 0:
        out["por"] = "Ya tienes las dos de esta semana."
    elif kind in ("descanso", "recuperacion"):
        out["por"] = "Hoy tu cuerpo pide descanso: mejor otro día."
    elif desde < SEPARACION:
        out["por"] = "Deja 48 horas entre una y otra: a partir de mañana."
    elif dura_hoy or kind in ("vo2", "umbral") or (kind and (plan or {}).get("is_test")):
        out["por"] = "Hoy ya es día exigente: mejor en uno suave."
    elif kind == "larga" and quedan > faltan * 2:
        out["opcional"] = True
        out["por"] = "Hoy la salida es larga: mejor otro día, vas bien de tiempo."
    elif desde >= 3 or quedan <= faltan * 2 or (plan or {}).get("dose") == "corta" or kind == "suave":
        out["toca"] = True
        out["por"] = ("Después de lo que ya has hecho hoy." if entreno_hoy else
                      "Antes o después del entreno, como prefieras." if kind else "")
    else:
        out["opcional"] = True
        out["por"] = "Hoy puedes, pero tienes días de sobra esta semana."
    return out


def progreso(logs):
    """Primera vez frente a la última de cada ejercicio, y lo hecho por semana."""
    out = []
    for e, (nom, uni, _, _, _, _, var, _) in E.items():
        h = [(x["day"], i) for x in logs for i in x["items"] if i["id"] == e and i.get("sets")]
        if len(h) > 1:
            (d0, a), (d1, b) = h[0], h[-1]
            f = lambda i: f"{var[min(int(i['lvl']), len(var) - 1)]}: {max(i['sets'])}{' s' if uni == 's' else ''}"
            up = (int(b["lvl"]), max(b["sets"])) > (int(a["lvl"]), max(a["sets"]))
            out.append({"nombre": nom, "antes": f(a), "dia0": d0, "ahora": f(b), "sube": up, "veces": len(h)})
    return out
