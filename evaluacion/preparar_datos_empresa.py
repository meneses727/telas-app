"""Prepara el dataset del modelo a partir del backup SQL del ERP de la empresa.

Uso (desde evaluacion/):
    python preparar_datos_empresa.py RUTA\\AL\\BACKUP.sql

Genera en datos_empresa/:
  catalogo.xlsx, ventas.xlsx, inventario_inicial.xlsx, compras.xlsx → entradas del backtest
  ventas_mensuales_por_color.xlsx                       → para tablas y gráficos
  reporte_limpieza.md                                   → qué se hizo y con qué cifras

Privacidad: solo se extraen códigos de artículo, fechas, cantidades y
nombres genéricos de tela. NO se exportan clientes, proveedores, RUC,
precios, personal ni montos (Ley 29733). Aun así, los archivos resultantes
son información comercial confidencial: no los publiquen ni los suban a GitHub.
"""
import re
import sqlite3
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

from mapa_tm import MAPA_TM

AQUI = Path(__file__).resolve().parent
SALIDA = AQUI / "datos_empresa"

# ---- decisiones (se explican en el reporte) ----
# El modelo trabaja por TELA × COLOR, como decide la jefa de planificación
# ("pedimos metros por color por tipo de tela"). El color viene en el código de
# artículo por lote (familia 2 dígitos + calidad 2 + color 3 + mes/año + correlativo)
# desde mar-2025; antes la venta no traía color.
INICIO_DATOS = "2025-03-01"
INICIO_VENTA_TOTAL = "2024-11-01"   # antes solo hay registros sueltos de prueba
INICIO_CALIBRACION = date(2025, 6, 1)
INICIO_PRUEBA = date(2025, 12, 1)
MESES_MINIMOS_CON_VENTA = 4      # de los 9 meses mar-nov 2025
METROS_MINIMOS_HISTORIAL = 2000
UNIDADES_METRO = {"MTS", "MTR"}
# Validación experta (cuestionario, nov-2026)
FAMILIAS_DESCONTINUADAS = {"02", "06", "12"}      # LOOK CHANEL D1, PARIS SATINADO, JACQUARD: "ya no se pide"
# Plazo pedido → almacén MEDIDO con las hojas de pedido manuales y las facturas de importación
# (datos_externos/plazos_por_pedido.csv): mediana 124 días en telas de color entero y 130 en
# estampadas o con diseño (rango 98-196). La jefa había declarado 3-4 meses (105 / 120).
PLAZO_LISA, PLAZO_ESTAMPADA = 125, 130
PLAZO_DECLARADO_LISA, PLAZO_DECLARADO_ESTAMPADA = 105, 120
TIPO_CAMBIO = 3.40          # S/ por US$, promedio 2026 (BCRP)
AD_VALOREM = 0.06           # arancel; el IGV y las percepciones se recuperan como crédito fiscal
IGV = 0.18
EXTERNOS = Path(__file__).parent / "datos_externos"
COLORES_PRINCIPALES = {"005", "999"}              # perla y negro: "siempre pido más de perla y negro"
LOTE_PRINCIPAL, LOTE_OTROS, LOTE_DISENO = 20000, 8000, 30000
TABLAS = {"movalmcab", "movalmdet", "familia", "serie", "faccab", "facdet", "color"}
ALMACENES_STOCK = {"05", "08"}          # almacén Principal + Jorge Cuba (indicación de la empresa)
TIPOS_LLEGADA = {"CI", "CL"}            # ingresos por importación y compras locales
# ------------------------------------------------------------- SQL → SQLite
def _valores(s):
    filas, i, n = [], 0, len(s)
    while i < n:
        if s[i] != "(":
            i += 1
            continue
        fila, i = [], i + 1
        while True:
            if s[i] == "'":
                j, buf = i + 1, []
                while True:
                    c = s[j]
                    if c == "\\":
                        buf.append({"n": "\n", "r": "\r", "t": "\t", "0": "\0"}.get(s[j + 1], s[j + 1]))
                        j += 2
                    elif c == "'":
                        if s[j + 1] == "'":
                            buf.append("'")
                            j += 2
                        else:
                            break
                    else:
                        buf.append(c)
                        j += 1
                fila.append("".join(buf))
                i = j + 1
            else:
                j = i
                while s[j] not in ",)":
                    j += 1
                tok = s[i:j].strip()
                if tok == "NULL":
                    fila.append(None)
                else:
                    try:
                        fila.append(float(tok) if "." in tok or "e" in tok.lower() else int(tok))
                    except ValueError:
                        fila.append(tok)
                i = j
            if s[i] == ",":
                i += 1
                continue
            i += 1
            break
        filas.append(fila)
    return filas


