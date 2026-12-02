"""Minería de datos: segmentación de colores por CICLO DE VIDA (K-Means).

Problema que resuelve: con el promedio de los últimos W días, el modelo
sobreestimaba la venta futura de cada color (sesgo MFB = 1,41), porque muchos
colores pierden venta con la moda. Un color nuevo, uno en crecimiento, uno
estable y uno en declive no deben pronosticarse igual.

Cómo funciona:
1. Para cada color y fecha se calculan 3 rasgos con el historial HASTA esa fecha:
   - tendencia: venta de los últimos 60 días frente a los 60 anteriores;
   - nivel frente al pico: venta de los últimos 60 días / su mejor racha de 60 días;
   - irregularidad: coeficiente de variación de la venta semanal (12 semanas).
   (No se usa la "edad" del color: el código con color recién existe desde
   mar-2025, así que todos los colores parecerían nuevos en 2025.)
2. K-Means agrupa esos puntos (rasgos estandarizados). Cada grupo recibe un
   nombre según su centroide: en crecimiento, estable, en declive o intermitente.
3. Para cada grupo se aprende un FACTOR de pronóstico:
   venta real de los 90 días siguientes / (consumo diario de los últimos W días × 90).
   Solo con fechas cuya ventana de 90 días termina antes del corte de
   entrenamiento, para no usar información del periodo de prueba.
4. Al recomendar, el consumo diario del color se multiplica por el factor de su grupo.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from app.modelo.mineria import HistorialVentas

RASGOS = ["tendencia_60", "nivel_vs_pico", "irregularidad"]
HORIZONTE_FACTOR = 90


def rasgos(h: HistorialVentas, ref: date) -> np.ndarray | None:
    primera = h.primera_fecha(ref)
    if primera is None or (ref - primera).days < 60:
        return None
    ult = h.total(ref - timedelta(days=60), ref)
    ant = h.total(ref - timedelta(days=120), ref - timedelta(days=60))
    tendencia = (ult - ant) / ant if ant > 0 else (1.0 if ult > 0 else 0.0)
    tendencia = float(np.clip(tendencia, -1, 2))
    # mejor racha de 60 días en el historial (pasos de 15 días)
    picos, d = [], primera + timedelta(days=60)
    while d <= ref:
        picos.append(h.total(d - timedelta(days=60), d))
        d += timedelta(days=15)
    pico = max(picos + [ult]) or 1.0
    semanas = np.array([h.total(ref - timedelta(days=7 * (i + 1)), ref - timedelta(days=7 * i)) for i in range(12)])
    irreg = float(min(5.0, semanas.std(ddof=1) / semanas.mean())) if semanas.mean() > 0 else 5.0
    return np.array([tendencia, ult / pico, irreg], dtype=float)


def _kmeans(x: np.ndarray, k: int, semilla: int = 2026, iteraciones: int = 100):
    """K-Means con inicialización k-means++ (numpy, para no depender de scikit-learn)."""
    rng = np.random.default_rng(semilla)
    cent = [x[rng.integers(len(x))]]
    for _ in range(1, k):
        d2 = np.min(((x[:, None, :] - np.array(cent)[None]) ** 2).sum(-1), axis=1)
        cent.append(x[rng.choice(len(x), p=d2 / d2.sum())])
    cent = np.array(cent)
    for _ in range(iteraciones):
        etiq = np.argmin(((x[:, None, :] - cent[None]) ** 2).sum(-1), axis=1)
        nuevo = np.array([x[etiq == j].mean(0) if (etiq == j).any() else cent[j] for j in range(k)])
        if np.allclose(nuevo, cent):
            break
        cent = nuevo
    return cent, etiq


def silueta(x: np.ndarray, etiq: np.ndarray) -> float:
    d = np.sqrt(((x[:, None, :] - x[None]) ** 2).sum(-1))
    s = []
    for i in range(len(x)):
        mismo = etiq == etiq[i]
        if mismo.sum() <= 1:
            continue
        a = d[i, mismo].sum() / (mismo.sum() - 1)
        b = min(d[i, etiq == j].mean() for j in set(etiq) if j != etiq[i])
        s.append((b - a) / max(a, b))
    return float(np.mean(s)) if s else 0.0


def _nombrar(cent_orig: np.ndarray) -> list[str]:
    """Nombra cada grupo por su centroide (en unidades originales)."""
    nombres = [""] * len(cent_orig)
    libres = set(range(len(cent_orig)))
    def tomar(j, n):
        nombres[j] = n
        libres.discard(j)
    tomar(max(libres, key=lambda j: cent_orig[j, 2]), "intermitente")                # venta más irregular
    tomar(max(libres, key=lambda j: cent_orig[j, 0]), "en crecimiento")              # mayor tendencia
    tomar(min(libres, key=lambda j: cent_orig[j, 1] + 0.5 * cent_orig[j, 0]), "en declive")  # lejos del pico y bajando
    for j in list(libres):
        tomar(j, "estable")
    return nombres


@dataclass
class Segmentador:
    medias: list
    desv: list
    centroides: list            # estandarizados
    nombres: list
    factores: dict              # nombre -> factor
    diagnostico: dict = field(default_factory=dict)

    def asignar(self, f: np.ndarray) -> str:
        z = (f - np.array(self.medias)) / np.array(self.desv)
        j = int(np.argmin(((np.array(self.centroides) - z) ** 2).sum(-1)))
        return self.nombres[j]

    def factor(self, h: HistorialVentas, ref: date) -> tuple[str | None, float]:
        f = rasgos(h, ref)
        if f is None:
            return "sin historial", 1.0
        g = self.asignar(f)
        return g, float(self.factores.get(g, 1.0))

    def a_dict(self) -> dict:
        return {"rasgos": RASGOS, "medias": self.medias, "desv": self.desv, "centroides": self.centroides,
                "nombres": self.nombres, "factores": self.factores, "diagnostico": self.diagnostico}

    @staticmethod
    def de_dict(d: dict) -> "Segmentador":
        return Segmentador(d["medias"], d["desv"], d["centroides"], d["nombres"], d["factores"], d.get("diagnostico", {}))


def entrenar(historiales: dict, desde: date, corte: date, ventana_consumo: int = 60, k: int = 4,
             paso_dias: int = 7) -> tuple[Segmentador, list[dict]]:
    """Entrena con fechas t en [desde, corte − 90]: rasgos con datos <= t y venta
    real de (t, t+90] <= corte. Nada posterior al corte se usa."""
    muestras = []
    t = desde
    while t + timedelta(days=HORIZONTE_FACTOR) <= corte:
        for cod, h in historiales.items():
            f = rasgos(h, t)
            if f is None:
                continue
            consumo = h.total(t - timedelta(days=ventana_consumo), t) / ventana_consumo
            real = h.total(t, t + timedelta(days=HORIZONTE_FACTOR))
            muestras.append({"codigo": cod, "fecha": t, "f": f, "pron": consumo * HORIZONTE_FACTOR, "real": real})
        t += timedelta(days=paso_dias)
    if len(muestras) < 4 * k:
        raise ValueError(f"Muy pocas muestras para entrenar la segmentación ({len(muestras)})")
    x = np.array([m["f"] for m in muestras])
    medias, desv = x.mean(0), x.std(0)
    desv[desv == 0] = 1.0
    z = (x - medias) / desv
    cent, etiq = _kmeans(z, k)
    nombres = _nombrar(cent * desv + medias)
    factores, resumen = {}, []
    for j, n in enumerate(nombres):
        sel = [m for m, e in zip(muestras, etiq) if e == j]
        pron, real = sum(m["pron"] for m in sel), sum(m["real"] for m in sel)
        fac = float(np.clip(real / pron, 0.3, 1.5)) if pron > 0 else 1.0
        factores[n] = round(fac, 3)
        c = cent[j] * desv + medias
        resumen.append({"grupo": n, "muestras": len(sel), "tendencia_60": round(c[0], 2),
                        "nivel_vs_pico": round(c[1], 2), "irregularidad": round(c[2], 2),
                        "sesgo_sin_corregir_MFB": round(pron / real, 2) if real > 0 else None,
                        "factor": factores[n]})
    idx = np.random.default_rng(0).choice(len(z), size=min(1500, len(z)), replace=False)
    diag = {"k": k, "muestras": len(muestras), "silueta": round(silueta(z[idx], etiq[idx]), 3),
            "entrenado_desde": str(desde), "corte": str(corte)}
    for kk in (3, 5):
        _, e2 = _kmeans(z, kk)
        diag[f"silueta_k{kk}"] = round(silueta(z[idx], e2[idx]), 3)
    return Segmentador(medias.tolist(), desv.tolist(), cent.tolist(), nombres, factores, diag), resumen
