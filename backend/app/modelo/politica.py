"""Política de reposición: une minería + motor difuso y calcula cuánto pedir.

Pedido hecho hoy = lo que falta para que la posición de inventario
(stock + en tránsito) cubra:
  1) la demanda proyectada del horizonte (plazo del proveedor + días hasta el
     siguiente pedido), con el índice estacional de cada mes del horizonte, y
  2) un margen de R* × H días a la llegada, donde R* sale del motor Mamdani.
"""
import math
from datetime import date, timedelta

from app.modelo import difuso
from app.modelo import mineria as mn
from app.modelo.parametros import ParametrosModelo


def consumo_diario(h: mn.HistorialVentas, fecha_referencia: date, ventana: int) -> float:
    return h.total(fecha_referencia - timedelta(days=ventana), fecha_referencia) / ventana


def _indice_ventana(indices: dict, fecha_referencia: date, dias: int) -> float:
    """Índice estacional promedio de los días con los que se calculó el consumo
    (la ventana que termina en la fecha de referencia)."""
    if dias <= 0:
        return float(indices.get(fecha_referencia.month, 1.0)) or 1.0
    vals = [float(indices.get((fecha_referencia - timedelta(days=d)).month, 1.0)) for d in range(dias)]
    return (sum(vals) / len(vals)) or 1.0


def _factor(indices: dict, fecha: date, base: float) -> float:
    """Reescala el consumo de la ventana al mes de `fecha`: índice del mes / índice de la ventana."""
    return float(indices.get(fecha.month, 1.0)) / base


def demanda_proyectada(consumo: float, fecha_referencia: date, dias: int, indices: dict,
                       ventana_consumo_dias: int = 0) -> float:
    """Suma día a día del consumo actual reescalado por el índice estacional
    del mes de cada día (con índices neutros = consumo × días). El consumo es el
    promedio de la ventana, así que se desestacionaliza con el índice promedio de
    esa ventana (no con el del mes de referencia)."""
    base = _indice_ventana(indices, fecha_referencia, ventana_consumo_dias)
    return sum(consumo * _factor(indices, fecha_referencia + timedelta(days=d), base)
               for d in range(1, dias + 1))


