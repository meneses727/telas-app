"""Figuras para el paper (PNG, 300 dpi). Cada política conserva siempre el
mismo color, en el orden fijo de la paleta."""
from datetime import timedelta
from pathlib import Path

import matplotlib
import matplotlib.ticker
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

PALETA = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647", "#191919"]
ORDEN = ["difuso_experta_estacional", "RS_clasica", "empresa_real", "difuso_experta", "politica_declarada_experta",
         "ablacion_R_fijo_50_estacional", "difuso_experta_ciclo_estacional", "difuso_experta_rotacion_estacional",
         "difuso_actual"]
TEXTO, TEXTO2, REJILLA, GRIS = "#191919", "#666666", "#e6e6e6", "#9c9c9c"
ETIQUETAS = {
    "difuso_experta_estacional": "Modelo propuesto (difuso + estacionalidad)",
    "difuso_experta": "Difuso sin estacionalidad", "difuso_actual": "Difuso (12 reglas iniciales)",
    "ablacion_R_fijo_50_estacional": "Sin difuso (R* = 50 %)",
    "RS_clasica": "Política (R,S) clásica", "empresa_real": "Compras reales de la empresa",
    "politica_declarada_experta": "Regla declarada por la experta",
    "difuso_experta_ciclo_estacional": "+ ciclo de vida (K-Means)",
    "difuso_experta_rotacion_estacional": "+ regla de baja rotación",
}


def color(pol: str) -> str:
    return PALETA[ORDEN.index(pol) % len(PALETA)] if pol in ORDEN else PALETA[-1]


