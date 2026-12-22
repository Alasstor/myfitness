"""Constancia: aviso de parón y comparación de este invierno con los anteriores.

El aviso sale del propio histórico: a partir de unos días sin actividades, cuántas veces acabó en
un parón largo. No juzga los descansos: con descanso recomendado o parada a propósito, calla.
"""
from datetime import date, timedelta

AVISO = 4          # días desde la última actividad para avisar en la app
MOVIL = 5          # y para la notificación del móvil (y otra vez al doble)
LARGO = 14         # un parón «largo»: dos semanas o más


def _d(s):
    return date.fromisoformat(s)


def paron(days, today, silencio=None, descansa=False, molestias=False, sport=None):
    """days: días con alguna actividad. silencio: último día activo cuando dijiste que parabas a propósito."""
    ds = sorted({d for d in days if d <= today})
    if not ds:
        return None
    last = ds[-1]
    n = (_d(today) - _d(last)).days
    g = [((_d(b) - _d(a)).days - 1, a, b) for a, b in zip(ds, ds[1:])]
    k = max(n - 1, AVISO)
    veces = [x for x in g if x[0] >= k]
    largos = [x for x in veces if x[0] >= max(LARGO, k + 1)]
    out = {"last": last, "dias": n, "k": k, "veces": len(veces), "largos": len(largos), "silencio": silencio == last,
           "aviso": n >= AVISO and silencio != last and not descansa, "movil": [MOVIL, 2 * MOVIL]}
    if out["aviso"]:
        if molestias:
            s = "20 min de bici muy suave o de natación, sin impacto. Si la molestia sigue, para y que te la vean."
        else:
            s = "20-25 min suaves" + (f" de {sport}" if sport else "") + ", o la rutina de fuerza. Hoy el objetivo es solo no perder el hilo."
        out["propuesta"] = s
    return out


def inviernos(acts, today):
    """Horas de cada invierno (1 nov - 28/29 feb): hasta el mismo día que hoy y en total.
    acts: [(día, segundos)]. Solo inviernos con datos desde el principio."""
    t = _d(today)
    if not (t.month >= 11 or t.month <= 3):
        return None
    y0 = t.year if t.month >= 11 else t.year - 1
    first = min((d for d, _ in acts), default=None)
    if not first:
        return None
    out = []
    for y in range(int(first[:4]), y0 + 1):
        a, fin = date(y, 11, 1), date(y + 1, 3, 1) - timedelta(days=1)
        if first > a.isoformat():
            continue
        corte = min(a + (t - date(y0, 11, 1)), fin)
        w = [(d, s) for d, s in acts if a.isoformat() <= d <= fin.isoformat() and d <= today]
        h = [(d, s) for d, s in w if d <= corte.isoformat()]
        ds = sorted({d for d, _ in w})
        bordes = [(a - timedelta(days=1)).isoformat()] + ds + [min((fin + timedelta(days=1)).isoformat(), today if y == y0 else "9999")]
        hueco = max(((_d(q) - _d(p)).days - 1 for p, q in zip(bordes, bordes[1:])), default=0)
        out.append({"inv": f"{y}-{(y + 1) % 100:02d}", "actual": y == y0, "horas": round(sum(s for _, s in h) / 3600, 1),
                    "dias": len({d for d, _ in h}), "total": round(sum(s for _, s in w) / 3600, 1), "paron": max(hueco, 0)})
    return {"rows": out, "corte": min(t, date(y0 + 1, 3, 1) - timedelta(days=1)).isoformat()} if out else None
