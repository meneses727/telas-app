"""Compara las respuestas de la jefa de planificación (Parte C del cuestionario)
con las recomendaciones del modelo.

1. Copia las respuestas de la jefa en validacion_experta/validacion_experta.xlsx,
   hoja "Respuestas jefa": columnas jefa_metros (número, 0 si no pide) y
   jefa_colchon (Bajo, Medio o Alto).
2. Corre:  py evaluar_validacion.py

Métricas (artículo #46: acuerdo con la decisión real del experto):
  - % de acuerdo en el colchón (Bajo/Medio/Alto) y kappa de Cohen.
  - % de acuerdo en pedir o no pedir.
  - % de casos con metros a menos de ±25 % de la jefa (o ambos 0).
  - Correlación de Spearman entre metros del modelo y de la jefa.
  - MAE en metros.
"""
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

ARCHIVO = Path(__file__).resolve().parent / "validacion_experta" / "validacion_experta.xlsx"
ORDEN = {"bajo": 0, "medio": 1, "alto": 2}


def kappa(a, b):
    cats = sorted(set(a) | set(b))
    po = np.mean(np.array(a) == np.array(b))
    pe = sum((np.mean(np.array(a) == c)) * (np.mean(np.array(b) == c)) for c in cats)
    return (po - pe) / (1 - pe) if pe < 1 else 1.0


def main():
    r = pd.read_excel(ARCHIVO, sheet_name="Respuestas jefa")
    k = pd.read_excel(ARCHIVO, sheet_name="Clave del modelo (no mostrar)")
    d = k.merge(r[["caso", "jefa_metros", "jefa_colchon"]], on="caso")
    d = d[pd.to_numeric(d.jefa_metros, errors="coerce").notna()].copy()
    if d.empty:
        raise SystemExit("Aún no hay respuestas en la hoja 'Respuestas jefa'.")
    d["jefa_metros"] = pd.to_numeric(d.jefa_metros)
    d["jefa_colchon"] = d.jefa_colchon.astype(str).str.strip().str.lower()
    d["modelo_colchon_n"] = d.modelo_colchon.str.lower()

    con_colchon = d[d.jefa_colchon.isin(ORDEN)]
    acuerdo_colchon = (con_colchon.jefa_colchon == con_colchon.modelo_colchon_n).mean()
    k_val = kappa(list(con_colchon.jefa_colchon), list(con_colchon.modelo_colchon_n))
    pide_j, pide_m = d.jefa_metros > 0, d.modelo_metros > 0
    acuerdo_pedir = (pide_j == pide_m).mean()
    cerca = ((d.jefa_metros == 0) & (d.modelo_metros == 0)) | (
        (d.jefa_metros > 0) & ((d.modelo_metros - d.jefa_metros).abs() <= 0.25 * d.jefa_metros))
    rho = stats.spearmanr(d.modelo_metros, d.jefa_metros).correlation if len(d) > 2 else np.nan
    mae = (d.modelo_metros - d.jefa_metros).abs().mean()

    d["acuerdo_colchon"] = d.jefa_colchon == d.modelo_colchon_n
    d["acuerdo_pedir"] = pide_j == pide_m
    d["metros_cerca_25pct"] = cerca
    d.to_excel(ARCHIVO.with_name("comparacion_modelo_vs_jefa.xlsx"), index=False)

    print(f"Casos respondidos: {len(d)}")
    print(f"Acuerdo en el colchón (Bajo/Medio/Alto): {acuerdo_colchon:.0%}  (kappa de Cohen = {k_val:.2f})")
    print(f"Acuerdo en pedir / no pedir: {acuerdo_pedir:.0%}")
    print(f"Metros a menos de ±25 % de la jefa: {cerca.mean():.0%}")
    print(f"Correlación de Spearman (metros): {rho:.2f}")
    print(f"Error absoluto medio: {mae:,.0f} m")
    print("Detalle por caso en validacion_experta/comparacion_modelo_vs_jefa.xlsx")


if __name__ == "__main__":
    main()
