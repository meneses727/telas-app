"""Simulador de inventario día a día para el backtesting.

Para cada tela y cada política:
  - cada día llegan los pedidos programados para ese día;
  - cada `ciclo` semanas (desde el inicio de la prueba) la política decide
    cuánto pedir usando SOLO las ventas hasta el día anterior;
  - la venta real del día se atiende con el stock disponible; lo que no se
    puede atender es venta perdida (quiebre).

Supuesto clave (debe declararse en el paper): la venta histórica registrada se
usa como demanda. Si en la realidad hubo quiebres, la demanda verdadera fue
mayor (demanda censurada) y el nivel de servicio de TODAS las políticas está
algo sobreestimado por igual.
"""
import math
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from app.modelo import mineria as mn
from app.modelo.config_difusa import BASES
from app.modelo.parametros import ParametrosModelo
from app.modelo.politica import recomendar


@dataclass
class Tela:
    codigo: str
    nombre: str
    m_por_rollo: float
    plazo_dias: int
    ventas_dia: dict            # date -> metros (venta total del día)
    historial: mn.HistorialVentas
    stock_inicial: float        # al inicio de la prueba
    llegadas_iniciales: dict    # date -> metros (pedidos hechos antes del inicio)
    compras_reales: list = field(default_factory=list)  # [(fecha_pedido, fecha_llegada, metros)]
    tipo: str = "lisa"          # lisa | estampada (elige la base de reglas validada)
    lote_minimo: float = 0.0    # pedido mínimo al proveedor (m)


@dataclass
class Politica:
    nombre: str
    tipo: str                   # "modelo" | "RS" | "sQ" | "empresa"
    base: str = "actual"
    params: ParametrosModelo = ParametrosModelo()
    factor_plazo: float = 1.0   # sensibilidad: el modelo cree que el plazo es plazo × factor
    historial_estacional: object = None  # venta total de la empresa para el índice estacional
    segmentador: object = None  # minería de datos: ciclo de vida de cada color


def politica_por_nombre(nombre: str, base_principal: str, p: ParametrosModelo) -> Politica:
    if nombre == "difuso_actual":
        return Politica(nombre, "modelo", "actual", p)
    if nombre == "difuso_extendida":
        return Politica(nombre, "modelo", "extendida", p)
    if nombre == "difuso_experta":
        return Politica(nombre, "modelo", "experta", p.con(no_pedir_si_cae=True))
    if nombre == "politica_declarada_experta":
        return Politica(nombre, "sQ", params=p)
    if nombre.startswith("ablacion_R_fijo_"):
        pa = p.con(pct_reposicion_fijo=float(nombre.rsplit("_", 1)[1]), no_pedir_si_cae=base_principal == "experta")
        return Politica(nombre, "modelo", base_principal, pa)
    if nombre == "sin_estacionalidad":
        return Politica(nombre, "modelo", base_principal, p.con(usar_estacionalidad=False))
    if nombre == "RS_clasica":
        return Politica(nombre, "RS", params=p)
    if nombre == "empresa_real":
        return Politica(nombre, "empresa", params=p)
    raise ValueError(f"Política desconocida: {nombre}")


def _decision_rs(tela: Tela, t: date, posicion: float, p: ParametrosModelo, z: float, ventana: int):
    """Política (R, S) clásica de revisión periódica:
    S = μ·(L+R) + z·σ·√(L+R), con μ y σ de la venta diaria de los últimos días."""
    ref = t - timedelta(days=1)
    diarias = np.array([tela.ventas_dia.get(ref - timedelta(days=i), 0.0) for i in range(ventana)])
    lr = tela.plazo_dias + 7 * p.ciclo_pedido_semanas
    mu, sigma = float(diarias.mean()), float(diarias.std(ddof=1)) if ventana > 1 else 0.0
    s_obj = mu * lr + z * sigma * math.sqrt(lr)
    return max(0.0, s_obj - posicion), mu * (tela.plazo_dias + p.dias_hasta_siguiente_pedido)