def _estilo(ax):
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(GRIS)
    ax.tick_params(colors=TEXTO2, labelsize=8)
    ax.grid(True, color=REJILLA, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.title.set_color(TEXTO)
    ax.xaxis.label.set_color(TEXTO2)
    ax.yaxis.label.set_color(TEXTO2)


def _guardar(fig, ruta):
    fig.tight_layout()
    fig.savefig(ruta, dpi=300, facecolor="white")
    plt.close(fig)


def frontera(carpeta, resumen, curva, principal):
    fig, ax = plt.subplots(figsize=(6.5, 4.2))
    if not curva.empty:
        ax.plot(curva.inventario_promedio_total_m, curva.nivel_servicio_global * 100, color=GRIS,
                linewidth=1.5, marker="o", markersize=5, zorder=2, label="Mismo modelo con R* fijo")
        for _, c in curva.iloc[[0, -1]].iterrows():  # solo los extremos, para no encimar
            ax.annotate(f"R*={c.R_fijo_pct:g}%", (c.inventario_promedio_total_m, c.nivel_servicio_global * 100),
                        textcoords="offset points", xytext=(4, -13), fontsize=7, color=TEXTO2)
    for _, r in resumen.iterrows():
        ax.scatter(r.inventario_promedio_total_m, r.nivel_servicio_global * 100, s=70, color=color(r.politica),
                   edgecolor="white", linewidth=1.5, zorder=3, label=ETIQUETAS.get(r.politica, r.politica))
    ax.set_xlabel("Inventario promedio total (m)  ← mejor")
    ax.set_ylabel("Nivel de servicio (%)  ↑ mejor")
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.margins(y=0.1)
    ax.set_title("Servicio frente a inventario por política", fontsize=10, loc="left")
    _estilo(ax)
    ax.legend(fontsize=7, frameon=False, loc="lower right")
    _guardar(fig, carpeta / "frontera_servicio_inventario.png")


def metricas(carpeta, resumen):
    cols = [("nivel_servicio_global", "Nivel de servicio (%)", 100),
            ("dias_quiebre_medio_tela", "Días con quiebre (media por tela)", 1),
            ("inventario_promedio_total_m", "Inventario promedio total (m)", 1),
            ("dias_sobrestock_medio_tela", "Días en sobrestock (media por tela)", 1)]
    fig, axes = plt.subplots(1, 4, figsize=(11, 3.2), sharey=True)
    nombres = [ETIQUETAS.get(p, p) for p in resumen.politica]
    for ax, (c, titulo, k) in zip(axes, cols):
        vals = resumen[c] * k
        ax.barh(nombres, vals, color=[color(p) for p in resumen.politica], height=0.6)
        for y, v in enumerate(vals):
            ax.text(v, y, f" {v:,.1f}", va="center", fontsize=7, color=TEXTO)
        ax.set_title(titulo, fontsize=8, loc="left")
        ax.invert_yaxis() if ax is axes[0] else None
        _estilo(ax)
        ax.grid(axis="y", visible=False)
    _guardar(fig, carpeta / "metricas_por_politica.png")


def sensibilidad(carpeta, sens):
    if sens.empty:
        return
    sens = sens[pd.to_numeric(sens.valor, errors="coerce").notna() | sens.valor.isna()]
    sens = sens[sens.parametro != "columna_lote"]
    params = list(sens.parametro.unique())
    nombres = {"margen_h_dias": "Margen H (días)", "ventana_consumo_dias": "Ventana W (días)",
               "factor_plazo": "Error en el plazo (factor)",
               "inventario_inicial_cobertura_dias": "Stock inicial (días)"}
    fig, axes = plt.subplots(2, len(params), figsize=(3.2 * len(params), 5), squeeze=False)
    for j, par in enumerate(params):
        d = sens[sens.parametro == par]
        for i, (c, lab, k) in enumerate([("nivel_servicio_global", "Nivel de servicio (%)", 100),
                                         ("inventario_promedio_total_m", "Inventario promedio (m)", 1)]):
            ax = axes[i][j]
            ax.plot(d.valor, d[c] * k, color=PALETA[0], linewidth=2, marker="o", markersize=5)
            ax.set_xlabel(nombres.get(par, par))
            if j == 0:
                ax.set_ylabel(lab)
            _estilo(ax)
    fig.suptitle("Sensibilidad del modelo principal (un parámetro a la vez)", fontsize=10, x=0.02, ha="left", color=TEXTO)
    _guardar(fig, carpeta / "sensibilidad.png")


def distribucion_r(carpeta, dec):
    if "R_pct" not in dec:
        return
    fig, ax = plt.subplots(figsize=(6, 3.4))
    for pol in ("difuso_experta_estacional", "difuso_experta"):
        v = dec[(dec.politica == pol)]["R_pct"].dropna()
        if not v.empty:
            ax.hist(v, bins=range(0, 105, 5), color=color(pol), alpha=0.6, label=ETIQUETAS[pol],
                    edgecolor="white", linewidth=1)
    ax.set_xlabel("R* recomendado por el motor (%)")
    ax.set_ylabel("Decisiones")
    ax.set_title("Distribución de la salida del motor difuso", fontsize=10, loc="left")
    _estilo(ax)
    ax.legend(fontsize=7, frameon=False)
    _guardar(fig, carpeta / "distribucion_R.png")


def trayectoria(carpeta, series, telas, resumen):
    tela = max(telas, key=lambda t: sum(t.ventas_dia.values()))
    fig, ax = plt.subplots(figsize=(7, 4.4))
    for pol in resumen.politica:
        s = series.get((pol, tela.codigo))
        if s:
            ax.plot([x[0] for x in s], [x[1] for x in s], color=color(pol), linewidth=1.6,
                    label=ETIQUETAS.get(pol, pol))
    inicio = next(iter(series.values()))[0][0]
    ax.axvline(inicio + timedelta(days=tela.plazo_dias), color=GRIS, linestyle="--", linewidth=1)
    ax.text(inicio + timedelta(days=tela.plazo_dias), ax.get_ylim()[1], " inicio de la evaluación",
            fontsize=7, color=TEXTO2, va="top")
    ax.set_ylabel("Stock (m)")
    ax.set_title(f"Stock simulado de la tela {tela.codigo} (la de mayor venta)", fontsize=10, loc="left")
    _estilo(ax)
    ax.legend(fontsize=7, frameon=False, ncol=3, loc="upper center", bbox_to_anchor=(0.5, -0.22))
    fig.autofmt_xdate()
    _guardar(fig, carpeta / "trayectoria_ejemplo.png")


def todas(carpeta: Path, resumen, curva, sens, dec, series, principal, telas):
    frontera(carpeta, resumen, curva, principal)
    metricas(carpeta, resumen)
    sensibilidad(carpeta, sens)
    distribucion_r(carpeta, dec)
    trayectoria(carpeta, series, telas, resumen)
