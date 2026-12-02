"""Genera los casos reales para la validación con la jefa de planificación.

Uso:  python generar_casos_validacion.py
Crea validacion/casos_validacion.xlsx con dos hojas:
  - "Casos"         → lo que se le muestra a la jefa (sin la recomendación del modelo)
  - "Clave_modelo"  → lo que recomienda el modelo en cada caso (NO mostrarla antes)
Después de la entrevista, se copian sus respuestas en la hoja "Respuestas" y se
corre evaluar_validacion.py.
"""
import json
import math
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

import backtest as bt  # agrega backend/ al path
from app.modelo import mineria as mn
from app.modelo.config_difusa import BASES
from app.modelo.parametros import ParametrosModelo
from app.modelo.politica import recomendar

FECHAS = [date(2026, 6, 1), date(2026, 7, 1), date(2026, 8, 1), date(2026, 9, 1), date(2026, 10, 1)]
N_CASOS = 18
SALIDA = bt.AQUI / "validacion"


def categoria_colchon(pct):
    if pct is None:
        return "Ninguno"
    return "Bajo" if pct < 35 else ("Medio" if pct < 62.5 else "Alto")


def main():
    cfg = json.loads((bt.AQUI / "config_empresa.json").read_text(encoding="utf-8"))
    p = ParametrosModelo(**cfg["parametros_modelo"])
    variables, reglas = BASES[cfg["base_reglas_principal"]]
    carpeta = bt.AQUI / cfg["carpeta_datos"]
    cat = pd.read_excel(carpeta / "catalogo.xlsx")
    ven = pd.read_excel(carpeta / "ventas.xlsx")
    inv = pd.read_excel(carpeta / "inventario_inicial.xlsx")
    com = pd.read_excel(carpeta / "compras.xlsx")
    for df, cols in ((ven, ["fecha"]), (inv, ["fecha_corte"]), (com, ["fecha_pedido", "fecha_llegada"])):
        for c in cols:
            df[c] = pd.to_datetime(df[c]).dt.date

    filas = []
    for _, t in cat.iterrows():
        cod = t.codigo_tela
        vd = ven[ven.codigo_tela == cod].groupby("fecha").metros.sum().to_dict()
        h = mn.HistorialVentas(vd.items())
        for f in FECHAS:
            ref = f - timedelta(days=1)
            s = inv[(inv.codigo_tela == cod) & (inv.fecha_corte == ref)]
            if s.empty:
                continue
            stock = float(s.stock_metros.iloc[0])
            c = com[(com.codigo_tela == cod) & (com.fecha_llegada >= f) & (com.fecha_llegada < f + timedelta(days=int(t.plazo_dias)))]
            en_camino = float(c.metros.sum())
            r = recomendar(h, ref, stock, en_camino, int(t.plazo_dias), float(t.metros_por_rollo), variables, reglas, p)
            if r["no_concluyente"]:
                continue
            v30 = h.total(ref - timedelta(days=30), ref)
            v_prev = h.total(ref - timedelta(days=60), ref - timedelta(days=30))
            v_anual = h.total(ref - timedelta(days=365), ref) / 12
            filas.append({
                "fecha": f, "codigo_tela": cod, "tela": t.nombre.title(),
                "stock_m": round(stock), "en_camino_m": round(en_camino),
                "llegada_en_camino": ", ".join(x.strftime("%d/%m") for x in sorted(set(c.fecha_llegada))) or "-",
                "venta_30d_m": round(v30), "venta_mensual_promedio_m": round(v_anual),
                "venta_30d_anteriores_m": round(v_prev),
                "plazo_dias": int(t.plazo_dias), "metros_por_rollo": float(t.metros_por_rollo),
                # clave del modelo
                "modelo_cobertura_llegada_dias": r["cobertura_dias"],
                "modelo_R_pct": r["pct_reposicion"], "modelo_colchon": categoria_colchon(r["pct_reposicion"]),
                "modelo_metros": r["metros_sugeridos"], "modelo_rollos": r["rollos_sugeridos"],
                "modelo_reglas": ", ".join(x["codigo"] for x in r["reglas_activadas"][:3]),
                "cob_cat": "Crítica" if (r["cobertura_dias"] or 0) < 7 else ("Exceso" if (r["cobertura_dias"] or 1e9) > 40 else "Adecuada"),
            })
    pool = pd.DataFrame(filas)
    # Selección estratificada: hasta 6 casos por cobertura (crítica, adecuada, exceso),
    # una sola vez cada tela; si un grupo tiene menos, se completa con los otros.
    pool = pool.sample(frac=1, random_state=2026).reset_index(drop=True)
    elegidos, usadas = [], set()
    for cat_c in ("Adecuada", "Crítica", "Exceso"):
        n = 0
        for i, x in pool[pool.cob_cat == cat_c].iterrows():
            if x.codigo_tela in usadas or n >= N_CASOS // 3:
                continue
            elegidos.append(i)
            usadas.add(x.codigo_tela)
            n += 1
    for i, x in pool.iterrows():
        if len(elegidos) >= N_CASOS:
            break
        if i not in elegidos and x.codigo_tela not in usadas:
            elegidos.append(i)
            usadas.add(x.codigo_tela)
    sel = pool.loc[elegidos]
    sel = sel.sample(frac=1, random_state=11).reset_index(drop=True)  # mezclar el orden
    sel.insert(0, "caso", range(1, len(sel) + 1))

    SALIDA.mkdir(exist_ok=True)
    visibles = ["caso", "fecha", "tela", "stock_m", "en_camino_m", "llegada_en_camino", "venta_30d_m",
                "venta_30d_anteriores_m", "venta_mensual_promedio_m", "plazo_dias", "metros_por_rollo"]
    clave = ["caso", "fecha", "codigo_tela", "tela", "cob_cat", "modelo_cobertura_llegada_dias", "modelo_R_pct",
             "modelo_colchon", "modelo_metros", "modelo_rollos", "modelo_reglas"]
    resp = sel[["caso", "tela"]].assign(jefa_metros="", jefa_colchon="", comentario="")
    with pd.ExcelWriter(SALIDA / "casos_validacion.xlsx") as w:
        sel[visibles].to_excel(w, sheet_name="Casos", index=False)
        resp.to_excel(w, sheet_name="Respuestas", index=False)
        sel[clave].to_excel(w, sheet_name="Clave_modelo", index=False)
    print(sel[visibles + ["cob_cat", "modelo_colchon", "modelo_metros"]].to_string())


if __name__ == "__main__":
    main()