def cargar_backup(ruta_sql: Path) -> sqlite3.Connection:
    print("Leyendo el backup (tarda menos de un minuto)...")
    txt = ruta_sql.read_text(encoding="latin-1")
    con = sqlite3.connect(":memory:")
    columnas = {}
    for m in re.finditer(r"CREATE TABLE `([^`]+)` \((.*?)\n\) ENGINE", txt, re.S):
        if m.group(1) in TABLAS:
            cols = re.findall(r"^\s+`([^`]+)` ", m.group(2), re.M)
            columnas[m.group(1)] = cols
            con.execute(f'CREATE TABLE "{m.group(1)}" (' + ",".join(f'"{c}"' for c in cols) + ")")
    for m in re.finditer(r"INSERT INTO `([^`]+)` VALUES (.*?);\n", txt, re.S):
        t = m.group(1)
        if t in columnas:
            k = len(columnas[t])
            con.executemany(f'INSERT INTO "{t}" VALUES ({",".join("?" * k)})', _valores(m.group(2)))
    faltan = TABLAS - set(columnas)
    if faltan:
        raise SystemExit(f"El backup no tiene las tablas: {', '.join(faltan)}")
    return con


# ------------------------------------------------------------------ limpieza
def familia_de(cod: str):
    if cod in MAPA_TM:
        return MAPA_TM[cod]
    if cod.isdigit() and len(cod) in (2, 7, 15, 18):
        return cod[:2]
    return None


def color_de(cod: str):
    return cod[4:7] if cod.isdigit() and len(cod) in (15, 18) else None


def es_estampada(nombre: str) -> bool:
    n = nombre.upper()
    return "ESTP" in n or "ESTAMP" in n


def agregar_costos(cat: pd.DataFrame, ventas: pd.DataFrame):
    """Precio de venta sin IGV (ERP) y costo puesto en almacén (facturas de importación) por familia."""
    v = ventas[(ventas.moneda == "MN") & (ventas.precio > 0) & (ventas.fecha < str(INICIO_PRUEBA))]
    precio = (v.precio * v.q).groupby(v.fam).sum() / v.q.groupby(v.fam).sum() / (1 + IGV)
    fam_cod = {n: f for f, n in zip(cat.codigo_tela.str[1:3], cat.familia)}
    cat["precio_m"] = [round(float(precio.get(fam_cod[n], np.nan)), 2) for n in cat.familia]
    costo, ruta = {}, EXTERNOS / "importaciones_detalle.csv"
    if ruta.exists():
        det = pd.read_csv(ruta, dtype={"codigo_tm": str})
        det["fam"] = det.codigo_tm.map(MAPA_TM)
        m_inv = det.groupby("invoice").metros.transform("sum")
        det["costo_m"] = (det.pu_usd + det.flete_usd / m_inv) * (1 + AD_VALOREM) * TIPO_CAMBIO
        det = det[det.fam.notna()]
        costo = ((det.costo_m * det.metros).groupby(det.fam).sum() / det.metros.groupby(det.fam).sum()).to_dict()
    fams = [fam_cod[n] for n in cat.familia]
    ratio = np.nanmedian([costo[f] / precio[f] for f in set(fams) if f in costo and f in precio]) if costo else 0.6
    cat["costo_m"] = [round(costo[f], 2) if f in costo else round(float(cat.precio_m.iloc[i]) * ratio, 2)
                      for i, f in enumerate(fams)]
    cat["costo_fuente"] = ["factura" if f in costo else "estimado" for f in fams]
    cat["plazo_declarado_dias"] = np.where(cat.tipo == "estampada", PLAZO_DECLARADO_ESTAMPADA, PLAZO_DECLARADO_LISA)
    n_fac = cat[cat.costo_fuente == "factura"].familia.nunique()
    texto = ["## 4c. Costo y precio por metro (para la evaluación por costo)",
             "- Precio de venta: promedio ponderado por metros de tickets y notas de venta en soles, sin IGV, "
             f"antes del {INICIO_PRUEBA:%d-%m-%Y}.",
             f"- Costo puesto en almacén: (precio FOB/CFR + flete prorrateado) × (1 + {AD_VALOREM:.0%} ad valorem) × "
             f"S/ {TIPO_CAMBIO:.2f} por dólar, de las facturas de importación de 2026. El IGV y las percepciones no "
             "se cuentan porque se recuperan como crédito fiscal.",
             f"- {n_fac} de {cat.familia.nunique()} telas tienen costo de factura; en las demás se estima con la "
             f"relación costo/precio mediana ({ratio:.0%}).",
             f"- Margen bruto promedio ponderado por venta: "
             f"{1 - (cat.costo_m).mean() / cat.precio_m.mean():.0%} (aprox.).", ""]
    return cat, texto


