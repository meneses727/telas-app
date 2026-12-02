"""Carga inicial del motor difuso: variables, conjuntos y base de reglas.

Las bases están definidas en `app/modelo/config_difusa.py` (las mismas que usa
la evaluación offline):
  - actual:    3 entradas con 3/2/2 conjuntos y 3 de salida → 12 reglas.
  - extendida: agrega demanda Baja, tendencia Descendente y salida Nula
               → 13 conjuntos y 27 reglas.
  - experta_lisa / experta_estampada: la extendida ajustada con la validación de
               la jefa de planificación (exceso desde 60 días; regla 5 con colchón
               Medio en telas de color entero y Bajo en estampadas). RECOMENDADA.
Ambas son BORRADORES que deben validarse con la jefa de planificación del caso
de estudio antes de usarse para decisiones reales. Elegir la base según los
resultados de `evaluacion/backtest.py`.

Uso: python -m app.seed_difuso [actual|extendida|experta_lisa|experta_estampada]   (por defecto: experta_lisa)
El sistema carga una sola base; para usar una base distinta por tipo de tela hace
falta agregar el tipo a la tabla de telas (pendiente para el sistema del próximo ciclo).
"""
import sys

from app.core.database import SessionLocal
from app.models.motor_difuso import VariableLinguistica, ConjuntoDifuso, ReglaDifusa
from app.modelo.config_difusa import BASES


def run(nombre_base: str = "experta_lisa"):
    if nombre_base not in BASES:
        raise SystemExit(f"Base desconocida '{nombre_base}'. Opciones: {', '.join(BASES)}")
    variables, reglas = BASES[nombre_base]
    db = SessionLocal()
    try:
        db.query(ReglaDifusa).delete()
        db.query(ConjuntoDifuso).delete()
        db.query(VariableLinguistica).delete()
        db.commit()

        for nombre, var in variables.items():
            variable = VariableLinguistica(nombre=nombre, minimo=var["minimo"], maximo=var["maximo"])
            db.add(variable)
            db.flush()
            for etiqueta, a, b, c, d in var["conjuntos"]:
                db.add(ConjuntoDifuso(variable_id=variable.id, etiqueta=etiqueta, a=a, b=b, c=c, d=d))
        for r in reglas:
            db.add(ReglaDifusa(codigo=r["codigo"], cobertura=r["cobertura"], demanda_relativa=r["demanda_relativa"],
                               tendencia=r["tendencia"], reposicion=r["reposicion"], peso=r["peso"], activa=True))
        db.commit()
        n_conj = sum(len(v["conjuntos"]) for v in variables.values())
        print(f"Motor difuso cargado (base '{nombre_base}'): {n_conj} conjuntos, {len(reglas)} reglas (borrador).")
    finally:
        db.close()


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "experta_lisa")
