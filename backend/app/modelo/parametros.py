"""Parámetros del modelo que se calibran con los datos de cada empresa."""
from dataclasses import dataclass, replace


@dataclass(frozen=True)
class ParametrosModelo:
    # Valores por defecto = calibración con los datos de la empresa
    # (dic-2025 a may-2026; ver evaluacion/calibrar.py).
    # W: ventana para estimar el consumo diario (días).
    ventana_consumo_dias: int = 60
    # H: días de stock que se busca dejar a la llegada del pedido con R* = 100 %
    # (si se usa el margen por variabilidad, H es el mínimo).
    margen_h_dias: float = 10.0
    # Se revisa cada semana y se pide cada `ciclo_pedido_semanas` semanas.
    ciclo_pedido_semanas: int = 3
    # Ventanas para demanda relativa y tendencia (días).
    ventana_reciente_dias: int = 30
    ventana_previa_dias: int = 30
    # Peso de la variación de ventas en la tendencia cuando SÍ hay percepción
    # del planificador. Sin percepción registrada se usa solo la variación.
    peso_variacion_tendencia: float = 0.6
    # Meses completos mínimos para estimar el índice estacional. Con menos,
    # un "índice" mezcla estacionalidad con tendencia y ruido: se usa 1.0.
    # Con los datos de la empresa, 12 meses llevaron a sobrepronosticar (WAPE >
    # 100 %): el único año de historial mezclaba estacionalidad con un cambio de
    # nivel. Se exige 24 meses.
    meses_minimos_estacionalidad: int = 24
    # Proyectar el consumo del horizonte con el índice estacional.
    usar_estacionalidad: bool = True
    # Plazo de entrega por defecto si la tela no tiene proveedor registrado.
    plazo_entrega_defecto_dias: int = 60
    # Margen H según la variabilidad de la venta (opcional). Si se fija z, el
    # margen con R* = 100 % deja de ser H días fijos y pasa a ser el stock de
    # seguridad estadístico z·σ·√(horizonte) expresado en días de consumo; el
    # motor difuso decide qué fracción de ese stock de seguridad mantener.
    margen_z_variabilidad: float | None = 1.65
    ventana_variabilidad_dias: int = 90
    # Regla de negocio validada por la experta: si la demanda está por debajo de
    # lo normal o la venta va bajando, y la tela no está en riesgo de agotarse
    # (cobertura a la llegada >= 7 días), no se pide.
    no_pedir_si_cae: bool = False
    # Ablación: si se fija, se ignora el motor difuso y se usa este R* (%).
    pct_reposicion_fijo: float | None = None
    # Colores de baja rotación: si el pedido mínimo cubre más de estos días de venta,
    # no se repone automáticamente y se deja a decisión de la jefa (None = desactivado).
    cobertura_maxima_lote_dias: float | None = None
    # Índice estacional con la venta TOTAL de la empresa (más estable que la de un color):
    # basta un año completo porque se promedian todas las telas.
    meses_minimos_estacionalidad_agregada: int = 12

    @property
    def dias_hasta_siguiente_pedido(self) -> int:
        """Revisión periódica: un pedido de hoy debe cubrir hasta que llegue el
        SIGUIENTE pedido, que se hace dentro de un ciclo completo (L + R).
        Antes se usaba (ciclo − 1)·7 = 14 días, una semana menos de lo necesario."""
        return self.ciclo_pedido_semanas * 7

    def con(self, **cambios) -> "ParametrosModelo":
        return replace(self, **cambios)