def _decision_sq(tela: Tela, t: date, posicion: float, p: ParametrosModelo):
    """Política que declaró la jefa de planificación: cuando el color se va a
    agotar antes de que llegue el siguiente pedido, se pide UN lote fijo
    (20 000 m perla y negro, 8 000 m otros colores, 30 000 m por diseño); si el
    color tiene stock suficiente o su venta está cayendo, no se pide."""
    ref = t - timedelta(days=1)
    consumo = tela.historial.total(ref - timedelta(days=p.ventana_consumo_dias), ref) / p.ventana_consumo_dias
    if consumo <= 0:
        return 0.0, 0.0
    horizonte = tela.plazo_dias + 7 * p.ciclo_pedido_semanas
    reciente = tela.historial.total(ref - timedelta(days=30), ref)
    previo = tela.historial.total(ref - timedelta(days=60), ref - timedelta(days=30))
    cae = previo > 0 and (reciente - previo) / previo < -mn.UMBRAL_TENDENCIA
    # "si observo que ya hay muchos colores sin stock, suelo pedir esos colores":
    # se pide cuando el stock no alcanza hasta que llegaría este pedido.
    se_agota = posicion < consumo * tela.plazo_dias
    q = float(tela.lote_minimo or 0) if (se_agota and not cae) else 0.0
    return q, consumo * (tela.plazo_dias + p.dias_hasta_siguiente_pedido)


def simular(tela: Tela, pol: Politica, inicio: date, fin: date, cfg: dict) -> dict:
    p = pol.params
    variables, reglas = BASES[f"experta_{tela.tipo}" if pol.base == "experta" else pol.base]
    stock = tela.stock_inicial
    llegadas = dict(tela.llegadas_iniciales)
    if pol.tipo == "empresa":
        for f_ped, f_lleg, metros in tela.compras_reales:
            if inicio <= f_ped <= fin:
                llegadas[f_lleg] = llegadas.get(f_lleg, 0.0) + metros

    ciclo = 7 * p.ciclo_pedido_semanas
    plazo_modelo = max(1, round(tela.plazo_dias * pol.factor_plazo))
    serie, decisiones = [], []
    pedidos_m, n_pedidos = 0.0, 0
    t = inicio
    while t <= fin:
        stock += llegadas.pop(t, 0.0)
        if pol.tipo != "empresa" and (t - inicio).days % ciclo == 0:
            en_camino = sum(m for f, m in llegadas.items() if f > t)
            ref = t - timedelta(days=1)
            if pol.tipo == "modelo":
                r = recomendar(tela.historial, ref, stock, en_camino, plazo_modelo, tela.m_por_rollo,
                               variables, reglas, p, lote_minimo=tela.lote_minimo, segmentador=pol.segmentador,
                               historial_estacional=pol.historial_estacional)
                q = (r["rollos_sugeridos"] or 0) * tela.m_por_rollo  # se compran rollos enteros
                pronostico = r.get("demanda_proyectada_horizonte")
                decisiones.append({
                    "tela": tela.codigo, "politica": pol.nombre, "fecha": t,
                    "cobertura_llegada": r.get("cobertura_dias"),
                    "demanda_relativa": (r["demanda_relativa"] or {}).get("ratio"),
                    "tendencia": (r["tendencia"] or {}).get("score"),
                    "R_pct": r.get("pct_reposicion"), "metros_pedidos": q,
                    "no_concluyente": r.get("no_concluyente"),
                    "reglas": ", ".join(x["codigo"] for x in r.get("reglas_activadas", [])[:3]),
                    "pronostico_horizonte": pronostico,
                    "ciclo_vida": r.get("ciclo_vida"),
                })
            else:
                if pol.tipo == "sQ":
                    q_raw, pronostico = _decision_sq(tela, t, stock + en_camino, p)
                else:
                    q_raw, pronostico = _decision_rs(tela, t, stock + en_camino, p, cfg["RS_z_nivel_servicio"], cfg["RS_ventana_dias"])
                    lote = float(tela.lote_minimo or 0)
                    if 0 < q_raw < lote:
                        # misma regla de pedido mínimo que el modelo: lote completo solo si el
                        # color quedaría con menos de 7 días de venta a la llegada; si no, se espera
                        mu = pronostico / (tela.plazo_dias + p.dias_hasta_siguiente_pedido)
                        cob = (stock + en_camino - pronostico) / mu if mu > 0 else float("inf")
                        q_raw = lote if cob < 7 else 0.0
                q = math.ceil(q_raw / tela.m_por_rollo) * tela.m_por_rollo if q_raw > 0 else 0.0
                decisiones.append({"tela": tela.codigo, "politica": pol.nombre, "fecha": t,
                                   "metros_pedidos": q, "pronostico_horizonte": pronostico})
            if q > 0:
                f_lleg = t + timedelta(days=tela.plazo_dias)  # llega con el plazo REAL
                llegadas[f_lleg] = llegadas.get(f_lleg, 0.0) + q
                pedidos_m += q
                n_pedidos += 1
            decisiones[-1]["horizonte_dias"] = tela.plazo_dias + p.dias_hasta_siguiente_pedido
        demanda = tela.ventas_dia.get(t, 0.0)
        atendida = min(stock, demanda)
        stock -= atendida
        serie.append((t, stock, demanda, atendida))
        t += timedelta(days=1)

    if pol.tipo == "empresa":
        reales = [(fp, m) for fp, _, m in tela.compras_reales if inicio <= fp <= fin]
        pedidos_m, n_pedidos = sum(m for _, m in reales), len(reales)
    pendiente = sum(llegadas.values())
    return {"serie": serie, "decisiones": decisiones, "metros_pedidos": pedidos_m,
            "n_pedidos": n_pedidos, "posicion_final": stock + pendiente}


