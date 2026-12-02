"""Minería de datos sobre el historial de ventas (lógica pura).

Regla de oro contra la fuga de información: TODAS las funciones reciben una
fecha de referencia y solo usan ventas con fecha <= fecha_referencia. Así un
backtesting en una fecha pasada ve exactamente lo que el planificador habría
visto ese día.
"""
from calendar import monthrange
from datetime import date, timedelta

import numpy as np

from app.modelo.parametros import ParametrosModelo

UMBRAL_DEMANDA_BAJA = 0.85
UMBRAL_DEMANDA_ALTA = 1.3
UMBRAL_TENDENCIA = 0.15
INDICES_NEUTROS = {m: 1.0 for m in range(1, 13)}
INDICE_MINIMO = 0.1


class HistorialVentas:
    """Ventas de UNA tela, ordenadas, con sumas acumuladas para consultar
    totales por rango en tiempo constante."""

    def __init__(self, ventas):
        pares = sorted((f, float(m)) for f, m in ventas)
        self.fechas = np.array([f.toordinal() for f, _ in pares], dtype=np.int64)
        self.metros = np.array([m for _, m in pares], dtype=float)
        self._acum = np.concatenate([[0.0], np.cumsum(self.metros)])

    def __len__(self):
        return len(self.fechas)

    def _acumulado_hasta(self, fecha: date) -> float:
        """Suma de ventas con fecha <= `fecha`."""
        return float(self._acum[np.searchsorted(self.fechas, fecha.toordinal(), side="right")])

    def total(self, desde_excl: date, hasta_incl: date) -> float:
        """Metros vendidos en el intervalo (desde_excl, hasta_incl]."""
        if hasta_incl <= desde_excl:
            return 0.0
        return self._acumulado_hasta(hasta_incl) - self._acumulado_hasta(desde_excl)

    def diarias(self, fecha_referencia: date, dias: int) -> np.ndarray:
        """Venta de cada uno de los últimos `dias` días hasta la fecha (incluye ceros)."""
        return np.array([self.total(fecha_referencia - timedelta(days=i + 1), fecha_referencia - timedelta(days=i))
                         for i in range(dias)])

    def primera_fecha(self, fecha_referencia: date) -> date | None:
        if len(self) == 0 or self.fechas[0] > fecha_referencia.toordinal():
            return None
        return date.fromordinal(int(self.fechas[0]))

    def hay_ventas_hasta(self, fecha_referencia: date) -> bool:
        return self.primera_fecha(fecha_referencia) is not None


def _fin_de_mes(anio: int, mes: int) -> date:
    return date(anio, mes, monthrange(anio, mes)[1])


def indice_estacional(h: HistorialVentas, fecha_referencia: date, meses_minimos: int = 12) -> dict:
    """Índice estacional por mes (1.0 = mes promedio) a partir de TOTALES
    mensuales (no del promedio por transacción, que se sesga si un mes tiene
    muchas ventas pequeñas). Solo cuenta meses completos hasta la fecha de
    referencia. Con menos de `meses_minimos` meses completos devuelve índices
    neutros: con menos de un año no se puede separar estacionalidad de tendencia.
    """
    primera = h.primera_fecha(fecha_referencia)
    if primera is None:
        return {"indices": dict(INDICES_NEUTROS), "meses_completos": 0, "estimado": False}

    totales_por_mes: dict[int, list[float]] = {m: [] for m in range(1, 13)}
    anio, mes = primera.year, primera.month
    meses_completos = 0
    while _fin_de_mes(anio, mes) <= fecha_referencia:
        inicio = date(anio, mes, 1)
        total = h.total(inicio - timedelta(days=1), _fin_de_mes(anio, mes))
        totales_por_mes[mes].append(total)
        meses_completos += 1
        mes += 1
        if mes == 13:
            anio, mes = anio + 1, 1

    todos = [t for lista in totales_por_mes.values() for t in lista]
    promedio = float(np.mean(todos)) if todos else 0.0
    if meses_completos < meses_minimos or promedio <= 0:
        return {"indices": dict(INDICES_NEUTROS), "meses_completos": meses_completos, "estimado": False}

    # Piso de 0.1: un mes sin ventas en el historial no debe proyectar demanda
    # cero (ni producir divisiones por cero al calcular la cobertura).
    indices = {
        m: max(INDICE_MINIMO, round(float(np.mean(v)) / promedio, 3)) if v else 1.0
        for m, v in totales_por_mes.items()
    }
    return {"indices": indices, "meses_completos": meses_completos, "estimado": True}


def promedio_diario_historico(h: HistorialVentas, fecha_referencia: date) -> float | None:
    primera = h.primera_fecha(fecha_referencia)
    if primera is None:
        return None
    dias = (fecha_referencia - primera).days + 1
    return h.total(primera - timedelta(days=1), fecha_referencia) / max(dias, 1)


def demanda_relativa(h: HistorialVentas, fecha_referencia: date, indices: dict, p: ParametrosModelo) -> dict:
    """ratio = ventas de los últimos W días / ventas esperadas en W días
    (promedio diario histórico × W × índice estacional del mes)."""
    promedio = promedio_diario_historico(h, fecha_referencia)
    if promedio is None:
        return {"ratio": None, "categoria": "Normal", "motivo": "Sin historial de ventas"}

    w = p.ventana_reciente_dias
    reciente = h.total(fecha_referencia - timedelta(days=w), fecha_referencia)
    esperado = promedio * w * float(indices.get(fecha_referencia.month, 1.0))
    if esperado <= 0:
        return {"ratio": None, "categoria": "Normal", "motivo": "Demanda esperada no calculable"}

    ratio = round(reciente / esperado, 3)
    if ratio >= UMBRAL_DEMANDA_ALTA:
        categoria = "Alta"
    elif ratio < UMBRAL_DEMANDA_BAJA:
        categoria = "Baja"
    else:
        categoria = "Normal"
    return {"ratio": ratio, "categoria": categoria, "total_reciente": round(reciente, 2), "esperado": round(esperado, 2)}


def tendencia(h: HistorialVentas, fecha_referencia: date, p: ParametrosModelo, percepcion: int | None = None) -> dict:
    """variación = (ventas últimos W días − W días previos) / W días previos,
    acotada a [-1, 1]. Si hay percepción del planificador (1-5), se combina:
    score = peso·variación + (1 − peso)·(percepción − 3)/2. Si NO hay, se usa
    solo la variación (antes se asumía 3 = neutro, lo que reducía la señal un
    40 % sin motivo)."""
    w, wp = p.ventana_reciente_dias, p.ventana_previa_dias
    inicio_reciente = fecha_referencia - timedelta(days=w)
    reciente = h.total(inicio_reciente, fecha_referencia)
    previo = h.total(inicio_reciente - timedelta(days=wp), inicio_reciente) * (w / wp)

    if previo > 0:
        variacion = (reciente - previo) / previo
    elif reciente > 0:
        variacion = 1.0
    else:
        variacion = 0.0
    variacion = max(-1.0, min(1.0, variacion))

    if percepcion is None:
        score = variacion
    else:
        pv = p.peso_variacion_tendencia
        score = pv * variacion + (1 - pv) * (percepcion - 3) / 2

    if score > UMBRAL_TENDENCIA:
        categoria = "Ascendente"
    elif score < -UMBRAL_TENDENCIA:
        categoria = "Descendente"
    else:
        categoria = "Estable"
    return {
        "variacion_ventas": round(variacion, 3),
        "percepcion_planificador": percepcion if percepcion is not None else 3,
        "percepcion_registrada": percepcion is not None,
        "score": round(score, 3),
        "categoria": categoria,
    }
