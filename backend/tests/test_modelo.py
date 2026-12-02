"""Pruebas del núcleo del modelo (no necesitan base de datos).

Ejecutar desde backend/:  python -m pytest tests -q
"""
from datetime import date, timedelta

import pytest

from app.modelo import difuso
from app.modelo import mineria as mn
from app.modelo.config_difusa import BASES
from app.modelo.parametros import ParametrosModelo
from app.modelo.politica import recomendar

VAR_A, REG_A = BASES["actual"]
VAR_E, REG_E = BASES["extendida"]


def _ventas_constantes(desde: date, hasta: date, metros_dia: float):
    d, out = desde, []
    while d <= hasta:
        out.append((d, metros_dia))
        d += timedelta(days=1)
    return out


def test_bases_completas():
    assert len(REG_A) == 12 and len(REG_E) == 27
    assert sum(len(v["conjuntos"]) for v in VAR_E.values()) == 13
    # cada combinación de antecedentes aparece exactamente una vez
    combos = {(r["cobertura"], r["demanda_relativa"], r["tendencia"]) for r in REG_E}
    assert len(combos) == 27


def test_motor_actual_reproduce_version_original():
    # valores obtenidos con la réplica del motor original de seed_difuso.py
    assert difuso.inferir(VAR_A, REG_A, 20, 1.0, 0.0)["pct_reposicion"] == pytest.approx(12.83, abs=0.05)
    assert difuso.inferir(VAR_A, REG_A, 20, 1.0, -0.8)["pct_reposicion"] == pytest.approx(11.61, abs=0.05)


def test_motor_nunca_no_concluyente_en_el_universo():
    for base in ("actual", "extendida"):
        v, r = BASES[base]
        for c in range(-10, 70, 5):
            for d in (0, 0.5, 0.9, 1.0, 1.2, 1.6, 2.5):
                for t in (-1, -0.4, -0.1, 0, 0.2, 0.5, 1):
                    assert difuso.inferir(v, r, c, d, t)["pct_reposicion"] is not None


def test_extendida_diferencia_demanda_baja():
    alta = difuso.inferir(VAR_E, REG_E, 20, 1.0, 0.0)["pct_reposicion"]
    baja = difuso.inferir(VAR_E, REG_E, 20, 0.3, -0.6)["pct_reposicion"]
    assert baja < alta


def test_monotonia_en_cobertura():
    for base in ("actual", "extendida"):
        v, r = BASES[base]
        valores = [difuso.inferir(v, r, c, 1.2, 0.2)["pct_reposicion"] for c in range(0, 61, 2)]
        assert all(a >= b - 1e-6 for a, b in zip(valores, valores[1:])), base


def test_sin_fuga_de_informacion():
    """Agregar ventas FUTURAS no debe cambiar la recomendación en la fecha de corte."""
    ref = date(2026, 8, 31)
    pasado = _ventas_constantes(date(2025, 1, 1), ref, 50)
    futuro = _ventas_constantes(ref + timedelta(days=1), date(2026, 11, 30), 500)
    a = recomendar(mn.HistorialVentas(pasado), ref, 3000, 0, 60, 50, VAR_A, REG_A)
    b = recomendar(mn.HistorialVentas(pasado + futuro), ref, 3000, 0, 60, 50, VAR_A, REG_A)
    assert a["metros_sugeridos"] == b["metros_sugeridos"]
    assert a["demanda_relativa"] == b["demanda_relativa"]


def test_equivale_a_formula_original_sin_estacionalidad():
    """Sin índice estacional y con percepción registrada, la cantidad debe ser la
    del sistema original: (plazo + 14 + R*·H)·consumo − posición."""
    ref = date(2026, 8, 31)
    h = mn.HistorialVentas(_ventas_constantes(date(2026, 5, 1), ref, 40))
    p = ParametrosModelo(ventana_consumo_dias=30, margen_z_variabilidad=None)
    r = recomendar(h, ref, 2000, 500, 60, 50, VAR_A, REG_A, p, percepcion=3)
    consumo = 40.0
    horizonte = 60 + 21  # plazo + ciclo completo de 3 semanas
    cobertura_original = 2500 / consumo - horizonte
    assert r["cobertura_dias"] == pytest.approx(cobertura_original, abs=0.1)
    esperado = (horizonte + r["pct_reposicion"] / 100 * 10) * consumo - 2500
    assert r["metros_sugeridos"] == pytest.approx(esperado, abs=0.2)


def test_indice_estacional_por_totales_y_minimo_de_meses():
    ref = date(2026, 11, 30)
    ventas = []
    d = date(2024, 12, 1)
    while d <= ref:
        # julio vende el doble; muchas transacciones pequeñas en marzo
        if d.month == 7:
            ventas.append((d, 20))
        elif d.month == 3:
            ventas += [(d, 2.5)] * 4
        else:
            ventas.append((d, 10))
        d += timedelta(days=1)
    h = mn.HistorialVentas(ventas)
    est = mn.indice_estacional(h, ref, 12)
    assert est["estimado"]
    assert est["indices"][7] > 1.7
    assert est["indices"][3] == pytest.approx(est["indices"][4], rel=0.05)  # mismo total diario
    corto = mn.indice_estacional(h, date(2025, 6, 30), 12)
    assert not corto["estimado"] and set(corto["indices"].values()) == {1.0}


