"""Bases de conocimiento del motor difuso.

Formato común (lo usan el seed de la base de datos y la evaluación):
  variables = {nombre: {"minimo", "maximo", "conjuntos": [(etiqueta, a, b, c, d), ...]}}
  reglas    = [{"codigo", "cobertura", "demanda_relativa", "tendencia", "reposicion", "peso"}, ...]

Dos bases:
- "actual": la de 12 reglas que hoy usa el sistema (borrador sin validar).
- "extendida": agrega demanda Baja, tendencia Descendente y una salida Nula
  (13 conjuntos, 27 reglas) para que el motor también pueda recomendar pedir
  menos cuando la venta cae. TAMBIÉN es un borrador: la evaluación sirve para
  decidir cuál conviene, y las reglas deben revisarse con la jefa de
  planificación antes de reportarlas como conocimiento experto.
"""

# Cobertura a la llegada (días): por debajo del periodo de revisión (7 días)
# la tela se agota antes del siguiente pedido; desde 40 días hay exceso (dato
# de la jefa de planificación).
PERIODO_REVISION_DIAS = 7
EXCESO_DIAS = 40
_R, _E = PERIODO_REVISION_DIAS, EXCESO_DIAS

_COBERTURA = {
    "minimo": 0, "maximo": 60,
    "conjuntos": [
        ("Crítica", 0, 0, 0, _R),
        ("Adecuada", 0, _R, _E - 10, _E),
        ("Exceso", _E - 10, _E, 60, 60),
    ],
}


def _reglas(tabla):
    return [
        {"codigo": f"R{i:02d}", "cobertura": c, "demanda_relativa": d, "tendencia": t,
         "reposicion": r, "peso": 1.0}
        for i, (c, d, t, r) in enumerate(tabla, start=1)
    ]


# ---------------------------------------------------------------- base actual
VARIABLES_ACTUAL = {
    "cobertura": _COBERTURA,
    "demanda_relativa": {
        "minimo": 0, "maximo": 2.5,
        "conjuntos": [("Normal", 0, 0, 1.0, 1.3), ("Alta", 1.1, 1.5, 2.5, 2.5)],
    },
    "tendencia": {
        "minimo": -1, "maximo": 1,
        "conjuntos": [("Estable", -1, -1, -0.1, 0.15), ("Ascendente", 0.0, 0.3, 1, 1)],
    },
    "reposicion": {
        "minimo": 0, "maximo": 100,
        "conjuntos": [("Baja", 0, 0, 15, 30), ("Media", 20, 45, 45, 70), ("Alta", 55, 75, 100, 100)],
    },
}

REGLAS_ACTUAL = _reglas([
    ("Crítica", "Normal", "Estable", "Alta"),
    ("Crítica", "Normal", "Ascendente", "Alta"),
    ("Crítica", "Alta", "Estable", "Alta"),
    ("Crítica", "Alta", "Ascendente", "Alta"),
    ("Adecuada", "Normal", "Estable", "Baja"),
    ("Adecuada", "Normal", "Ascendente", "Media"),
    ("Adecuada", "Alta", "Estable", "Media"),
    ("Adecuada", "Alta", "Ascendente", "Alta"),
    ("Exceso", "Normal", "Estable", "Baja"),
    ("Exceso", "Normal", "Ascendente", "Baja"),
    ("Exceso", "Alta", "Estable", "Baja"),
    ("Exceso", "Alta", "Ascendente", "Media"),
])

