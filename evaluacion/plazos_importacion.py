"""Plazo real de reposición: pedido → salida de China → Callao → almacén.

Lee las tablas transcritas de las hojas de pedido y de las facturas de importación
(carpeta datos_externos/, confidencial) y escribe:
  - resultados_empresa/plazos_reales.md
  - resultados_empresa/figuras/plazos_pedido.png

Uso:  python plazos_importacion.py
"""
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402

AQUI = Path(__file__).parent
EXT = AQUI / "datos_externos"
SALIDA = AQUI / "resultados_empresa"
ETAPAS = [("produccion", "Producción en China", "#257de0"), ("mar", "Tránsito marítimo", "#f47230"),
          ("aduana", "Aduana y traslado al almacén", "#00b894")]


def main():
    im = pd.read_csv(EXT / "importaciones.csv", parse_dates=["salida_china_etd", "llegada_callao_eta", "fecha_almacen"])
    im["mar"] = (im.llegada_callao_eta - im.salida_china_etd).dt.days
    im["aduana"] = (im.fecha_almacen - im.llegada_callao_eta).dt.days
    im["china_almacen"] = (im.fecha_almacen - im.salida_china_etd).dt.days

    pe = pd.read_csv(EXT / "pedidos_emparejados.csv", parse_dates=["fecha_pedido"])
    filas = []
    for _, r in pe.dropna(subset=["invoices", "fecha_pedido"]).iterrows():
        x = im[im.invoice == r.invoices.split("|")[0]].iloc[0]
        aduana = x.aduana if pd.notna(x.aduana) else im.aduana.median()  # aún no ingresa: mediana
        filas.append({"tela": r.tela.split(" (")[0], "fecha_pedido": r.fecha_pedido.date(),
                      "produccion": (x.salida_china_etd - r.fecha_pedido).days, "mar": x.mar, "aduana": aduana,
                      "aduana_estimada": pd.isna(x.aduana), "confianza": r.fecha_confianza})
    d = pd.DataFrame(filas)
    d["total"] = d.produccion + d.mar + d.aduana
    d = d.sort_values("total")

    (SALIDA / "figuras").mkdir(parents=True, exist_ok=True)
    fig, ax = plt.subplots(figsize=(7.5, 0.42 * len(d) + 1.4))
    izq = pd.Series(0.0, index=d.index)
    for col, nombre, colr in ETAPAS:
        ax.barh(d.tela, d[col], left=izq, color=colr, label=nombre, edgecolor="white", linewidth=2, height=0.6)
        izq += d[col]
    for y, (t, est) in enumerate(zip(d.total, d.aduana_estimada)):
        ax.text(t + 2, y, f"{t:.0f} d" + (" *" if est else ""), va="center", fontsize=8, color="#191919")
    ax.axvline(d.total.median(), color="#666666", linewidth=1, linestyle="--")
    ax.text(d.total.median() + 1, len(d) - 0.4, f"mediana {d.total.median():.0f} días", fontsize=8, color="#666666")
    ax.set_xlabel("Días desde el pedido")
    ax.set_title("Plazo real de reposición por pedido", fontsize=10, loc="left")
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.tick_params(labelsize=8)
    ax.grid(axis="x", color="#e6e6e6")
    ax.set_axisbelow(True)
    ax.legend(fontsize=7, frameon=False, loc="lower right")
    fig.text(0.01, 0.01, "* aún no ingresa al almacén: se usa la mediana de aduana y traslado", fontsize=7, color="#666666")
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(SALIDA / "figuras" / "plazos_pedido.png", dpi=200)

    L = ["# Plazo real de reposición", "",
         f"Envíos de China con fechas completas: {im.china_almacen.notna().sum()} (dic-2025 a nov-2026).", "",
         f"- Tránsito marítimo (salida de China → Callao): mediana {im.mar.median():.0f} días "
         f"(rango {im.mar.min():.0f}-{im.mar.max():.0f}).",
         f"- Aduana y traslado (Callao → almacén): mediana {im.aduana.median():.0f} días "
         f"(rango {im.aduana.min():.0f}-{im.aduana.max():.0f}).",
         f"- Salida de China → almacén: mediana {im.china_almacen.median():.0f} días.", "",
         f"Pedidos manuales emparejados con su factura: {len(d)}.", "",
         "| Tela | Pedido | Producción | Mar | Aduana | Total |", "|---|---|---:|---:|---:|---:|"]
    for _, r in d.iterrows():
        L.append(f"| {r.tela} | {r.fecha_pedido} | {r.produccion:.0f} | {r.mar:.0f} | "
                 f"{r.aduana:.0f}{' *' if r.aduana_estimada else ''} | {r.total:.0f} |")
    L += ["", f"Mediana pedido → almacén: **{d.total.median():.0f} días** (rango {d.total.min():.0f}-{d.total.max():.0f}). "
          "La parte que más varía es la producción en China.", "* estimado con la mediana."]
    (SALIDA / "plazos_reales.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L))


if __name__ == "__main__":
    main()
