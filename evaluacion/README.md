# Evaluación del modelo (backtesting)

Este paquete evalúa el modelo **como modelo**, sin levantar el sistema web. Usa
exactamente el mismo código que el sistema (`backend/app/modelo/`), así que lo que
reportes en el paper es lo mismo que corre en la aplicación.

## 1. Instalación (una sola vez)

Necesitas Python 3.10 o superior. Desde la carpeta `evaluacion/`:

```
pip install -r requirements.txt
```

## 2. Primera prueba con datos ficticios

```
python generar_datos_demo.py
python backtest.py
```

Esto crea `datos_demo/` (15 telas **inventadas**) y `resultados/`. Sirve solo para
comprobar que todo funciona. **No uses estas cifras en el paper.**

## 3. Datos reales de la empresa (paso a paso)

Antes de empezar, copia la carpeta `datos_externos/` (te la paso aparte, es confidencial)
dentro de `evaluacion/`. Tiene lo que no está en el ERP: las facturas de importación
(fechas de salida de China, llegada al Callao y al almacén, metros y precio por metro) y
las hojas de pedido manuales pasadas a tabla.

```
python preparar_datos_empresa.py "C:\ruta\textile1_mon_sin_padron_20261106_070007.sql"
python calibrar.py config_calibracion.json
python backtest.py config_empresa.json
python evaluar_costos.py
python plazos_importacion.py
```

1. `preparar_datos_empresa.py` lee el backup del ERP (menos de un minuto) y crea
   `datos_empresa/`: catálogo por tela × color (con plazo, pedido mínimo, costo y precio por
   metro), ventas diarias, venta total de la empresa desde nov-2024 (para la
   estacionalidad), stock de los almacenes 05 y 08, llegadas de tela y
   `reporte_limpieza.md`, que explica cada decisión con cifras.
2. `calibrar.py` elige W (ventana de consumo) y z (margen por variabilidad) en el periodo
   de **calibración** (jun a nov-2025). Hoy elige W = 90 y z = 2.33. Si cambian, cópialos
   en `config_empresa.json` y en `backend/app/core/config.py`.
3. `backtest.py config_empresa.json` evalúa en el periodo de **prueba** (dic-2025 a
   nov-2026), que el modelo no vio al calibrarse. La política principal es
   `difuso_experta_estacional`.
4. `evaluar_costos.py` pasa los resultados a soles: costo de mantener inventario + margen
   perdido por quiebre, con tasas de 15 %, 25 % y 35 % anual. Escribe
   `resultados_empresa/evaluacion_costos.xlsx` y `resumen_costos.md`.
5. `plazos_importacion.py` mide el plazo real pedido → almacén y dibuja
   `figuras/plazos_pedido.png`.

Los datos de la empresa son confidenciales: `datos_empresa/`, `datos_externos/` y
`resultados_*/` están en `.gitignore`, no los suban a GitHub.

## 3b. Correr con otros datos

1. Crea una carpeta, por ejemplo `datos_empresa/`, con estos archivos (Excel o CSV):

| Archivo | Columnas | Obligatorio |
|---|---|---|
| `catalogo` | `codigo_tela`, `nombre`, `metros_por_rollo`, `plazo_dias` | Sí |
| `ventas` | `codigo_tela`, `fecha`, `metros` (una fila por venta o por día) | Sí |
| `inventario_inicial` | `codigo_tela`, `fecha_corte`, `stock_metros` (`en_transito_metros` es opcional) | Sí |
| `compras` | `codigo_tela`, `fecha_pedido`, `fecha_llegada`, `metros` | No, pero es muy recomendable |

   - La `fecha_corte` del inventario debe ser **igual o anterior** al inicio de la prueba.
     Si es anterior, el script avanza el stock con las ventas y compras de esos días.
   - Con `compras` el script hace dos cosas: compara el modelo con lo que la empresa
     **realmente pidió**, y sabe qué pedidos ya estaban en camino al iniciar la prueba.
   - Las fechas pueden estar en formato `2026-08-01` o como fecha de Excel.

