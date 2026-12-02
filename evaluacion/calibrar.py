"""Calibración de parámetros en un periodo SEPARADO del de prueba.

Uso:  python calibrar.py config_calibracion.json

Prueba combinaciones de W (ventana de consumo) y z (margen por variabilidad)
en el periodo de calibración, junto a la política (R,S) clásica, y propone la
combinación con MAYOR nivel de servicio cuyo inventario promedio no supere al
de la política (R,S). Si ninguna lo cumple, propone la de menor inventario que
iguale el servicio de (R,S). Los valores elegidos se copian a
config_empresa.json (periodo de prueba) y a backend/app/core/config.py.

Elegir parámetros mirando el periodo de prueba sería hacer trampa
(sobreajuste): por eso hay dos periodos.
"""
import itertools
import json
import sys
from datetime import date
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

import backtest as bt  # noqa: E402  (agrega backend/ al path)
import simulador as sim  # noqa: E402
import graficos as gr  # noqa: E402
from app.modelo.parametros import ParametrosModelo  # noqa: E402

VENTANAS = [14, 21, 30, 60, 90]
ZETAS = [None, 1.0, 1.65, 2.33]


def main():
    ruta = Path(sys.argv[1]) if len(sys.argv) > 1 else bt.AQUI / "config_calibracion.json"
    cfg = json.loads(ruta.read_text(encoding="utf-8"))
    inicio, fin = date.fromisoformat(cfg["inicio_prueba"]), date.fromisoformat(cfg["fin_prueba"])
    salida = (bt.AQUI / cfg["carpeta_resultados"]).resolve()
    salida.mkdir(parents=True, exist_ok=True)
    telas, ultima = bt.cargar_telas(cfg, [])
    base = ParametrosModelo(**cfg["parametros_modelo"])
    filas = []
    for w, z in itertools.product(VENTANAS, ZETAS):
        for nombre, fijo in (("difuso", None), ("R_fijo_50", 50)):
            p = base.con(ventana_consumo_dias=w, margen_z_variabilidad=z, pct_reposicion_fijo=fijo,
                         no_pedir_si_cae=cfg["base_reglas_principal"] == "experta")
            d, *_ = bt.correr(telas, [sim.Politica(nombre, "modelo", cfg["base_reglas_principal"], p)], inicio, fin, cfg, ultima)
            r = bt.resumir(d).iloc[0]
            filas.append({"politica": nombre, "W": w, "z": z if z is not None else "sin z",
                          "nivel_servicio": r.nivel_servicio_global, "inventario_promedio_m": r.inventario_promedio_total_m,
                          "cobertura_dias": r.cobertura_agregada_dias, "dias_quiebre": r.dias_quiebre_medio_tela})
        print(f"W={w} z={z} listo")
    d, *_ = bt.correr(telas, [sim.Politica("RS_clasica", "RS", params=base)], inicio, fin, cfg, ultima)
    rs = bt.resumir(d).iloc[0]
    tabla = pd.DataFrame(filas)

    dif = tabla[tabla.politica == "difuso"]
    ok = dif[dif.inventario_promedio_m <= rs.inventario_promedio_total_m]
    if not ok.empty:
        mejor = ok.sort_values("nivel_servicio", ascending=False).iloc[0]
        regla = "mayor servicio con inventario <= (R,S)"
    else:
        ok = dif[dif.nivel_servicio >= rs.nivel_servicio_global]
        mejor = (ok if not ok.empty else dif).sort_values("inventario_promedio_m").iloc[0]
        regla = "menor inventario con servicio >= (R,S)"

    with pd.ExcelWriter(salida / "calibracion.xlsx") as w:
        tabla.to_excel(w, sheet_name="Combinaciones", index=False)
        pd.DataFrame([{"politica": "RS_clasica", "nivel_servicio": rs.nivel_servicio_global,
                       "inventario_promedio_m": rs.inventario_promedio_total_m,
                       "cobertura_dias": rs.cobertura_agregada_dias}]).to_excel(w, sheet_name="RS", index=False)

    fig, ax = plt.subplots(figsize=(6.5, 4.2))
    for pol, color, etiqueta in (("difuso", gr.PALETA[0], "Modelo difuso"), ("R_fijo_50", gr.GRIS, "Mismo modelo, R* = 50 %")):
        t = tabla[tabla.politica == pol]
        ax.scatter(t.inventario_promedio_m, t.nivel_servicio * 100, s=28, color=color, label=etiqueta, zorder=3)
    ax.scatter(rs.inventario_promedio_total_m, rs.nivel_servicio_global * 100, s=80, color=gr.PALETA[4],
               edgecolor="white", linewidth=1.5, label="Política (R,S) clásica", zorder=4)
    ax.scatter(mejor.inventario_promedio_m, mejor.nivel_servicio * 100, s=140, facecolor="none",
               edgecolor=gr.TEXTO, linewidth=1.5, label=f"Elegida: W={mejor.W}, z={mejor.z}", zorder=5)
    ax.set_xlabel("Inventario promedio total (m)  ← mejor")
    ax.set_ylabel("Nivel de servicio (%)  ↑ mejor")
    ax.set_title("Calibración: combinaciones de W y z", fontsize=10, loc="left")
    gr._estilo(ax)
    ax.legend(fontsize=7, frameon=False, loc="lower right")
    gr._guardar(fig, salida / "calibracion.png")

    print(f"\n(R,S) clásica: servicio {rs.nivel_servicio_global:.1%}, inventario {rs.inventario_promedio_total_m:,.0f} m")
    print(f"Elegida ({regla}): W = {mejor.W}, z = {mejor.z} → servicio {mejor.nivel_servicio:.1%}, "
          f"inventario {mejor.inventario_promedio_m:,.0f} m")
    print("Copia estos valores a 'parametros_modelo' de config_empresa.json y a backend/app/core/config.py.")


if __name__ == "__main__":
    main()