def test_ablacion_ignora_motor():
    ref = date(2026, 8, 31)
    h = mn.HistorialVentas(_ventas_constantes(date(2026, 5, 1), ref, 40))
    r = recomendar(h, ref, 2000, 0, 60, 50, VAR_A, REG_A, ParametrosModelo(pct_reposicion_fijo=50))
    assert r["pct_reposicion"] == 50


def test_casos_no_concluyentes():
    ref = date(2026, 8, 31)
    h = mn.HistorialVentas(_ventas_constantes(date(2026, 5, 1), ref, 40))
    assert recomendar(h, ref, None, 0, 60, 50, VAR_A, REG_A)["no_concluyente"]
    assert recomendar(mn.HistorialVentas([]), ref, 100, 0, 60, 50, VAR_A, REG_A)["no_concluyente"]


def test_mes_sin_ventas_no_rompe_la_proyeccion():
    """Un mes sin ventas en el historial (índice 0) no debe dividir por cero."""
    ref = date(2026, 8, 31)
    ventas = [(f, m) for f, m in _ventas_constantes(date(2025, 1, 1), ref, 30) if f.month != 10]
    r = recomendar(mn.HistorialVentas(ventas), ref, 1000, 0, 60, 50, VAR_A, REG_A,
                   ParametrosModelo(meses_minimos_estacionalidad=12))
    assert r["metros_sugeridos"] is not None
    est = mn.indice_estacional(mn.HistorialVentas(ventas), ref, 12)
    assert est["indices"][10] >= mn.INDICE_MINIMO


def test_margen_por_variabilidad():
    """Con venta irregular el margen estadístico es mayor que con venta constante."""
    ref = date(2026, 8, 31)
    constante = _ventas_constantes(date(2026, 1, 1), ref, 40)
    irregular = [(f, 280 if f.day % 7 == 0 else 0) for f, _ in constante]
    p = ParametrosModelo(margen_z_variabilidad=1.65, pct_reposicion_fijo=100, ventana_consumo_dias=30)
    a = recomendar(mn.HistorialVentas(constante), ref, 0, 0, 60, 50, VAR_A, REG_A, p)
    b = recomendar(mn.HistorialVentas(irregular), ref, 0, 0, 60, 50, VAR_A, REG_A, p)
    assert a["margen_h_dias"] == 10 and b["margen_h_dias"] > 10
    assert b["metros_sugeridos"] > a["metros_sugeridos"]


def test_bases_expertas():
    v, rl = BASES["experta_lisa"]
    _, re_ = BASES["experta_estampada"]
    assert len(rl) == 27 and len(re_) == 27
    r5 = lambda reglas: next(r["reposicion"] for r in reglas
                             if (r["cobertura"], r["demanda_relativa"], r["tendencia"]) == ("Adecuada", "Normal", "Estable"))
    assert r5(rl) == "Media" and r5(re_) == "Baja"
    # el exceso empieza en 60 días
    assert difuso.fuzzificar(v["cobertura"], 45)["Exceso"] == 0
    assert difuso.fuzzificar(v["cobertura"], 60)["Exceso"] == 1


def test_no_pedir_si_cae_y_lote_minimo():
    ref = date(2026, 8, 31)
    ventas = [(f, 60 if f < date(2026, 8, 1) else 20) for f, _ in _ventas_constantes(date(2026, 1, 1), ref, 1)]
    h = mn.HistorialVentas(ventas)
    v, r = BASES["experta_lisa"]
    p = ParametrosModelo(ventana_consumo_dias=30, margen_z_variabilidad=None, margen_h_dias=30,
                         pct_reposicion_fijo=100, no_pedir_si_cae=True)
    # 8 días de cobertura a la llegada (no crítico), haría falta pedir, pero la venta cayó -> no pide
    res = recomendar(h, ref, 20 * (60 + 21 + 8), 0, 60, 50, v, r, p)
    assert res["metros_sugeridos"] == 0 and res["motivo"]
    # sin stock (crítico) sí pide, y al menos el lote mínimo
    res = recomendar(h, ref, 0, 0, 60, 50, v, r, p, lote_minimo=8000)
    assert res["metros_sugeridos"] >= 8000
    # falta poco y no está en riesgo: espera en lugar de pedir el lote completo
    p2 = ParametrosModelo(ventana_consumo_dias=30, margen_z_variabilidad=None, margen_h_dias=30, pct_reposicion_fijo=100)
    res = recomendar(h, ref, 20 * (60 + 21 + 8), 0, 60, 50, v, r, p2, lote_minimo=8000)
    assert res["metros_sugeridos"] == 0