2. En `config_evaluacion.json` cambia:
   - `"carpeta_datos": "datos_empresa"`
   - `"inicio_prueba"` y `"fin_prueba"`: el periodo que el modelo "no ha visto".
     Todo lo anterior al inicio es historial.
   - `"base_reglas_principal"`: `"actual"` (12 reglas) o `"extendida"` (27 reglas).

3. Corre `python backtest.py`. Tarda segundos.

## 4. Qué hace el backtesting

Para cada tela y cada política, simula el inventario **día por día**:

- Cada 3 semanas, la política decide cuánto pedir usando **solo las ventas hasta el
  día anterior**. No hay fuga de información: se comprueba en `backend/tests`.
- El pedido llega después del plazo real del proveedor y se compra en rollos enteros.
- La venta real de cada día se atiende con el stock disponible. Lo que falta cuenta
  como venta perdida (quiebre).
- Las métricas se miden desde `inicio + plazo` de cada tela. Antes de esa fecha el
  stock depende solo de lo que ya estaba pedido, y es igual para todas las políticas.

Políticas que se comparan:

| Nombre | Qué es | Pregunta que responde |
|---|---|---|
| `difuso_actual` | Modelo con la base de 12 reglas | Resultado del modelo |
| `difuso_extendida` | Modelo con 27 reglas (demanda Baja, tendencia Descendente, salida Nula) | ¿Conviene ampliar la base de reglas? |
| `ablacion_R_fijo_50` | El mismo modelo sin lógica difusa (R* = 50 % siempre) | **¿Qué aporta la lógica difusa?** |
| `sin_estacionalidad` | Modelo sin índice estacional | ¿Qué aporta la minería de datos? |
| `RS_clasica` | Política clásica (R,S) con stock de seguridad (z = 1,65) | ¿Es mejor que el método de libro? |
| `empresa_real` | Las compras que hizo la empresa | ¿Es mejor que el criterio actual? |

Además, el script corre una **curva de R\* fijo** (0, 25, 50, 75 y 100 %) y un
análisis de **sensibilidad** (margen H, ventana W y error en el plazo).

## 5. Resultados

En la carpeta `resultados/` encontrarás:

- `resumen.md`: las cifras clave y el veredicto de la ablación, ya redactados.
- `resultados_evaluacion.xlsx`, con estas hojas:
  - Resumen: una fila por política.
  - Por tela.
  - Estadistica: Wilcoxon pareado por tela con corrección de Holm, y Friedman.
  - Curva R fijo.
  - Sensibilidad.
  - Decisiones: cada pedido simulado con R\*, las reglas activadas y las entradas.
  - Supuestos y avisos.
- `figuras/`: PNG a 300 dpi.
  - `frontera_servicio_inventario.png`: **la figura principal**.
  - `metricas_por_politica.png`.
  - `sensibilidad.png`.
  - `distribucion_R.png`.
  - `trayectoria_ejemplo.png`.

### Cómo leer la figura de frontera

Cada punto es una política. Arriba significa más servicio y a la izquierda, menos
inventario. La línea gris muestra el mismo modelo con R\* fijo.

- Si el punto del modelo difuso queda **por encima de la línea gris**, la lógica
  difusa aporta: con el mismo inventario, atiende más venta.
- Si queda **debajo o sobre la línea**, un número fijo bien elegido rinde igual. En ese
  caso hay que revisar las reglas, los conjuntos o el margen H (hoy, con H = 10, el
  motor solo mueve el pedido unos 7 días de consumo).

`resumen.md` hace esta comparación automáticamente, interpolando la curva.

## 6. Cómo presentarlo a nivel de modelo (paper o sustentación)

**Diseño experimental** (sección de método):

- Datos: N telas, historial de AAAA-MM a AAAA-MM, prueba de AAAA-MM a AAAA-MM.
- Validación temporal (*rolling origin*): las decisiones se toman con información
  disponible a la fecha y se simula el inventario día a día.
- Comparadores: compras reales de la empresa, política (R,S), y las ablaciones sin
  lógica difusa y sin estacionalidad.
- Métricas:
  - nivel de servicio (*fill rate*);
  - días con quiebre;
  - inventario promedio;
  - días en sobrestock (más de 40 días de cobertura, según la jefa de planificación);
  - WAPE del pronóstico de demanda del horizonte. El WAPE mide el **pronóstico**, no el
    pedido: el modelo recomienda pedidos.