def main():
    if len(sys.argv) < 2:
        raise SystemExit("Uso: python preparar_datos_empresa.py RUTA_DEL_BACKUP.sql")
    con = cargar_backup(Path(sys.argv[1]))
    SALIDA.mkdir(exist_ok=True)
    R = ["# Reporte de limpieza del dataset (tela × color)", "", f"Backup procesado: `{Path(sys.argv[1]).name}`", ""]

    fac = pd.read_sql("""
        SELECT UPPER(c.CFTD) td, c.CFFECDOC fecha, d.DEACODIGO cod, d.DECANTID q, UPPER(d.DEUNIDAD) um,
               d.depreuni precio, UPPER(c.CFTIPOMON) moneda
        FROM faccab c JOIN facdet d
          ON d.DETD = c.CFTD AND d.denumser = c.cfnumser AND d.denumdoc = c.cfnumdoc""", con)
    mov = pd.read_sql("""
        SELECT UPPER(c.CATIPTRANSA) tt, c.CAINGSAL io, c.CAFECDOC fecha, c.CAALMA alm,
               d.DEACODIGO cod, d.DECANTID q, UPPER(d.DEUNIDAD) um
        FROM movalmcab c JOIN movalmdet d
          ON d.DEAALMA = c.CAALMA AND d.DETD = c.CATD AND d.DENUMDOC = c.CANUMDOC""", con)
    fam_nombres = {k: v.strip() for k, v in con.execute("SELECT FAM_CODIGO, FAM_NOMBRE FROM familia").fetchall()}
    col_nombres = {k: (v or "").strip() for k, v in con.execute("SELECT COD_COLOR, descri_color FROM color").fetchall()}
    for df in (fac, mov):
        df["cod"] = df["cod"].astype(str).str.strip()
        df["fam"] = df.cod.map(familia_de)
        df["color"] = df.cod.map(color_de)

    # ---------------------------------------------------------------- ventas
    ventas = fac[fac.td.isin(["GV", "TK"]) & (fac.fecha >= INICIO_DATOS) & fac.um.isin(UNIDADES_METRO)].copy()
    devol = fac[(fac.td == "DV") & (fac.fecha >= INICIO_DATOS) & fac.um.isin(UNIDADES_METRO)].copy()
    devol["q"] = -devol.q
    lineas = pd.concat([ventas, devol])
    total = ventas.q.sum()
    R += ["## 1. Ventas (indicación de la empresa)",
          f"- Tickets (TK) y proformas / notas de venta (GV) desde el {INICIO_DATOS}, menos notas de devolución (DV). "
          "No se suman facturas ni boletas: se emiten a partir de las proformas y duplicarían la venta.",
          f"- Total: {total:,.0f} m vendidos y {-devol.q.sum():,.0f} m devueltos.",
          "- La venta empieza en mar-2025 porque desde esa fecha el código del artículo trae el color.", ""]

    sin_fam = lineas[lineas.fam.isna() | (lineas.fam == "MV")]
    lineas = lineas[lineas.fam.notna() & (lineas.fam != "MV")]
    con_color = lineas[lineas.color.notna()].copy()
    sin_color = lineas[lineas.color.isna()].copy()
    R += ["## 2. Limpieza y asignación de color",
          f"- Sin familia de tela identificable o que no son tela: {sin_fam.q.sum():,.0f} m "
          f"({sin_fam.q.sum() / total:.1%}), se excluyen.",
          f"- Con color en el código: {con_color.q.sum():,.0f} m ({con_color.q.sum() / total:.1%}).",
          f"- Sin color (códigos genéricos de familia o TM): {sin_color.q.sum():,.0f} m ({sin_color.q.sum() / total:.1%}). "
          "Se reparten entre los colores de su misma familia según la proporción en que se vendió cada color ese mes. "
          "Es un supuesto: si un mes una familia no tuvo ventas con color, esa venta se descarta."]

    con_color["mes"] = con_color.fecha.str[:7]
    sin_color["mes"] = sin_color.fecha.str[:7]
    mezcla = con_color.groupby(["fam", "mes", "color"]).q.sum()
    mezcla = (mezcla / mezcla.groupby(level=[0, 1]).transform("sum")).rename("prop").reset_index()
    asign = sin_color.groupby(["fam", "mes", "fecha"]).q.sum().reset_index().merge(mezcla, on=["fam", "mes"])
    asign["q"] = asign.q * asign.prop
    descartada = sin_color.q.sum() - asign.q.sum()
    R.append(f"- Venta sin color que no se pudo repartir (la familia no tuvo ventas con color ese mes): {descartada:,.0f} m.")

    diario = pd.concat([con_color.groupby(["fam", "color", "fecha"]).q.sum(),
                        asign.groupby(["fam", "color", "fecha"]).q.sum()]).groupby(level=[0, 1, 2]).sum()
    negativos = int((diario < 0).sum())
    diario = diario.clip(lower=0).rename("metros").reset_index()
    diario = diario[diario.metros > 0]
    diario["fecha"] = pd.to_datetime(diario.fecha)
    R.append(f"- Días con venta neta negativa (devolución mayor que la venta): {negativos}, se llevan a 0.")

    # ---------------------------------------------------------- elegibilidad
    diario["sku"] = diario.fam + "-" + diario.color
    hist = diario[diario.fecha < pd.Timestamp(INICIO_PRUEBA)]
    prueba = diario[diario.fecha >= pd.Timestamp(INICIO_PRUEBA)]
    tabla = pd.DataFrame({
        "meses_con_venta": hist.groupby("sku").fecha.apply(lambda s: s.dt.to_period("M").nunique()),
        "metros_historial": hist.groupby("sku").metros.sum(),
        "metros_prueba": prueba.groupby("sku").metros.sum(),
    }).fillna(0)
    tabla["fam"] = tabla.index.str[:2]
    tabla["descontinuada"] = tabla.fam.isin(FAMILIAS_DESCONTINUADAS)
    tabla["elegible"] = ((tabla.meses_con_venta >= MESES_MINIMOS_CON_VENTA) & (tabla.metros_historial >= METROS_MINIMOS_HISTORIAL)
                         & (tabla.metros_prueba > 0) & ~tabla.descontinuada)
    eleg = sorted(tabla[tabla.elegible].index)
    cubre = diario[diario.sku.isin(eleg)].metros.sum() / diario[~diario.fam.isin(FAMILIAS_DESCONTINUADAS)].metros.sum()
    R += ["", "## 3. Tela × color incluidos",
          f"- Telas que ya no se piden (según la jefa de planificación), fuera de la evaluación: "
          + ", ".join(f"{fam_nombres.get(f, f)}" for f in sorted(FAMILIAS_DESCONTINUADAS)) + ".",
          f"- Criterio: al menos {MESES_MINIMOS_CON_VENTA} de los 9 meses mar-nov 2025 con venta, al menos "
          f"{METROS_MINIMOS_HISTORIAL:,} m vendidos en esos meses y alguna venta desde dic-2025.",
          f"- Incluidos: {len(eleg)} combinaciones tela × color de {tabla.fam[tabla.index.isin(eleg)].nunique()} telas, que suman "
          f"{cubre:.1%} de los metros vendidos de las telas vigentes. Los demás son colores nuevos, ocasionales o que "
          "dejaron de venderse.", ""]

    # ------------------------------------------------------------ catálogo
    serie = pd.read_sql("SELECT codigo, metros FROM serie WHERE metros > 0 AND metros < 500", con)
    serie["fam"] = serie.codigo.astype(str).str[:2]
    mpr = serie.groupby("fam").metros.median().round(0)
    filas = []
    for sku in eleg:
        f, c = sku.split("-")
        estampada = es_estampada(fam_nombres.get(f, ""))
        lote = LOTE_DISENO if estampada else (LOTE_PRINCIPAL if c in COLORES_PRINCIPALES else LOTE_OTROS)
        filas.append({"codigo_tela": f"F{sku}", "nombre": f"{fam_nombres.get(f, f)} - {col_nombres.get(c, c) or c}",
                      "familia": fam_nombres.get(f, f), "color": col_nombres.get(c, c) or c,
                      "tipo": "estampada" if estampada else "lisa",
                      "metros_por_rollo": float(mpr.get(f, 60)),
                      "plazo_dias": PLAZO_ESTAMPADA if estampada else PLAZO_LISA, "lote_minimo": lote})
    cat = pd.DataFrame(filas)
    ven = diario[diario.sku.isin(eleg)].assign(codigo_tela=lambda x: "F" + x.sku)[["codigo_tela", "fecha", "metros"]].copy()
    ven["fecha"] = ven.fecha.dt.date
    ven["metros"] = ven.metros.round(2)
    estamp = cat[cat.tipo == "estampada"].familia.unique()
    R += ["## 4. Datos de la validación experta",
          f"- Plazo de entrega: {PLAZO_ESTAMPADA} días en telas estampadas y {PLAZO_LISA} días en telas de color entero "
          "(\"todas demoran entre 3 y 4 meses, las estampadas 4 meses\"). Se prueba la sensibilidad.",
          "- Telas estampadas (con diseño), identificadas por el nombre: " + (", ".join(estamp) if len(estamp) else "ninguna") + ". "
          "En ellas cada \"color\" del código corresponde a un diseño.",
          "- Pedido mínimo por color: ver la sección 4b.", ""]

    # ------------------------------------------------ stock y llegadas por color
    m_stock = mov[mov.alm.isin(ALMACENES_STOCK) & mov.um.isin(UNIDADES_METRO) & mov.color.notna()].copy()
    m_stock["sku"] = m_stock.fam + "-" + m_stock.color
    m_stock = m_stock[m_stock.sku.isin(eleg)]
    m_stock["fecha"] = pd.to_datetime(m_stock.fecha)
    fin_meses = pd.date_range(pd.Timestamp("2025-03-31"), m_stock.fecha.max(), freq="ME")
    filas_inv, negativos_inv = [], 0
    for sku in eleg:
        serie_s = m_stock[m_stock.sku == sku].groupby("fecha").q.sum().sort_index().cumsum()
        for corte in fin_meses:
            antes_c = serie_s[:corte]
            valor = float(antes_c.iloc[-1]) if len(antes_c) else 0.0
            negativos_inv += valor < -1
            filas_inv.append({"codigo_tela": f"F{sku}", "fecha_corte": corte.date(), "stock_metros": round(max(0.0, valor), 1)})
    inv = pd.DataFrame(filas_inv)
    plazo_sku = dict(zip(cat.codigo_tela, cat.plazo_dias))
    lleg = m_stock[m_stock.tt.isin(TIPOS_LLEGADA) & (m_stock.io == "I")]
    compras = lleg.groupby(["sku", "fecha"]).q.sum().reset_index()
    compras["codigo_tela"] = "F" + compras.sku
    compras["fecha_pedido"] = [(f - pd.Timedelta(days=plazo_sku[c])).date() for f, c in zip(compras.fecha, compras.codigo_tela)]
    compras = pd.DataFrame({"codigo_tela": compras.codigo_tela, "fecha_pedido": compras.fecha_pedido,
                            "fecha_llegada": compras.fecha.dt.date, "metros": compras.q.round(1)})
    # Lote real: mediana de lo que llegó por color en un mes, en el historial (antes de la prueba).
    hist_c = compras[pd.to_datetime(compras.fecha_llegada) < pd.Timestamp(INICIO_PRUEBA)].copy()
    hist_c["mes"] = pd.to_datetime(hist_c.fecha_llegada).dt.to_period("M")
    hist_c = hist_c.groupby(["codigo_tela", "mes"]).metros.sum().reset_index().merge(
        cat[["codigo_tela", "tipo"]], on="codigo_tela")
    hist_c["grupo"] = np.where(hist_c.tipo == "estampada", "estampada",
                               np.where(hist_c.codigo_tela.str[-3:].isin(COLORES_PRINCIPALES), "principal", "otros"))
    lote_real = (hist_c.groupby("grupo").metros.median() / 500).round().mul(500).to_dict()
    general = float(round(hist_c.metros.median() / 500) * 500) if len(hist_c) else 0.0
    sin_dato = [g for g in ("principal", "otros", "estampada") if not lote_real.get(g)]
    for g in sin_dato:
        lote_real[g] = general  # sin llegadas en el historial: mediana general
    grupo_cat = np.where(cat.tipo == "estampada", "estampada",
                         np.where(cat.codigo_tela.str[-3:].isin(COLORES_PRINCIPALES), "principal", "otros"))
    cat["lote_declarado"] = cat.lote_minimo
    cat["lote_minimo"] = [float(lote_real.get(g, 0)) for g in grupo_cat]
    R += ["## 4b. Pedido mínimo: lo declarado frente a lo registrado",
          f"- Declarado por la jefa: {LOTE_PRINCIPAL:,} m en perla y negro, {LOTE_OTROS:,} m en otros colores, "
          f"{LOTE_DISENO:,} m por diseño.",
          "- Registrado en el ERP (mediana de lo que ingresó por color en un mes, mar-nov 2025): "
          f"{lote_real.get('principal', 0):,.0f} m en perla y negro, {lote_real.get('otros', 0):,.0f} m en otros colores, "
          f"{lote_real.get('estampada', 0):,.0f} m por diseño.",
          (f"- Sin llegadas registradas en el historial para: {', '.join(sin_dato)}; se usa la mediana general "
           f"({general:,.0f} m).") if sin_dato else "- Hay llegadas registradas para los tres grupos.",
          "- Lo registrado es 2 a 3 veces menor que lo declarado. El backtest usa lo registrado (`lote_minimo`) y "
          "prueba lo declarado (`lote_declarado`) como escenario de sensibilidad.", ""]
    stock_tot = inv.groupby("fecha_corte").stock_metros.sum()
    R += ["## 5. Stock y llegadas por color",
          "- Stock: almacén 05 (Principal) + 08 (Jorge Cuba), por tela × color, al cierre de cada mes, con todos los "
          f"movimientos de esos almacenes. Cortes con saldo negativo (llevados a 0): {negativos_inv} de {len(inv)}.",
          f"- Stock total incluido: {stock_tot.get(date(2025, 5, 31), 0):,.0f} m al 31-may-2025 y "
          f"{stock_tot.get(date(2025, 11, 30), 0):,.0f} m al 30-nov-2025.",
          f"- Llegadas: ingresos por importación (CI) y compras locales (CL): {len(compras):,} registros, "
          f"{compras.metros.sum():,.0f} m. Fecha de pedido estimada = llegada − plazo.", "",
          "## 6. Periodos",
          f"- Historial mínimo: mar a may-2025. Calibración: {INICIO_CALIBRACION:%d-%m-%Y} a 30-11-2025. "
          f"Prueba: {INICIO_PRUEBA:%d-%m-%Y} a {ven.fecha.max():%d-%m-%Y}.",
          "- En cada periodo, las métricas se miden desde el inicio + el plazo de cada tela (antes de eso solo "
          "llega lo que ya estaba pedido, igual para todas las políticas).", "",
          "## 7. Supuestos y limitaciones",
          "- Demanda censurada: si un color estuvo agotado, la venta registrada subestima la demanda real.",
          "- No se cuenta el stock de exhibición de las tiendas.",
          "- El reparto de la venta sin color es proporcional a la mezcla de colores del mes.", ""]

    mensual = ven.assign(mes=pd.to_datetime(ven.fecha).dt.to_period("M").astype(str)).pivot_table(
        index="codigo_tela", columns="mes", values="metros", aggfunc="sum").fillna(0).round(0)
    R += ["## 8. Resumen del dataset final",
          f"- {len(cat)} combinaciones tela × color, {len(ven):,} registros diarios, del {ven.fecha.min()} al {ven.fecha.max()}.",
          f"- Venta mensual total incluida: promedio {mensual.sum().mean():,.0f} m.", ""]

    # Venta total diaria de la empresa (todas las telas), para el índice estacional agregado.
    # Antes de mar-2025 la venta se registraba en facturas (FT) y boletas (BV); desde mar-2025
    # en proformas (GV) y tickets (TK), y las FT/BV se emiten a partir de ellas (no se suman).
    tela = fac[fac.fam.notna() & (fac.fam != "MV") & fac.um.isin(UNIDADES_METRO)].copy()
    antes = tela[tela.td.isin(["FT", "BV"]) & (tela.fecha >= INICIO_VENTA_TOTAL) & (tela.fecha < INICIO_DATOS)]
    despues = tela[tela.td.isin(["GV", "TK", "DV"]) & (tela.fecha >= INICIO_DATOS)].copy()
    despues["q"] = despues.q.where(despues.td != "DV", -despues.q)
    tot = pd.concat([antes, despues])
    tot["fecha"] = pd.to_datetime(tot.fecha.astype(str).str[:10])
    tot = tot.groupby("fecha").q.sum().rename("metros").reset_index()
    tot["fecha"] = tot.fecha.dt.date
    tot.to_excel(SALIDA / "ventas_totales_empresa.xlsx", index=False)
    mens = pd.Series(tot.metros.values, index=pd.to_datetime(tot.fecha)).resample("MS").sum()
    R += ["## 4d. Venta total de la empresa (para la estacionalidad)",
          f"- Desde {INICIO_VENTA_TOTAL}: facturas y boletas hasta feb-2025; proformas y tickets menos devoluciones "
          "desde mar-2025. Todas las telas y colores (incluye colores nuevos y telas fuera del modelo).",
          "- Metros por mes: " + ", ".join(f"{d:%b-%y} {v/1000:,.0f}k" for d, v in mens.items()) + ".", ""]
    cat, texto_costos = agregar_costos(cat, ventas)
    R += texto_costos
    cat.to_excel(SALIDA / "catalogo.xlsx", index=False)
    ven.to_excel(SALIDA / "ventas.xlsx", index=False)
    inv.to_excel(SALIDA / "inventario_inicial.xlsx", index=False)
    compras.to_excel(SALIDA / "compras.xlsx", index=False)
    with pd.ExcelWriter(SALIDA / "ventas_mensuales_por_color.xlsx") as w:
        mensual.to_excel(w, sheet_name="Metros por mes")
        tabla.to_excel(w, sheet_name="Elegibilidad")
    (SALIDA / "reporte_limpieza.md").write_text("\n".join(R), encoding="utf-8")
    print(f"Listo: {len(cat)} combinaciones tela × color en {SALIDA}")


if __name__ == "__main__":
    main()