def metricas(tela: Tela, res: dict, inicio_eval: date, umbral_sobrestock: float) -> dict | None:
    """Métricas en la ventana de evaluación [inicio + plazo, fin]: antes de eso
    el stock depende solo del inventario inicial y de lo ya pedido, igual para
    todas las políticas."""
    filas = [x for x in res["serie"] if x[0] >= inicio_eval]
    if not filas:
        return None
    stock = np.array([x[1] for x in filas])
    dem = np.array([x[2] for x in filas])
    ate = np.array([x[3] for x in filas])
    consumo_medio = dem.mean()
    cobertura = stock / consumo_medio if consumo_medio > 0 else np.full_like(stock, np.inf)
    return {
        "tela": tela.codigo,
        "dias_evaluados": len(filas),
        "demanda_m": float(dem.sum()),
        "atendida_m": float(ate.sum()),
        "perdida_m": float(dem.sum() - ate.sum()),
        "nivel_servicio": float(ate.sum() / dem.sum()) if dem.sum() > 0 else np.nan,
        "dias_quiebre": int(((dem - ate) > 1e-9).sum()),
        "inventario_promedio_m": float(stock.mean()),
        "cobertura_promedio_dias": float(np.mean(cobertura)) if consumo_medio > 0 else np.nan,
        "dias_sobrestock": int((cobertura > umbral_sobrestock).sum()),
        "metros_pedidos": res["metros_pedidos"],
        "n_pedidos": res["n_pedidos"],
        "posicion_final_m": res["posicion_final"],
    }


def wape_pronostico(tela: Tela, decisiones: list[dict], ultima_fecha_datos: date) -> tuple[float, float, float]:
    """Suma de |pronóstico − real| y suma de real, para la demanda del horizonte
    de cada decisión cuya ventana completa está dentro de los datos."""
    err = tot = pron = 0.0
    for d in decisiones:
        f, hz, pr = d["fecha"], d.get("horizonte_dias"), d.get("pronostico_horizonte")
        if pr is None or hz is None or f + timedelta(days=hz) > ultima_fecha_datos:
            continue
        real = sum(tela.ventas_dia.get(f + timedelta(days=i), 0.0) for i in range(hz))
        err += abs(pr - real)
        tot += real
        pron += pr
    return err, tot, pron
