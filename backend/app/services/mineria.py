"""Módulo de minería de datos: adaptador entre la base de datos y el núcleo
del modelo (`app/modelo/mineria.py`).

Calcula, a partir del historial de ventas HASTA la fecha de referencia:
- Índice estacional por mes y por tela, con totales mensuales; requiere al
  menos 12 meses completos, si no es neutro (1.0).
- Demanda relativa: ventas recientes frente a lo esperado según el historial
  y el índice estacional.
- Tendencia: variación de ventas, combinada con la percepción del planificador
  (escala 1-5) cuando está registrada.
- Clasificación de demanda por tela (Baja / Media / Alta) vía K-Means. Es
  informativa para el planificador; NO es una entrada del motor difuso.
"""
from datetime import date, timedelta
from decimal import Decimal

import numpy as np
from sklearn.cluster import KMeans
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.importacion import VentaHistorica
from app.models.mineria import IndiceEstacional, ClasificacionDemanda, EvaluacionExperta
from app.models.tela import Tela
from app.modelo import mineria as nucleo
from app.modelo.parametros import ParametrosModelo

VENTANA_RECIENTE_DIAS = 30


def parametros_modelo() -> ParametrosModelo:
    return ParametrosModelo(
        ventana_consumo_dias=settings.modelo_ventana_consumo_dias,
        margen_h_dias=settings.modelo_margen_h_dias,
        meses_minimos_estacionalidad=settings.modelo_meses_minimos_estacionalidad,
        usar_estacionalidad=settings.modelo_usar_estacionalidad,
        margen_z_variabilidad=settings.modelo_margen_z_variabilidad,
        no_pedir_si_cae=settings.modelo_no_pedir_si_cae,
    )


def historial(db: Session, tela_id: int, fecha_referencia: date) -> nucleo.HistorialVentas:
    """Ventas de la tela con fecha <= fecha_referencia (sin fuga de información)."""
    filas = (
        db.query(VentaHistorica.fecha, VentaHistorica.metros)
        .filter(VentaHistorica.tela_id == tela_id, VentaHistorica.fecha <= fecha_referencia)
        .all()
    )
    return nucleo.HistorialVentas((f, float(m)) for f, m in filas)


def ultima_percepcion(db: Session, tela_id: int, fecha_referencia: date) -> int | None:
    ev = (
        db.query(EvaluacionExperta)
        .filter(EvaluacionExperta.tela_id == tela_id)
        .order_by(EvaluacionExperta.fecha.desc())
        .first()
    )
    if ev is None or (ev.fecha and ev.fecha.date() > fecha_referencia):
        return None
    return ev.percepcion


def calcular_indice_estacional(db: Session, tela_id: int, fecha_referencia: date | None = None) -> dict[int, float]:
    """Recalcula y persiste el índice estacional (1-12) de una tela."""
    fecha_referencia = fecha_referencia or date.today()
    p = parametros_modelo()
    est = nucleo.indice_estacional(historial(db, tela_id, fecha_referencia), fecha_referencia,
                                   p.meses_minimos_estacionalidad)
    db.query(IndiceEstacional).filter(IndiceEstacional.tela_id == tela_id).delete()
    for mes, indice in est["indices"].items():
        db.add(IndiceEstacional(tela_id=tela_id, mes=mes, indice=Decimal(str(indice))))
    db.commit()
    return est["indices"]


def clasificar_demanda_todas(db: Session, fecha_referencia: date | None = None) -> dict[int, str]:
    """Clasifica la demanda reciente de TODAS las telas con K-Means (Baja/Media/Alta).

    El clustering compara el total de metros vendidos en los últimos
    `VENTANA_RECIENTE_DIAS` días entre telas, porque "alta" o "baja" demanda
    solo tiene sentido en relación a las demás telas del catálogo.
    """
    fecha_referencia = fecha_referencia or date.today()
    desde = fecha_referencia - timedelta(days=VENTANA_RECIENTE_DIAS)

    telas = db.query(Tela).all()
    totales: dict[int, float] = {}
    for tela in telas:
        total = (
            db.query(VentaHistorica)
            .filter(
                VentaHistorica.tela_id == tela.id,
                VentaHistorica.fecha >= desde,
                VentaHistorica.fecha <= fecha_referencia,
            )
            .all()
        )
        totales[tela.id] = sum(float(v.metros) for v in total)

    resultado: dict[int, str] = {}
    telas_con_ventas = {tid: val for tid, val in totales.items() if val > 0}

    if len(telas_con_ventas) < 3:
        # Sin suficiente variedad para 3 clústeres: clasificación simple por valor.
        for tid in totales:
            resultado[tid] = "media" if totales[tid] > 0 else "baja"
    else:
        ids = list(telas_con_ventas.keys())
        X = np.array([[telas_con_ventas[tid]] for tid in ids])
        n_clusters = min(3, len(ids))
        kmeans = KMeans(n_clusters=n_clusters, random_state=42, n_init=10).fit(X)

        # Ordena los clústeres por su centroide para asignar las etiquetas
        # Baja/Media/Alta de forma consistente (K-Means no las ordena solo).
        centroides = kmeans.cluster_centers_.flatten()
        orden = np.argsort(centroides)
        etiquetas_por_cluster = {}
        nombres = ["baja", "media", "alta"][:n_clusters]
        for posicion, cluster_idx in enumerate(orden):
            etiquetas_por_cluster[cluster_idx] = nombres[posicion]

        for idx, tid in enumerate(ids):
            resultado[tid] = etiquetas_por_cluster[kmeans.labels_[idx]]

        for tid in totales:
            if tid not in resultado:
                resultado[tid] = "baja"

    for tid, clase in resultado.items():
        db.add(ClasificacionDemanda(tela_id=tid, clase=clase))
    db.commit()
    return resultado


def demanda_relativa(db: Session, tela_id: int, fecha_referencia: date | None = None) -> dict:
    fecha_referencia = fecha_referencia or date.today()
    p = parametros_modelo()
    h = historial(db, tela_id, fecha_referencia)
    est = nucleo.indice_estacional(h, fecha_referencia, p.meses_minimos_estacionalidad)
    indices = est["indices"] if p.usar_estacionalidad else nucleo.INDICES_NEUTROS
    return nucleo.demanda_relativa(h, fecha_referencia, indices, p)


def tendencia(db: Session, tela_id: int, fecha_referencia: date | None = None) -> dict:
    fecha_referencia = fecha_referencia or date.today()
    return nucleo.tendencia(
        historial(db, tela_id, fecha_referencia),
        fecha_referencia,
        parametros_modelo(),
        ultima_percepcion(db, tela_id, fecha_referencia),
    )
