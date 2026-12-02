"""Evaluación del modelo como MODELO (backtesting offline, sin el sistema web).

Uso (desde la carpeta evaluacion/):
    python backtest.py                      # usa config_evaluacion.json
    python backtest.py mi_config.json

Lee los Excel/CSV de la carpeta de datos, simula el inventario día a día con
cada política y guarda en la carpeta de resultados:
  - resultados_evaluacion.xlsx  (todas las tablas)
  - figuras/*.png               (300 dpi, listas para el paper)
  - resumen.md                  (las cifras clave en texto)
"""
import json
import sys
import warnings
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from scipy import stats

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI.parent / "backend"))  # usa el MISMO núcleo que el sistema

from app.modelo import mineria as mn  # noqa: E402
from app.modelo import ciclo_vida as cv  # noqa: E402
from app.modelo.parametros import ParametrosModelo  # noqa: E402
import simulador as sim  # noqa: E402
import graficos  # noqa: E402

warnings.filterwarnings("ignore", category=RuntimeWarning)


# ------------------------------------------------------------------ lectura
def _leer(carpeta: Path, nombre: str, obligatorio=True) -> pd.DataFrame | None:
    for ext in (".xlsx", ".xls", ".csv"):
        f = carpeta / f"{nombre}{ext}"
        if f.exists():
            df = pd.read_csv(f) if ext == ".csv" else pd.read_excel(f)
            df.columns = [str(c).strip().lower() for c in df.columns]
            return df
    if obligatorio:
        raise SystemExit(f"Falta el archivo '{nombre}.xlsx' o '{nombre}.csv' en {carpeta}")
    return None


def _fechas(serie):
    return pd.to_datetime(serie, dayfirst=False, errors="coerce").dt.date


