"""Motor de inferencia difusa Mamdani: adaptador entre la base de datos y el
núcleo del modelo (`app/modelo/difuso.py`).

Las funciones de pertenencia y la base de reglas se leen de la base de datos
(tablas `variables_linguisticas`, `conjuntos_difusos`, `reglas_difusas`) para
que la jefa de planificación pueda ajustarlas sin tocar código. El cálculo en
sí está en `app/modelo/difuso.py`, que es el mismo código que usa la
evaluación offline (`evaluacion/backtest.py`).
"""
from sqlalchemy.orm import Session

from app.models.motor_difuso import VariableLinguistica, ConjuntoDifuso, ReglaDifusa
from app.modelo import difuso

NOMBRES_VARIABLES = ("cobertura", "demanda_relativa", "tendencia", "reposicion")


def cargar_base(db: Session) -> tuple[dict, list[dict]]:
    """Lee variables, conjuntos y reglas activas en el formato del núcleo."""
    variables = {}
    for nombre in NOMBRES_VARIABLES:
        var = db.query(VariableLinguistica).filter(VariableLinguistica.nombre == nombre).first()
        if var is None:
            raise ValueError(f"Variable lingüística '{nombre}' no está configurada")
        conjuntos = db.query(ConjuntoDifuso).filter(ConjuntoDifuso.variable_id == var.id).all()
        variables[nombre] = {
            "minimo": float(var.minimo),
            "maximo": float(var.maximo),
            "conjuntos": [(c.etiqueta, float(c.a), float(c.b), float(c.c), float(c.d)) for c in conjuntos],
        }
    reglas = [
        {
            "codigo": r.codigo,
            "cobertura": r.cobertura,
            "demanda_relativa": r.demanda_relativa,
            "tendencia": r.tendencia,
            "reposicion": r.reposicion,
            "peso": float(r.peso),
            "activa": r.activa,
        }
        for r in db.query(ReglaDifusa).filter(ReglaDifusa.activa.is_(True)).all()
    ]
    return variables, reglas


def generar_recomendacion(db: Session, cobertura_dias: float, demanda_ratio: float, tendencia_score: float) -> dict:
    """Ejecuta el pipeline Mamdani completo con valores crudos."""
    variables, reglas = cargar_base(db)
    return difuso.inferir(variables, reglas, cobertura_dias, demanda_ratio, tendencia_score)