def recomendar(
    h: mn.HistorialVentas,
    fecha_referencia: date,
    stock: float | None,
    en_transito: float,
    plazo_dias: int | None,
    m_por_rollo: float,
    variables: dict,
    reglas: list[dict],
    p: ParametrosModelo = ParametrosModelo(),
    percepcion: int | None = None,
    demanda_ratio_forzada: float | None = None,
    tendencia_score_forzado: float | None = None,
    lote_minimo: float = 0.0,
    segmentador=None,
    historial_estacional=None,
) -> dict:
    """Recomendación completa para una tela (o tela × color) en una fecha.
    `demanda_ratio_forzada` y `tendencia_score_forzado` son para la pantalla de
    simulación (sliders). `lote_minimo`: pedido mínimo al proveedor en metros
    (si hay que pedir, se pide al menos eso)."""
    plazo = int(plazo_dias) if plazo_dias else p.plazo_entrega_defecto_dias
    horizonte = plazo + p.dias_hasta_siguiente_pedido

    if historial_estacional is not None:
        # Minería de datos: estacionalidad de la venta total de la empresa (todas las telas)
        est = mn.indice_estacional(historial_estacional, fecha_referencia, p.meses_minimos_estacionalidad_agregada)
    else:
        est = mn.indice_estacional(h, fecha_referencia, p.meses_minimos_estacionalidad)
    indices = est["indices"] if p.usar_estacionalidad else dict(mn.INDICES_NEUTROS)
    info_demanda = mn.demanda_relativa(h, fecha_referencia, indices, p)
    info_tendencia = mn.tendencia(h, fecha_referencia, p, percepcion)

    base = {
        "stock_actual_metros": stock,
        "en_transito_metros": en_transito,
        "plazo_entrega_dias": plazo,
        "ciclo_pedido_semanas": p.ciclo_pedido_semanas,
        "ventana_consumo_dias": p.ventana_consumo_dias,
        "horizonte_pedido_dias": horizonte,
        "margen_h_dias": p.margen_h_dias,
        "indice_estacional_estimado": est["estimado"] and p.usar_estacionalidad,
        "meses_historial_completos": est["meses_completos"],
        "demanda_relativa": info_demanda,
        "tendencia": info_tendencia,
    }
    vacio = {"grados_cobertura": {}, "grados_demanda": {}, "grados_tendencia": {},
             "reglas_activadas": [], "pct_reposicion": None, "metros_sugeridos": None,
             "rollos_sugeridos": None, "no_concluyente": True, "consumo_diario_promedio": None,
             "cobertura_dias": None, "cobertura_dias_raw": None, "consumo_estimado": False,
             "demanda_proyectada_horizonte": None}

    if stock is None:
        return {**base, **vacio, "motivo": "No hay un registro de inventario cargado para esta tela"}

    posicion = float(stock) + float(en_transito or 0)
    consumo = consumo_diario(h, fecha_referencia, p.ventana_consumo_dias)
    consumo_estimado = False
    if consumo <= 0 and info_demanda.get("esperado"):
        # Sin ventas recientes: suele ser una tela agotada (la venta perdida no
        # se registra). Se usa el consumo esperado según historial y estación.
        consumo = float(info_demanda["esperado"]) / p.ventana_reciente_dias
        consumo_estimado = True

    ciclo, factor_ciclo = None, 1.0
    if segmentador is not None and consumo > 0 and not consumo_estimado:
        # Minería de datos: el grupo de ciclo de vida del color corrige el pronóstico.
        ciclo, factor_ciclo = segmentador.factor(h, fecha_referencia)
        consumo *= factor_ciclo
    base.update({"ciclo_vida": ciclo, "factor_ciclo_vida": factor_ciclo})

    if consumo > 0:
        demanda_h = demanda_proyectada(consumo, fecha_referencia, horizonte, indices, p.ventana_consumo_dias)
        consumo_llegada = consumo * _factor(indices, fecha_referencia + timedelta(days=horizonte),
                                            _indice_ventana(indices, fecha_referencia, p.ventana_consumo_dias))
        if consumo_llegada <= 0:
            consumo_llegada = consumo
        cobertura = (posicion - demanda_h) / consumo_llegada
    else:
        demanda_h, consumo_llegada = 0.0, 0.0
        cobertura = float("inf") if posicion > 0 else 0.0

    base.update({
        "consumo_diario_promedio": round(consumo, 3),
        "consumo_estimado": consumo_estimado,
        "cobertura_dias_raw": cobertura,
        "cobertura_dias": round(cobertura, 1) if cobertura != float("inf") else None,
        "cobertura_posicion_dias": (posicion / consumo) if consumo > 0 else None,
        "posicion_inventario": posicion,
        "demanda_proyectada_horizonte": round(demanda_h, 1),
    })

    ratio = demanda_ratio_forzada if demanda_ratio_forzada is not None else info_demanda.get("ratio")
    if ratio is None:
        return {**vacio, **base, "motivo": info_demanda.get("motivo", "Sin historial de ventas")}
    score = tendencia_score_forzado if tendencia_score_forzado is not None else info_tendencia["score"]

    motor = difuso.inferir(variables, reglas, cobertura, ratio, score)
    pct = motor["pct_reposicion"]
    if p.pct_reposicion_fijo is not None:
        pct = float(p.pct_reposicion_fijo)  # ablación: sin lógica difusa
    if pct is None:
        return {**base, **motor, "metros_sugeridos": None, "rollos_sugeridos": None,
                "motivo": "Ninguna regla del motor se activó con estos valores"}

    margen_dias = p.margen_h_dias
    if p.margen_z_variabilidad is not None and consumo > 0:
        diarias = h.diarias(fecha_referencia, p.ventana_variabilidad_dias)
        media = float(diarias.mean())
        if media > 0:
            sigma = float(diarias.std(ddof=1))
            # H fijo actúa como piso: con venta muy estable el margen no cae a cero
            # y el motor difuso sigue teniendo efecto.
            margen_dias = max(p.margen_h_dias, p.margen_z_variabilidad * sigma * math.sqrt(horizonte) / media)
    base["margen_h_dias"] = round(margen_dias, 1)
    objetivo = demanda_h + (pct / 100.0) * margen_dias * consumo_llegada
    metros = max(0.0, objetivo - posicion)
    motivo = None
    if p.no_pedir_si_cae and metros > 0 and cobertura >= 7:
        cae = (ratio < mn.UMBRAL_DEMANDA_BAJA) or (score < -mn.UMBRAL_TENDENCIA)
        if cae:
            metros, motivo = 0.0, "No se pide: la demanda está por debajo de lo normal o la venta va bajando"
    if 0 < metros < lote_minimo:
        # Pedido mínimo: si lo que falta es menos que el lote y el color no está
        # en riesgo de agotarse, conviene esperar al siguiente ciclo (pedir el lote
        # completo ahora solo llenaría el almacén). Si está en riesgo, se pide el lote.
        if cobertura < 7:
            dias_lote = lote_minimo / consumo if consumo > 0 else float("inf")
            if p.cobertura_maxima_lote_dias is not None and dias_lote > p.cobertura_maxima_lote_dias:
                metros, motivo = 0.0, (f"Baja rotación: el pedido mínimo ({lote_minimo:,.0f} m) cubre {dias_lote:,.0f} "
                                       "días de venta. Revisar si se descontinúa o se pide con la siguiente tanda")
            else:
                metros = float(lote_minimo)
        else:
            metros, motivo = 0.0, "Se espera: falta menos que el pedido mínimo y el color no está en riesgo"
    rollos = math.ceil(metros / m_por_rollo) if metros > 0 else 0
    return {**base, **motor, "margen_h_dias": round(margen_dias, 1), "pct_reposicion": pct, "no_concluyente": False,
            "metros_sugeridos": round(metros, 1), "rollos_sugeridos": rollos, "motivo": motivo}
