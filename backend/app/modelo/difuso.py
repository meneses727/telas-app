"""Motor de inferencia difusa Mamdani (lógica pura).

1. Fuzzificación con funciones trapezoidales (triangulares si b == c).
2. Activación de cada regla: mínimo (AND) de sus tres antecedentes × peso.
3. Agregación: máximo por etiqueta de salida.
4. Defuzzificación por centroide sobre el universo de "reposición".
"""
import numpy as np

PASOS_UNIVERSO_SALIDA = 500


def grado_pertenencia_trapezoidal(x: float, a: float, b: float, c: float, d: float) -> float:
    """La meseta [b, c] se evalúa primero para que los hombros (a == b o
    c == d) valgan 1 en el borde del universo."""
    if b <= x <= c:
        return 1.0
    if x <= a or x >= d:
        return 0.0
    if a < x < b:
        return (x - a) / (b - a)
    if c < x < d:
        return (d - x) / (d - c)
    return 0.0


def fuzzificar(variable: dict, valor: float) -> dict[str, float]:
    """Recorta el valor al universo [mínimo, máximo] (un valor extremo no debe
    dar grado 0 en todo) y devuelve el grado en cada conjunto."""
    valor = max(float(variable["minimo"]), min(float(variable["maximo"]), float(valor)))
    return {
        etiqueta: round(grado_pertenencia_trapezoidal(valor, a, b, c, d), 4)
        for etiqueta, a, b, c, d in variable["conjuntos"]
    }


def evaluar_reglas(reglas: list[dict], g_cob: dict, g_dem: dict, g_ten: dict) -> list[dict]:
    activadas = []
    for r in reglas:
        if not r.get("activa", True):
            continue
        grado = min(
            g_cob.get(r["cobertura"], 0.0),
            g_dem.get(r["demanda_relativa"], 0.0),
            g_ten.get(r["tendencia"], 0.0),
        ) * float(r.get("peso", 1.0))
        if grado > 0:
            activadas.append({**r, "grado_activacion": round(grado, 4)})
    return sorted(activadas, key=lambda x: x["grado_activacion"], reverse=True)


def defuzzificar_centroide(variable_salida: dict, activadas: list[dict]) -> float | None:
    if not activadas:
        return None
    conjuntos = variable_salida["conjuntos"]
    xs = np.linspace(min(c[1] for c in conjuntos), max(c[4] for c in conjuntos), PASOS_UNIVERSO_SALIDA)

    grado_por_etiqueta: dict[str, float] = {}
    for r in activadas:
        grado_por_etiqueta[r["reposicion"]] = max(grado_por_etiqueta.get(r["reposicion"], 0.0), r["grado_activacion"])

    mu = np.zeros_like(xs)
    for etiqueta, a, b, c, d in conjuntos:
        g = grado_por_etiqueta.get(etiqueta, 0.0)
        if g <= 0:
            continue
        mu_conj = np.array([grado_pertenencia_trapezoidal(x, a, b, c, d) for x in xs])
        mu = np.maximum(mu, np.minimum(mu_conj, g))

    area = mu.sum()
    if area == 0:
        return None
    return round(float((xs * mu).sum() / area), 2)


def inferir(variables: dict, reglas: list[dict], cobertura: float, demanda: float, tendencia: float) -> dict:
    """Pipeline Mamdani completo. Devuelve el % de reposición y el detalle
    para explicar el resultado al planificador."""
    g_cob = fuzzificar(variables["cobertura"], cobertura)
    g_dem = fuzzificar(variables["demanda_relativa"], demanda)
    g_ten = fuzzificar(variables["tendencia"], tendencia)
    activadas = evaluar_reglas(reglas, g_cob, g_dem, g_ten)
    pct = defuzzificar_centroide(variables["reposicion"], activadas)
    return {
        "grados_cobertura": g_cob,
        "grados_demanda": g_dem,
        "grados_tendencia": g_ten,
        "reglas_activadas": [
            {
                "codigo": r["codigo"],
                "condiciones": f"SI cobertura={r['cobertura']} Y demanda={r['demanda_relativa']} Y tendencia={r['tendencia']}",
                "conclusion": r["reposicion"],
                "grado_activacion": r["grado_activacion"],
            }
            for r in activadas
        ],
        "pct_reposicion": pct,
        "no_concluyente": pct is None,
    }