# ------------------------------------------------------------ base extendida
VARIABLES_EXTENDIDA = {
    "cobertura": _COBERTURA,
    "demanda_relativa": {
        "minimo": 0, "maximo": 2.5,
        "conjuntos": [
            ("Baja", 0, 0, 0.6, 0.85),
            ("Normal", 0.6, 0.85, 1.0, 1.3),
            ("Alta", 1.1, 1.5, 2.5, 2.5),
        ],
    },
    "tendencia": {
        "minimo": -1, "maximo": 1,
        "conjuntos": [
            ("Descendente", -1, -1, -0.3, 0.0),
            ("Estable", -0.3, 0.0, 0.0, 0.3),
            ("Ascendente", 0.0, 0.3, 1, 1),
        ],
    },
    "reposicion": {
        "minimo": 0, "maximo": 100,
        "conjuntos": [
            ("Nula", 0, 0, 0, 20),
            ("Baja", 5, 22, 22, 40),
            ("Media", 25, 50, 50, 75),
            ("Alta", 60, 85, 100, 100),
        ],
    },
}

_TABLA_EXTENDIDA = []
_CONCLUSIONES = {
    # cobertura: {demanda: (Descendente, Estable, Ascendente)}
    "Crítica": {"Baja": ("Media", "Media", "Alta"),
                "Normal": ("Media", "Alta", "Alta"),
                "Alta": ("Alta", "Alta", "Alta")},
    "Adecuada": {"Baja": ("Nula", "Nula", "Baja"),
                 "Normal": ("Nula", "Baja", "Media"),
                 "Alta": ("Baja", "Media", "Alta")},
    "Exceso": {"Baja": ("Nula", "Nula", "Nula"),
               "Normal": ("Nula", "Nula", "Baja"),
               "Alta": ("Nula", "Baja", "Media")},
}
for _cob, _por_dem in _CONCLUSIONES.items():
    for _dem, _salidas in _por_dem.items():
        for _ten, _sal in zip(("Descendente", "Estable", "Ascendente"), _salidas):
            _TABLA_EXTENDIDA.append((_cob, _dem, _ten, _sal))
REGLAS_EXTENDIDA = _reglas(_TABLA_EXTENDIDA)

# ------------------------------------------------- bases validadas por la experta
# Validación con la jefa de planificación (cuestionario, nov-2026):
#  - acuerdo con 11 de las 12 reglas de la base actual;
#  - el exceso empieza en 60 días de venta (no 40); el riesgo en 7 días;
#  - regla 5 (Adecuada, Normal, Estable): colchón MEDIO en telas de color entero,
#    BAJO en telas estampadas (los diseños pasan de moda);
#  - con demanda por debajo de lo normal o venta bajando: "no pido" (salida Nula y,
#    en la política, la regla de negocio no_pedir_si_cae).
EXCESO_EXPERTA_DIAS = 60
_COBERTURA_EXPERTA = {
    "minimo": 0, "maximo": 90,
    "conjuntos": [
        ("Crítica", 0, 0, 0, _R),
        ("Adecuada", 0, _R, EXCESO_EXPERTA_DIAS - 10, EXCESO_EXPERTA_DIAS),
        ("Exceso", EXCESO_EXPERTA_DIAS - 10, EXCESO_EXPERTA_DIAS, 90, 90),
    ],
}
VARIABLES_EXPERTA = {**VARIABLES_EXTENDIDA, "cobertura": _COBERTURA_EXPERTA}


def _tabla_experta(colchon_regla5: str):
    tabla = []
    for cob, por_dem in _CONCLUSIONES.items():
        for dem, salidas in por_dem.items():
            for ten, sal in zip(("Descendente", "Estable", "Ascendente"), salidas):
                if (cob, dem, ten) == ("Adecuada", "Normal", "Estable"):
                    sal = colchon_regla5
                tabla.append((cob, dem, ten, sal))
    return _reglas(tabla)


REGLAS_EXPERTA_LISA = _tabla_experta("Media")
REGLAS_EXPERTA_ESTAMPADA = _tabla_experta("Baja")

BASES = {
    "actual": (VARIABLES_ACTUAL, REGLAS_ACTUAL),
    "extendida": (VARIABLES_EXTENDIDA, REGLAS_EXTENDIDA),
    "experta_lisa": (VARIABLES_EXPERTA, REGLAS_EXPERTA_LISA),
    "experta_estampada": (VARIABLES_EXPERTA, REGLAS_EXPERTA_ESTAMPADA),
}
