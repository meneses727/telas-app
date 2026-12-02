"""Evaluación por costo total de cada política del backtest.

Costo total (S/) = costo de mantener el inventario + margen perdido por quiebre

- Costo de mantener = inventario promedio (m) × costo por metro × tasa anual × días evaluados / 365.
  La tasa anual junta el costo del capital inmovilizado, el almacén, los seguros y la merma.
  Se prueban 15 %, 25 % (base) y 35 %.
- Margen perdido = metros no atendidos × (precio de venta − costo por metro).
  Supone que la venta que no se atendió se pierde (la clienta compra en otra tienda).

Uso:
    python evaluar_costos.py                 # usa resultados_empresa/ y datos_empresa/catalogo.xlsx
    python evaluar_costos.py CARPETA_RESULTADOS
"""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import wilcoxon

AQUI = Path(__file__).parent
TASAS = [0.15, 0.25, 0.35]
TASA_BASE = 0.25
PRINCIPAL = "difuso_experta_estacional"
COMPARAR = ["difuso_experta", "RS_clasica", "politica_declarada_experta", "empresa_real"]


def costos_por_sku(por_tela: pd.DataFrame, cat: pd.DataFrame, tasa: float) -> pd.DataFrame:
    d = por_tela.merge(cat[["codigo_tela", "costo_m", "precio_m"]], left_on="tela", right_on="codigo_tela")
    margen = (d.precio_m - d.costo_m).clip(lower=0)
    d["capital_promedio"] = d.inventario_promedio_m * d.costo_m
    d["costo_mantener"] = d.capital_promedio * tasa * d.dias_evaluados / 365
    d["margen_perdido"] = d.perdida_m * margen
    d["costo_total"] = d.costo_mantener + d.margen_perdido
    d["margen_ganado"] = d.atendida_m * margen
    d["utilidad_neta"] = d.margen_ganado - d.costo_mantener
    return d


def main():
    carpeta = Path(sys.argv[1]) if len(sys.argv) > 1 else AQUI / "resultados_empresa"
    cat = pd.read_excel(AQUI / "datos_empresa" / "catalogo.xlsx")
    if "costo_m" not in cat:
        raise SystemExit("El catálogo no tiene costo_m: vuelve a correr preparar_datos_empresa.py")
    por_tela = pd.read_excel(carpeta / "resultados_evaluacion.xlsx", sheet_name="Por tela")

    filas, base = [], None
    for tasa in TASAS:
        d = costos_por_sku(por_tela, cat, tasa)
        if tasa == TASA_BASE:
            base = d
        g = d.groupby("politica")[["capital_promedio", "costo_mantener", "margen_perdido", "costo_total",
                                    "margen_ganado", "utilidad_neta"]].sum()
        g["tasa_anual"] = tasa
        filas.append(g.reset_index())
    res = pd.concat(filas)

    # prueba pareada por color: costo total de la política principal frente a cada alternativa
    pruebas = []
    piv = base.pivot_table(index="tela", columns="politica", values="costo_total")
    for alt in COMPARAR:
        if alt not in piv or PRINCIPAL not in piv:
            continue
        x = piv[[PRINCIPAL, alt]].dropna()
        dif = x[PRINCIPAL] - x[alt]
        p = wilcoxon(x[PRINCIPAL], x[alt]).pvalue if (dif != 0).any() else 1.0
        pruebas.append({"comparacion": f"{PRINCIPAL} vs {alt}", "colores": len(x),
                        "ahorro_total_S/": float(-dif.sum()), "colores_mas_baratos": int((dif < 0).sum()),
                        "p_wilcoxon": p})
    pruebas = pd.DataFrame(pruebas)
    if len(pruebas):
        orden = np.argsort(pruebas.p_wilcoxon.values)
        holm = np.empty(len(orden))
        m, acum = len(orden), 0.0
        for k, i in enumerate(orden):
            acum = max(acum, min(1.0, (m - k) * pruebas.p_wilcoxon.values[i]))
            holm[i] = acum
        pruebas["p_holm"] = holm

    with pd.ExcelWriter(carpeta / "evaluacion_costos.xlsx") as w:
        res.round(0).to_excel(w, sheet_name="Costo por politica", index=False)
        pruebas.to_excel(w, sheet_name="Prueba pareada", index=False)
        base.round(2).to_excel(w, sheet_name="Por color (tasa 25%)", index=False)
        pd.DataFrame({"supuesto": [
            "Costo por metro: facturas de importación 2026 (FOB/CFR + flete + 6 % ad valorem) × tipo de cambio",
            "Precio: venta en soles sin IGV antes del periodo de prueba (ERP)",
            "Venta no atendida = venta perdida (cota superior del costo del quiebre)",
            "Tasa anual de mantener inventario: 15 %, 25 % (base) y 35 %",
            "No incluye costos de pedir (flete por contenedor), porque todas las políticas piden por la misma ruta"]}
        ).to_excel(w, sheet_name="Supuestos", index=False)

    t = res[res.tasa_anual == TASA_BASE].set_index("politica").sort_values("costo_total")
    L = ["# Evaluación por costo total", "",
         f"Tasa de mantener inventario: {TASA_BASE:.0%} anual (se prueba 15 % y 35 %). Montos en soles, "
         "periodo de prueba.", "",
         "| Política | Capital en inventario (prom.) | Costo de mantener | Margen perdido | Costo total |",
         "|---|---:|---:|---:|---:|"]
    for pol, r in t.iterrows():
        L.append(f"| {pol} | {r.capital_promedio:,.0f} | {r.costo_mantener:,.0f} | {r.margen_perdido:,.0f} | "
                 f"{r.costo_total:,.0f} |")
    if "empresa_real" in t.index and PRINCIPAL in t.index:
        a, b = t.loc[PRINCIPAL], t.loc["empresa_real"]
        dm = (a.costo_mantener - b.costo_mantener) / TASA_BASE  # costo de mantener por punto de tasa
        if dm > 0:
            eq = (b.margen_perdido - a.margen_perdido) / dm
            L += ["", f"**Tasa de equilibrio frente a las compras reales:** {eq:.0%} anual. Si mantener inventario le "
                  f"cuesta a la empresa menos que eso, el modelo ({PRINCIPAL}) sale más barato; si le cuesta más, "
                  "conviene la práctica actual (menos stock, más quiebres)."]
    L += ["", "Mejor política por tasa: " + ", ".join(
        f"{tasa:.0%} → {res[res.tasa_anual == tasa].set_index('politica').costo_total.idxmin()}" for tasa in TASAS), ""]
    if len(pruebas):
        L += ["## Prueba pareada por color (Wilcoxon, corrección de Holm)", ""]
        for _, r in pruebas.iterrows():
            L.append(f"- {r.comparacion}: ahorro S/ {r['ahorro_total_S/']:,.0f}; más barata en "
                     f"{r.colores_mas_baratos} de {r.colores} colores; p (Holm) = {r.p_holm:.3g}")
    (carpeta / "resumen_costos.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