def cargar_telas(cfg: dict, avisos: list) -> tuple[list[sim.Tela], date]:
    carpeta = (AQUI / cfg["carpeta_datos"]).resolve()
    inicio = date.fromisoformat(cfg["inicio_prueba"])
    cat = _leer(carpeta, "catalogo")
    ven = _leer(carpeta, "ventas")
    inv = _leer(carpeta, "inventario_inicial")
    com = _leer(carpeta, "compras", obligatorio=False)

    ven["fecha"] = _fechas(ven["fecha"])
    ven["metros"] = pd.to_numeric(ven["metros"], errors="coerce")
    malas = ven["fecha"].isna() | ven["metros"].isna()
    if malas.any():
        avisos.append(f"Se descartaron {int(malas.sum())} filas de ventas con fecha o metros inválidos.")
    ven = ven[~malas]
    ven["codigo_tela"] = ven["codigo_tela"].astype(str).str.strip()
    ultima_fecha = max(ven["fecha"])

    inv["fecha_corte"] = _fechas(inv["fecha_corte"])
    inv["codigo_tela"] = inv["codigo_tela"].astype(str).str.strip()
    if com is not None:
        for c in ("fecha_pedido", "fecha_llegada"):
            com[c] = _fechas(com[c])
        com["codigo_tela"] = com["codigo_tela"].astype(str).str.strip()

    telas = []
    for _, fila in cat.iterrows():
        cod = str(fila["codigo_tela"]).strip()
        plazo = int(fila.get("plazo_dias", 60) or 60)
        v = ven[ven["codigo_tela"] == cod]
        if v.empty:
            avisos.append(f"{cod}: sin ventas, se omite.")
            continue
        ventas_dia = v.groupby("fecha")["metros"].sum().to_dict()
        i = inv[inv["codigo_tela"] == cod].sort_values("fecha_corte")
        i = i[i["fecha_corte"] <= inicio]
        if i.empty:
            avisos.append(f"{cod}: sin inventario con fecha de corte <= inicio de la prueba, se omite.")
            continue
        snap = i.iloc[-1]
        corte = snap["fecha_corte"]
        compras = []
        if com is not None:
            c = com[com["codigo_tela"] == cod]
            compras = [(r.fecha_pedido, r.fecha_llegada, float(r.metros)) for r in c.itertuples()]

        # Lleva el inventario desde la fecha de corte hasta el inicio de la prueba.
        stock = float(snap["stock_metros"])
        d = corte + timedelta(days=1)
        while d < inicio:
            stock += sum(m for _, fl, m in compras if fl == d)
            stock = max(0.0, stock - ventas_dia.get(d, 0.0))
            d += timedelta(days=1)

        cobertura_ini = cfg.get("inventario_inicial_cobertura_dias")
        if cobertura_ini is not None:
            # Condición inicial común: venta diaria promedio de los N días previos × cobertura.
            n = int(cfg.get("inventario_inicial_ventana_dias", 365))
            prom = sum(m for f, m in ventas_dia.items() if inicio - timedelta(days=n) <= f < inicio) / n
            stock = prom * float(cobertura_ini)

        llegadas = {}
        if cobertura_ini is not None:
            pass  # sin pedidos en tránsito: todas las políticas parten igual
        elif com is not None:
            for fp, fl, m in compras:
                if fp < inicio <= fl:
                    llegadas[fl] = llegadas.get(fl, 0.0) + m
        elif "en_transito_metros" in snap and float(snap.get("en_transito_metros") or 0) > 0:
            fl = inicio + timedelta(days=plazo // 2)
            llegadas[fl] = float(snap["en_transito_metros"])
            avisos.append(f"{cod}: sin archivo de compras; lo que está en tránsito se asume que llega el {fl}.")

        tipo = str(fila.get("tipo", "lisa") or "lisa").strip().lower()
        lote = float(fila.get(cfg.get("columna_lote", "lote_minimo"), 0) or 0)
        telas.append(sim.Tela(cod, str(fila.get("nombre", cod)), float(fila["metros_por_rollo"]), plazo,
                              ventas_dia, mn.HistorialVentas(ventas_dia.items()), stock, llegadas, compras,
                              tipo=tipo if tipo in ("lisa", "estampada") else "lisa", lote_minimo=lote))
    return telas, ultima_fecha


# --------------------------------------------------------------- ejecución
def correr(telas, politicas, inicio, fin, cfg, ultima_fecha):
    filas, decisiones, series, wape = [], [], {}, {}
    sesgo = {}
    for pol in politicas:
        e_tot = r_tot = p_tot = 0.0
        for tela in telas:
            res = sim.simular(tela, pol, inicio, fin, cfg)
            m = sim.metricas(tela, res, inicio + timedelta(days=tela.plazo_dias), cfg["umbral_sobrestock_dias"])
            if m is None:
                continue
            filas.append({"politica": pol.nombre, **m})
            decisiones += res["decisiones"]
            series[(pol.nombre, tela.codigo)] = res["serie"]
            e, r, pr = sim.wape_pronostico(tela, res["decisiones"], ultima_fecha)
            e_tot, r_tot, p_tot = e_tot + e, r_tot + r, p_tot + pr
        wape[pol.nombre] = e_tot / r_tot if r_tot > 0 else np.nan
        sesgo[pol.nombre] = p_tot / r_tot if r_tot > 0 else np.nan
    return pd.DataFrame(filas), pd.DataFrame(decisiones), series, {"wape": wape, "sesgo": sesgo}


def resumir(df: pd.DataFrame, wape: dict | None = None) -> pd.DataFrame:
    g = df.groupby("politica", sort=False)
    out = pd.DataFrame({
        "nivel_servicio_global": g["atendida_m"].sum() / g["demanda_m"].sum(),
        "nivel_servicio_medio_tela": g["nivel_servicio"].mean(),
        "dias_quiebre_medio_tela": g["dias_quiebre"].mean(),
        "metros_perdidos_total": g["perdida_m"].sum(),
        "inventario_promedio_total_m": g["inventario_promedio_m"].sum(),
        "cobertura_agregada_dias": g["inventario_promedio_m"].sum() / (g["demanda_m"].sum() / g["dias_evaluados"].mean()),
        "cobertura_mediana_dias": g["cobertura_promedio_dias"].median(),
        "dias_sobrestock_medio_tela": g["dias_sobrestock"].mean(),
        "metros_pedidos_total": g["metros_pedidos"].sum(),
        "pedidos_total": g["n_pedidos"].sum(),
        "telas": g["tela"].nunique(),
    })
    if wape is not None:
        out["WAPE_pronostico_horizonte"] = pd.Series(wape["wape"])
        # Sesgo (Mean Forecast Bias): pronóstico total / venta real total. 1 = sin sesgo;
        # > 1 sobrepronostica (compra de más), < 1 subpronostica.
        out["sesgo_pronostico_MFB"] = pd.Series(wape["sesgo"])
    return out.reset_index()


def estadistica(df: pd.DataFrame, principal: str, alfa: float) -> pd.DataFrame:
    """Wilcoxon pareado por tela (principal vs cada política) con corrección de
    Holm, y Friedman entre todas las políticas."""
    filas = []
    metricas_eval = {"nivel_servicio": "mayor es mejor", "dias_quiebre": "menor es mejor",
                     "inventario_promedio_m": "menor es mejor", "dias_sobrestock": "menor es mejor"}
    base = df[df["politica"] == principal].set_index("tela")
    for met, sentido in metricas_eval.items():
        pruebas = []
        for otra in df["politica"].unique():
            if otra == principal:
                continue
            o = df[df["politica"] == otra].set_index("tela")
            comunes = base.index.intersection(o.index)
            a, b = base.loc[comunes, met].astype(float), o.loc[comunes, met].astype(float)
            ok = a.notna() & b.notna()
            a, b, comunes = a[ok], b[ok], comunes[ok.values]
            dif = a - b
            try:
                pval = stats.wilcoxon(a, b, zero_method="wilcox").pvalue if (dif != 0).any() and len(comunes) >= 6 else np.nan
            except ValueError:
                pval = np.nan
            pruebas.append({"metrica": met, "sentido": sentido, "comparacion": f"{principal} vs {otra}",
                            "n_telas": len(comunes), "mediana_principal": a.median(), "mediana_otra": b.median(),
                            "mediana_diferencia": dif.median(), "p_wilcoxon": pval})
        # Holm
        ps = [(i, x["p_wilcoxon"]) for i, x in enumerate(pruebas) if not np.isnan(x["p_wilcoxon"])]
        ps.sort(key=lambda t: t[1])
        k = len(ps)
        maximo = 0.0
        for rango, (i, pv) in enumerate(ps):
            maximo = max(maximo, min(1.0, (k - rango) * pv))
            pruebas[i]["p_holm"] = maximo
        for x in pruebas:
            x.setdefault("p_holm", np.nan)
            x["significativo"] = bool(x["p_holm"] < alfa) if not np.isnan(x["p_holm"]) else None
        filas += pruebas

        tabla = df.pivot_table(index="tela", columns="politica", values=met).dropna()
        if tabla.shape[1] >= 3 and tabla.shape[0] >= 6:
            try:
                fr = stats.friedmanchisquare(*[tabla[c] for c in tabla.columns])
                filas.append({"metrica": met, "sentido": sentido, "comparacion": "Friedman (todas)",
                              "n_telas": tabla.shape[0], "p_wilcoxon": fr.pvalue})
            except ValueError:
                pass
    return pd.DataFrame(filas)


def main():
    ruta_cfg = Path(sys.argv[1]) if len(sys.argv) > 1 else AQUI / "config_evaluacion.json"
    cfg = json.loads(Path(ruta_cfg).read_text(encoding="utf-8"))
    salida = (AQUI / cfg["carpeta_resultados"]).resolve()
    (salida / "figuras").mkdir(parents=True, exist_ok=True)
    inicio, fin = date.fromisoformat(cfg["inicio_prueba"]), date.fromisoformat(cfg["fin_prueba"])
    p = ParametrosModelo(**cfg["parametros_modelo"])
    principal_base = cfg["base_reglas_principal"]
    principal = cfg.get("politica_principal", f"difuso_{principal_base}")
    avisos: list[str] = []

    telas, ultima_fecha = cargar_telas(cfg, avisos)
    if not telas:
        raise SystemExit("No hay telas evaluables. Revisa los avisos: " + " | ".join(avisos))
    if ultima_fecha < fin:
        avisos.append(f"Las ventas terminan el {ultima_fecha}; la prueba se recorta a esa fecha.")
        fin = ultima_fecha
    for t in telas:
        if inicio + timedelta(days=t.plazo_dias) > fin:
            avisos.append(f"{t.codigo}: el plazo ({t.plazo_dias} días) es mayor que el periodo de prueba; no se evalúa.")
    dias_eval = [(fin - (inicio + timedelta(days=t.plazo_dias))).days + 1 for t in telas]
    if np.median(dias_eval) < 45:
        avisos.append(f"Ventana de evaluación corta (mediana {int(np.median(dias_eval))} días tras descontar el plazo). "
                      "Los resultados son indicativos; amplíen el periodo de prueba si pueden.")
    meses = [mn.indice_estacional(t.historial, inicio - timedelta(days=1))["meses_completos"] for t in telas]
    if max(meses) < p.meses_minimos_estacionalidad:
        avisos.append(f"Historial antes de la prueba: {max(meses)} meses completos (< {p.meses_minimos_estacionalidad}). "
                      "El índice estacional POR COLOR queda neutro (se necesitan 2 años). Las políticas con sufijo _estacional usan "
                      "el índice de la venta TOTAL de la empresa, que sí tiene más de 12 meses.")

    nombres = list(cfg["politicas"])
    if max(meses) < p.meses_minimos_estacionalidad and "sin_estacionalidad" in nombres:
        nombres.remove("sin_estacionalidad")  # sería idéntica al modelo principal
    if not any(t.compras_reales for t in telas) and "empresa_real" in nombres:
        nombres.remove("empresa_real")
        avisos.append("No hay archivo de compras: no se compara con las decisiones reales de la empresa.")
    if principal not in nombres:
        nombres.insert(0, principal)
    if not any(t.lote_minimo for t in telas) and "politica_declarada_experta" in nombres:
        nombres.remove("politica_declarada_experta")
        avisos.append("El catálogo no tiene lote_minimo: no se simula la política declarada por la experta.")
    politicas = []
    seg, resumen_seg = None, pd.DataFrame()
    hist_empresa = None
    ruta_tot = Path(cfg.get("carpeta_datos", "datos_empresa"))
    ruta_tot = (ruta_tot if ruta_tot.is_absolute() else AQUI / ruta_tot) / "ventas_totales_empresa.xlsx"
    for n_completo in nombres:
        n, p_n, usa_est = n_completo, p, False
        while True:  # sufijos: _rotacion (baja rotación) y _estacional (índice de la empresa)
            if n.endswith("_rotacion"):
                n, p_n = n[: -len("_rotacion")], p_n.con(cobertura_maxima_lote_dias=float(cfg.get("cobertura_maxima_lote_dias", 180)))
            elif n.endswith("_estacional"):
                n, usa_est = n[: -len("_estacional")], True
            else:
                break
        if usa_est and hist_empresa is None:
            if not ruta_tot.exists():
                raise SystemExit(f"Falta {ruta_tot}: vuelve a correr preparar_datos_empresa.py")
            tot = pd.read_excel(ruta_tot)
            hist_empresa = mn.HistorialVentas(zip(pd.to_datetime(tot.fecha).dt.date, tot.metros))
        if n.endswith("_ciclo"):
            if seg is None:
                sc = cfg["segmentacion"]
                seg, filas_seg = cv.entrenar({t.codigo: t.historial for t in telas}, date.fromisoformat(sc["desde"]),
                                             date.fromisoformat(sc["corte"]), p.ventana_consumo_dias, int(sc.get("k", 4)))
                if date.fromisoformat(sc["corte"]) >= inicio:
                    avisos.append("El corte de la segmentación no es anterior a la prueba: habría fuga de información.")
                resumen_seg = pd.DataFrame(filas_seg)
                (salida / "segmentacion_ciclo_vida.json").write_text(json.dumps(seg.a_dict(), indent=2, ensure_ascii=False), encoding="utf-8")
            pol = sim.politica_por_nombre(n[: -len("_ciclo")], principal_base, p_n)
            pol.nombre, pol.segmentador = n_completo, seg
            pol.historial_estacional = hist_empresa if usa_est else None
            politicas.append(pol)
        else:
            pol = sim.politica_por_nombre(n, principal_base, p_n)
            pol.nombre = n_completo
            pol.historial_estacional = hist_empresa if usa_est else None
            politicas.append(pol)

    hist_pr = next((x.historial_estacional for x in politicas if x.nombre == principal), None)
    print(f"Telas evaluadas: {len(telas)} | prueba {inicio} a {fin} | políticas: {', '.join(nombres)}")
    df, dec, series, wape = correr(telas, politicas, inicio, fin, cfg, ultima_fecha)
    resumen = resumir(df, wape)

    # Curva de R* fijo (ablación completa): ¿el difuso queda por encima de la curva?
    curva = []
    for r in cfg.get("curva_R_fijo", []):
        pol = sim.Politica(f"R_fijo_{r}", "modelo", principal_base,
                           p.con(pct_reposicion_fijo=float(r), no_pedir_si_cae=principal_base == "experta"), historial_estacional=hist_pr)
        d, *_ = correr(telas, [pol], inicio, fin, cfg, ultima_fecha)
        curva.append({"R_fijo_pct": r, **resumir(d).iloc[0].drop("politica").to_dict()})
    curva = pd.DataFrame(curva)

    # Sensibilidad (un parámetro a la vez, sobre el modelo principal)
    sens = []
    for parametro, valores in cfg.get("sensibilidad", {}).items():
        for v in valores:
            if parametro == "columna_lote":
                telas_v, _ = cargar_telas({**cfg, parametro: v}, [])
                d, _, _, w = correr(telas_v, [sim.Politica(principal, "modelo", principal_base,
                                                            p.con(no_pedir_si_cae=principal_base == "experta"), historial_estacional=hist_pr)],
                                    inicio, fin, cfg, ultima_fecha)
                sens.append({"parametro": parametro, "valor": v, **resumir(d, w).iloc[0].drop("politica").to_dict()})
                continue
            if parametro == "inventario_inicial_cobertura_dias":
                telas_v, _ = cargar_telas({**cfg, parametro: v}, [])
                d, _, _, w = correr(telas_v, [sim.Politica(principal, "modelo", principal_base,
                                                            p.con(no_pedir_si_cae=principal_base == "experta"), historial_estacional=hist_pr)],
                                    inicio, fin, cfg, ultima_fecha)
                sens.append({"parametro": parametro, "valor": v, **resumir(d, w).iloc[0].drop("politica").to_dict()})
                continue
            p_pr = p.con(no_pedir_si_cae=principal_base == "experta")
            if parametro == "factor_plazo":
                pol = sim.Politica(principal, "modelo", principal_base, p_pr, factor_plazo=float(v), historial_estacional=hist_pr)
            else:
                tipo = type(getattr(p, parametro)) if getattr(p, parametro) is not None else float
                pol = sim.Politica(principal, "modelo", principal_base, p_pr.con(**{parametro: None if v is None else tipo(v)}),
                                  historial_estacional=hist_pr)
            d, _, _, w = correr(telas, [pol], inicio, fin, cfg, ultima_fecha)
            sens.append({"parametro": parametro, "valor": v, **resumir(d, w).iloc[0].drop("politica").to_dict()})
    sens = pd.DataFrame(sens)

    est = estadistica(df, principal, cfg["alfa"])

    supuestos = pd.DataFrame(
        [("Inicio de la prueba", str(inicio)), ("Fin de la prueba", str(fin)),
         ("Telas evaluadas", len(df["tela"].unique())), ("Base principal", principal_base),
         ("Ventana de evaluación", "desde inicio + plazo de cada tela hasta el fin"),
         ("Demanda", "venta registrada (si hubo quiebres reales, está censurada)"),
         ("Percepción del planificador", "no se usa en el backtesting (no hay registros históricos)"),
         ("Compras", "en rollos enteros; llegan con el plazo real del catálogo"),
         ("Inventario inicial", "archivo inventario_inicial" if cfg.get("inventario_inicial_cobertura_dias") is None
          else f"condición común: venta diaria de los {cfg.get('inventario_inicial_ventana_dias', 365)} días previos × {cfg['inventario_inicial_cobertura_dias']} días")]
        + [(f"parámetro {k}", v) for k, v in cfg["parametros_modelo"].items()]
        + [("Aviso", a) for a in avisos],
        columns=["concepto", "valor"])

    xlsx = salida / "resultados_evaluacion.xlsx"
    with pd.ExcelWriter(xlsx) as w:
        resumen.to_excel(w, sheet_name="Resumen", index=False)
        df.to_excel(w, sheet_name="Por tela", index=False)
        est.to_excel(w, sheet_name="Estadistica", index=False)
        curva.to_excel(w, sheet_name="Curva R fijo", index=False)
        sens.to_excel(w, sheet_name="Sensibilidad", index=False)
        dec.to_excel(w, sheet_name="Decisiones", index=False)
        if not resumen_seg.empty:
            resumen_seg.to_excel(w, sheet_name="Ciclo de vida", index=False)
            pd.DataFrame([seg.diagnostico]).to_excel(w, sheet_name="Ciclo de vida", index=False, startrow=len(resumen_seg) + 2)
        supuestos.to_excel(w, sheet_name="Supuestos y avisos", index=False)

    graficos.todas(salida / "figuras", resumen, curva, sens, dec, series, principal, telas)
    escribir_resumen(salida / "resumen.md", resumen, curva, est, dec, principal, avisos, p)
    print(f"Listo. Resultados en {salida}")
    for a in avisos:
        print("AVISO:", a)


def escribir_resumen(ruta, resumen, curva, est, dec, principal, avisos, p):
    r = resumen.set_index("politica")
    L = ["# Resumen automático del backtesting", ""]
    L.append("| Política | Nivel de servicio | Días con quiebre (media por tela) | Inventario promedio total (m) | Cobertura (días de venta) | Días en sobrestock (media) | Metros pedidos | WAPE pronóstico | Sesgo (MFB) |")
    L.append("|---|---|---|---|---|---|---|---|---|")
    for pol, x in r.iterrows():
        L.append(f"| {pol} | {x.nivel_servicio_global:.1%} | {x.dias_quiebre_medio_tela:.1f} | {x.inventario_promedio_total_m:,.0f} | {x.cobertura_agregada_dias:.0f} | "
                 f"{x.dias_sobrestock_medio_tela:.1f} | {x.metros_pedidos_total:,.0f} | "
                 f"{'' if pd.isna(x.WAPE_pronostico_horizonte) else f'{x.WAPE_pronostico_horizonte:.1%}'} | "
                 f"{'' if pd.isna(x.sesgo_pronostico_MFB) else f'{x.sesgo_pronostico_MFB:.2f}'} |")
    L.append("")
    dm = dec[(dec["politica"] == principal) & dec["R_pct"].notna()] if "R_pct" in dec else pd.DataFrame()
    if not dm.empty:
        rmin, rmax = dm["R_pct"].min(), dm["R_pct"].max()
        L.append(f"**Aporte de la lógica difusa.** En {principal}, R* varió entre {rmin:.1f} % y {rmax:.1f} % "
                 f"(mediana {dm['R_pct'].median():.1f} %). Con H = {p.margen_h_dias:g} días, eso cambia el margen "
                 f"a la llegada entre {rmin / 100 * p.margen_h_dias:.1f} y {rmax / 100 * p.margen_h_dias:.1f} días de consumo.")
        L.append("")
    if not curva.empty and principal in r.index:
        x = r.loc[principal]
        c = curva.sort_values("inventario_promedio_total_m")
        servicio_curva = float(np.interp(x.inventario_promedio_total_m, c.inventario_promedio_total_m,
                                         c.nivel_servicio_global))
        brecha = (x.nivel_servicio_global - servicio_curva) * 100
        if abs(brecha) < 0.5:
            L.append(f"**Ablación:** con el mismo inventario promedio, la diferencia entre el modelo difuso y la curva de R* "
                     f"fijo es de {brecha:+.2f} puntos de nivel de servicio: el punto queda prácticamente SOBRE la curva. "
                     "La lógica difusa no cambia el resultado de forma relevante frente a una política fija bien elegida.")
        elif brecha >= 0:
            L.append(f"**Ablación:** con el mismo inventario promedio, el modelo difuso logra {brecha:.2f} puntos MÁS de "
                     "nivel de servicio que la curva de R* fijo (interpolada). La lógica difusa aporta: el punto queda "
                     "por encima de la curva en la figura frontera.")
        else:
            L.append(f"**Ablación:** con el mismo inventario promedio, un R* fijo bien elegido logra {-brecha:.2f} puntos más "
                     "de nivel de servicio que el modelo difuso (el punto queda por debajo de la curva). En estos datos la "
                     "lógica difusa no aporta sobre una política fija; revisen reglas, conjuntos o el margen H.")
        L.append("")
    sig = est[(est.get("significativo") == True)] if "significativo" in est else pd.DataFrame()  # noqa: E712
    L.append(f"**Pruebas estadísticas:** {len(sig)} comparaciones significativas tras Holm (ver hoja Estadistica).")
    if avisos:
        L += ["", "## Avisos"] + [f"- {a}" for a in avisos]
    Path(ruta).write_text("\n".join(L), encoding="utf-8")


if __name__ == "__main__":
    main()