- Estadística: Wilcoxon pareado por tela con corrección de Holm, y Friedman entre
  políticas.

**Resultados**: la tabla de `resumen.md`, la figura de frontera y la de sensibilidad.

**Limitaciones que deben declarar** (las verá cualquier revisor):

1. **Demanda censurada.** Se usa la venta registrada como demanda. Si hubo quiebres
   reales, la demanda verdadera fue mayor.
2. **Historial corto.** Con menos de 12 meses, el índice estacional queda neutro y
   `sin_estacionalidad` da lo mismo que el modelo. El script lo avisa.
3. **Ventana de evaluación corta.** Con plazos de 50 a 70 días y unos 4 meses de prueba,
   solo se evalúan unas 8 semanas por tela. El script avisa si la mediana baja de 45
   días.
4. **Reglas sin validar.** La percepción del planificador no se usa en el backtesting
   (no hay registros históricos), y las reglas siguen siendo un borrador hasta que la
   jefa de planificación las valide.

**Lo más útil que pueden conseguir**: más historial de ventas y las compras reales
(fecha de pedido, fecha de llegada y metros). Si el sistema de la empresa guarda dos
años o más, exporten todo. Así pueden adelantar el inicio de la prueba, evaluar más
meses y estimar la estacionalidad de verdad.

## 7. Validación con la jefa de planificación

1. La jefa responde el cuestionario de validación (documento aparte). Tiene cuatro partes: plazos, reglas, 20 casos y preguntas abiertas.
2. Copia sus respuestas de la Parte C en `validacion_experta/validacion_experta.xlsx`, hoja **Respuestas jefa**: metros (0 si no pide) y colchón (Bajo, Medio o Alto). **No le muestres** la hoja "Clave del modelo": ahí está lo que recomendó el modelo.
3. Corre `py evaluar_validacion.py`. Calcula:
   - % de acuerdo en el colchón, con kappa de Cohen.
   - % de acuerdo en pedir o no pedir.
   - % de casos con metros a menos de ±25 % de la jefa.
   - Correlación de Spearman y error absoluto medio en metros.
4. Con los plazos de la Parte A, actualiza la columna `plazo_dias` de `datos_empresa/catalogo.xlsx`. Luego vuelve a correr `calibrar.py` y `backtest.py`.


## 8. Minería de datos: ciclo de vida de los colores

La política `difuso_experta_ciclo` agrega una etapa de minería de datos antes del motor difuso:

1. **Rasgos.** Para cada color se calculan tres rasgos con su historial: tendencia, nivel frente a su pico de venta e irregularidad.
2. **Grupos.** K-Means agrupa los colores en cuatro grupos: en crecimiento, estable, en declive e intermitente.
3. **Factor de pronóstico.** Para cada grupo se aprende cuánto vende de verdad en los 90 días siguientes, comparado con su promedio reciente.

La segmentación se entrena solo con datos hasta el corte de `config_empresa.json` (`"segmentacion"`), anterior a la prueba. En `resultados_empresa/` quedan:
- la hoja **Ciclo de vida** del Excel, con los centroides, el factor de cada grupo y la silueta para k = 3, 4 y 5;
- el archivo `segmentacion_ciclo_vida.json`.

## 9. Estacionalidad con la venta total de la empresa

Con 9 meses de venta por color no se puede estimar estacionalidad color por color (se
necesitan 2 años). Pero la venta **total** de la empresa existe desde nov-2024: es mucho
más estable y basta un año. El sufijo `_estacional` en el nombre de una política hace que
el modelo use ese índice. Además se corrigió el reescalado: el consumo es el promedio de
los últimos W días, así que se desestacionaliza con el índice promedio de esa ventana, no
con el del mes de la decisión.

## 10. Variantes probadas y descartadas

- `_ciclo` (K-Means de ciclo de vida): con W = 90 y estacionalidad, sube el inventario sin
  mejorar el servicio.
- `_rotacion` (no reponer un color si el pedido mínimo cubre más de 180 días de venta):
  baja el inventario 7 %, pero el servicio cae de 94,0 % a 91,7 % y el costo total sube.

Se dejan en el código y en los resultados para mostrar que se probaron.
