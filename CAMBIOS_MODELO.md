# Cambios al modelo (26-nov-2026)

Resumen para Adrian: qué se cambió, por qué y qué hay que probar en el sistema.

## Estructura

- **Nuevo `backend/app/modelo/`**: toda la lógica del modelo, sin base de datos.
  - `difuso.py`: el motor Mamdani.
  - `mineria.py`: índice estacional, demanda relativa y tendencia.
  - `politica.py`: cobertura y cantidad a pedir.
  - `config_difusa.py`: las bases de reglas.
  - `parametros.py`: los parámetros del modelo.
- **`services/motor_difuso.py`, `services/mineria.py` y `services/recomendacion.py`**
  ahora solo leen de la base de datos y llaman a `app/modelo`. Las firmas públicas y
  las claves de respuesta de la API no cambian.
- **Nuevo `evaluacion/`**: backtesting offline que usa el mismo núcleo. Ver su README.
- **Nuevo `backend/tests/test_modelo.py`**: 10 pruebas del núcleo. Se corren con
  `python -m pytest tests -q`.

## Correcciones

1. **Fuga de información.** El índice estacional, la demanda relativa y la tendencia
   usaban todas las ventas, incluidas las posteriores a la fecha de referencia. Ahora
   solo usan ventas con fecha menor o igual a esa fecha. El inventario también se toma
   con `fecha_corte <= fecha_referencia`.
2. **Índice estacional.** Antes se calculaba con el promedio por transacción; ahora se
   calcula con totales mensuales. Además exige 12 meses completos; con menos, queda
   neutro (1.0).
3. **Proyección estacional del horizonte.** La demanda de los 64 a 84 días del horizonte
   (plazo más 14 días) se proyecta con el índice estacional de cada mes. Con índices
   neutros, el resultado es idéntico a la fórmula anterior (lo verifica una prueba).
4. **Tendencia.** Si no hay percepción del planificador registrada, se usa solo la
   variación de ventas. Antes se asumía 3 (neutro), lo que reducía la señal un 40 %.
   Se agregó la categoría "Descendente".
5. **Base de reglas extendida** (opcional): agrega demanda Baja, tendencia Descendente y
   salida Nula, con 13 conjuntos y 27 reglas. Se carga con
   `python -m app.seed_difuso extendida`. Por defecto sigue la base actual de 12 reglas.
   Elijan una según los resultados del backtesting.
6. **Anonimato.** Se quitó el nombre de la empresa de `seed_difuso.py`. Todavía aparece
   en `frontend/src/components/Layout.jsx` y en `frontend/src/pages/Login.jsx`; no
   muestren esas pantallas en el paper (es revisión doble ciego).
7. **K-Means.** Sigue en el sistema como dato informativo, pero se documenta que **no**
   es una entrada del motor. No lo presenten como parte del modelo.

## Configuración nueva (`core/config.py` y variables de entorno)

- `MODELO_MESES_MINIMOS_ESTACIONALIDAD` (por defecto 12)
- `MODELO_USAR_ESTACIONALIDAD` (por defecto true)

## Pendiente de probar en el sistema

Los servicios no se pudieron ejecutar contra PostgreSQL en este entorno. Se probaron
con una base de datos simulada, y la cantidad recomendada coincide con la fórmula
original. Antes de desplegar:

1. Levanten la app con docker-compose.
2. Corran `python -m app.seed_difuso`.
3. Abran las pantallas de Recomendación, Simulación, Dashboard y Minería con datos
   reales, y comprueben que todo carga sin errores.

## Segunda ronda (26-nov-2026, con los datos reales de la empresa)

1. **Horizonte del pedido corregido.** Ahora es plazo + 21 días (un ciclo completo
   de 3 semanas). Antes se usaba plazo + 14, una semana menos de lo que hay que cubrir
   en una política de revisión periódica: el pedido de hoy debe durar hasta que llegue
   el siguiente.
2. **Margen por variabilidad (opcional, activo por defecto con z = 1.0).** El margen de
   seguridad con R* = 100 % ya no son H días fijos, sino z·σ·√(horizonte), expresado
   en días de consumo; H = 10 días queda como mínimo. El motor difuso decide qué
   fracción de ese margen mantener. Con ventas tan irregulares (pedidos mayoristas de
   más de 5 000 m), un margen fijo de 10 días era muy poco.
3. **Estacionalidad: ahora exige 24 meses.** Con 12 meses, el índice estacional
   confundía el pico de oct-dic 2025 con estacionalidad y el modelo pedía casi el triple
   (WAPE > 100 %).
4. **Valores calibrados:** W = 60 días y z = 1.0, en `config.py` (variable de entorno
   `MODELO_MARGEN_Z_VARIABILIDAD`) y en `app/modelo/parametros.py`.
5. **Evaluación:**
   - `preparar_datos_empresa.py` construye el dataset desde el backup.
   - `calibrar.py` elige los parámetros en un periodo separado del de prueba.
   - Métrica nueva de sesgo del pronóstico (MFB).
   - Opción de inventario inicial común para todas las políticas.

## Tercera ronda (26-nov-2026, con las indicaciones de la empresa)

