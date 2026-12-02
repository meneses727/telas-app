"""Servicio de recomendación de compra (pantallas 10.5 y 10.6): adaptador
entre la base de datos y el núcleo del modelo (`app/modelo/politica.py`).

  inventario + historial de ventas (hasta la fecha de referencia)
  → minería (índice estacional, demanda relativa, tendencia)
  → motor Mamdani → % de reposición R*
  → metros y rollos a pedir.

Todo el cálculo vive en `app/modelo/`, que es el mismo código que usa la
evaluación offline (`evaluacion/backtest.py`).
"""
from datetime import date

from sqlalchemy.orm import Session

from app.models.importacion import InventarioSnapshot
from app.models.tela import Tela
from app.modelo import politica
from app.services import mineria as servicio_mineria
from app.services import motor_difuso as servicio_motor


def _snapshot(db: Session, tela_id: int, fecha_referencia: date) -> InventarioSnapshot | None:
    """Último inventario con fecha de corte <= fecha de referencia."""
    return (
        db.query(InventarioSnapshot)
        .filter(InventarioSnapshot.tela_id == tela_id, InventarioSnapshot.fecha_corte <= fecha_referencia)
        .order_by(InventarioSnapshot.fecha_corte.desc())
        .first()
    )


def _plazo_entrega_dias(tela: Tela) -> int | None:
    if tela.proveedor is not None and tela.proveedor.lead_time_dias:
        return int(tela.proveedor.lead_time_dias)
    return None  # el núcleo usa el plazo por defecto (60 días)


def _calcular(db: Session, tela_id: int, fecha_referencia: date, **forzados) -> dict:
    tela = db.query(Tela).filter(Tela.id == tela_id).first()
    if tela is None:
        raise ValueError("Tela no encontrada")
    snap = _snapshot(db, tela_id, fecha_referencia)
    variables, reglas = servicio_motor.cargar_base(db)
    resultado = politica.recomendar(
        servicio_mineria.historial(db, tela_id, fecha_referencia),
        fecha_referencia,
        stock=float(snap.stock_metros) if snap else None,
        en_transito=float(snap.en_transito_metros or 0) if snap else 0.0,
        plazo_dias=_plazo_entrega_dias(tela),
        m_por_rollo=float(tela.m_por_rollo),
        variables=variables,
        reglas=reglas,
        p=servicio_mineria.parametros_modelo(),
        percepcion=servicio_mineria.ultima_percepcion(db, tela_id, fecha_referencia),
        **forzados,
    )
    return {"tela_id": tela.id, "tela_codigo": tela.codigo, **resultado}


def cobertura_dias_tela(db: Session, tela_id: int, fecha_referencia: date | None = None) -> dict:
    """Para el dashboard: cobertura a la llegada (puede ser inf), stock y consumo."""
    r = _calcular(db, tela_id, fecha_referencia or date.today())
    return {
        "cobertura_dias": r.get("cobertura_dias_raw"),
        "stock_actual": r.get("stock_actual_metros"),
        "consumo_diario": r.get("consumo_diario_promedio"),
        "motivo": r.get("motivo"),
    }


def generar_recomendacion_compra(db: Session, tela_id: int, fecha_referencia: date | None = None) -> dict:
    return _calcular(db, tela_id, fecha_referencia or date.today())


def generar_recomendacion_simulada(
    db: Session,
    tela_id: int,
    demanda_relativa_pct: float,
    tendencia_pct: float,
    fecha_referencia: date | None = None,
) -> dict:
    """Pantalla 10.6: reemplaza la demanda relativa y la tendencia reales por
    los valores de los sliders (100 % = ratio 1.0; -50 % = score -0.5). La
    cobertura sigue saliendo del inventario real."""
    r = _calcular(
        db, tela_id, fecha_referencia or date.today(),
        demanda_ratio_forzada=demanda_relativa_pct / 100.0,
        tendencia_score_forzado=tendencia_pct / 100.0,
    )
    if r["stock_actual_metros"] is None:
        raise ValueError(r["motivo"])
    return r