- **Ventas:** tickets (TK) y proformas o notas de venta (GV), menos las devoluciones (DV).
  Para dic-2024 a feb-2025, antes de que existieran las GV, se usan facturas y boletas.
- **Stock real:** el de los almacenes 05 (Principal) y 08 (Jorge Cuba), al cierre de cada mes.
- **Llegadas reales:** ingresos por importación (CI) y compras locales (CL) a esos almacenes.
  Con esto se compara el modelo con las compras reales de la empresa.
- **Recalibración:** con estos datos, `calibrar.py` eligió W = 60 y z = 1.65. Es el valor
  por defecto en `config.py` y en `parametros.py`.

## Cuarta ronda (26-nov-2026): modelo por tela × color, con la validación experta

- **Nivel de decisión: tela × color.** La jefa de planificación decide por color, y los
  códigos de lote del ERP traen el color desde mar-2025.
  - 244 combinaciones tela × color de 26 telas (62 % de los metros vendidos).
  - La venta sin color (19 %) se reparte según la mezcla de colores del mes.
- **Plazos:** 105 días en telas de color entero y 120 en estampadas.
- **Exceso:** desde 60 días de venta.
- **Bases de reglas validadas:** `experta_lisa` (regla 5 con colchón Medio) y
  `experta_estampada` (regla 5 con colchón Bajo). La experta coincidió con 11 de 12 reglas.
- **Regla de negocio `no_pedir_si_cae`:** si la demanda está por debajo de lo normal o la
  venta va bajando, no se pide, salvo que el color esté en riesgo.
- **Pedido mínimo por color:**
  - Se usa el tamaño registrado en el ERP: 8 500 m en perla y negro, 2 500 m en otros
    colores, 3 500 m por diseño.
  - Lo declarado por la experta (20 000 / 8 000 / 30 000 m) va como escenario.
  - Si falta menos que el lote y el color no está en riesgo, se espera al siguiente ciclo.
- **Nueva política de comparación:** "regla declarada por la experta" (lote fijo cuando el
  color se agota).
- **Telas descontinuadas fuera de la evaluación:** LOOK CHANEL D1, PARIS SATINADO y JACQUARD.
- **Periodos:** calibración de jun a nov-2025; prueba de dic-2025 a nov-2026.

## Quinta ronda (27-nov-2026): minería de datos, ciclo de vida de cada color

- **Nuevo `app/modelo/ciclo_vida.py`:** K-Means (implementado con numpy) que agrupa los
  colores por su ciclo de vida.
  - **Rasgos:** tendencia de 60 días, nivel frente a su pico de venta e irregularidad
    semanal.
  - **Grupos:** en crecimiento, estable, en declive, intermitente.
  - **Factor de pronóstico por grupo:** se aprende con la venta real de los 90 días
    siguientes, solo con datos hasta el 30-nov-2025, para que no haya fuga hacia la prueba.
- No se usa la "edad" del color: el código con color existe recién desde mar-2025, así que
  en 2025 todos los colores parecerían nuevos.
- **Integración:** `politica.recomendar(..., segmentador=...)` corrige el consumo según el
  grupo del color. En el backtest es la política `difuso_experta_ciclo`, y la segmentación
  se guarda en `resultados_empresa/segmentacion_ciclo_vida.json`.
- **Pendiente para el sistema del próximo ciclo:** cargar ese archivo desde los servicios.

## Sexta ronda (27-nov-2026): plazos reales, costos y estacionalidad de la empresa

- **Datos nuevos** (`evaluacion/datos_externos/`, confidencial):
  - 36 envíos de China con fechas de salida, llegada al Callao y al almacén.
  - Detalle de 21 facturas: metros, precio por metro y flete.
  - Hojas de pedido manuales pasadas a tabla, 10 de ellas emparejadas con su factura.
- **Plazo medido:** mediana de 130 días del pedido al almacén (rango 98-196). Producción
  en China 47-150 días, mar 24-50, aduana y traslado 10-28. El modelo pasa de 105 / 120
  días (declarados) a 125 / 130 días (medidos). Lo declarado queda en
  `plazo_declarado_dias`.
- **Pedido mínimo por color confirmado** con las hojas: negro ~10 000 m, perla ~8 000 m y
  otros colores ~2 500 m (mediana). Coincide con lo que el modelo había sacado del ERP.
- **Costo y precio por metro** en el catálogo:
  - Costo = (FOB/CFR + flete) × 1,06 × S/ 3,40. Precio = venta sin IGV del ERP.
  - Margen bruto de alrededor de 36 %.
- **Nuevo `evaluar_costos.py`:** costo de mantener + margen perdido, tasa de equilibrio y
  Wilcoxon-Holm por color.
- **Recalibración con los plazos medidos:** W = 90, z = 2.33.
- **Estacionalidad con la venta total de la empresa** (desde nov-2024) y corrección del
  reescalado estacional (índice promedio de la ventana de consumo).
  - Inventario: −19 % frente al mismo modelo sin estacionalidad.
  - Sesgo del pronóstico (MFB): de 1,50 a 1,30.
  - Servicio: 94,0 %.
- **Nueva política principal:** `difuso_experta_estacional` (clave `politica_principal` en
  el config).
- **Regla de baja rotación** (`cobertura_maxima_lote_dias`): probada y descartada. Queda
  desactivada por defecto.
