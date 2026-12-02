"""Genera datos FICTICIOS para probar que la evaluación corre de punta a punta.

NO son datos de la empresa ni sirven como resultados del paper. Imitan una
comercializadora de telas para ropa de mujer: 15 telas, ventas desde ene-2025,
campañas (Día de la Madre, Fiestas Patrias, fin de año), plazos de 50 a 70 días,
y unas compras "de la empresa" hechas con una regla simple y algo de ruido.

Uso: python generar_datos_demo.py   → crea la carpeta datos_demo/
"""
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

rng = np.random.default_rng(2026)
CARPETA = Path(__file__).resolve().parent / "datos_demo"
INICIO_VENTAS, FIN = date(2025, 1, 1), date(2026, 11, 30)
INICIO_COMPRAS, CORTE = date(2026, 3, 1), date(2026, 7, 31)
ESTACION = {1: 0.8, 2: 0.7, 3: 0.9, 4: 1.0, 5: 1.35, 6: 1.0, 7: 1.2, 8: 0.9, 9: 0.95, 10: 1.05, 11: 1.25, 12: 1.4}
NOMBRES = ["Chalis", "Crepé", "Gasa", "Lino", "Viscosa", "Jersey", "Satén", "Popelina", "Chifón", "Denim stretch",
           "Spandex", "Tul", "Organza", "Piqué", "Franela"]


def main():
    CARPETA.mkdir(exist_ok=True)
    cat, ventas, inv, compras = [], [], [], []
    for i, nombre in enumerate(NOMBRES, start=1):
        cod = f"T{i:03d}"
        base = rng.uniform(15, 120)                 # metros/día promedio
        tendencia = rng.uniform(-0.25, 0.35)        # cambio anual
        intermitente = i % 5 == 0
        plazo = int(rng.choice([50, 55, 60, 65, 70]))
        mpr = float(rng.choice([40, 45, 50, 60]))
        cat.append({"codigo_tela": cod, "nombre": nombre, "metros_por_rollo": mpr, "plazo_dias": plazo})

        dia = {}
        d = INICIO_VENTAS
        while d <= FIN:
            t = (d - INICIO_VENTAS).days / 365
            mu = base * ESTACION[d.month] * (1 + tendencia * t) * (0.4 if d.weekday() == 6 else 1)
            if intermitente and rng.random() < 0.55:
                mu = 0
            n = rng.poisson(3) if mu > 0 else 0
            total = 0.0
            for _ in range(n):
                m = round(float(rng.gamma(2, mu / 6)), 1)
                if m > 0:
                    ventas.append({"codigo_tela": cod, "fecha": d, "metros": m})
                    total += m
            dia[d] = total
            d += timedelta(days=1)

        # Compras "reales": cada 3 semanas, regla simple con ruido de criterio.
        stock = base * 45
        llegadas = {}
        d = INICIO_COMPRAS
        while d <= FIN:
            stock += llegadas.pop(d, 0)
            if (d - INICIO_COMPRAS).days % 21 == 0:
                consumo = sum(dia.get(d - timedelta(days=k), 0) for k in range(1, 31)) / 30
                en_camino = sum(v for f, v in llegadas.items() if f > d)
                q = max(0.0, consumo * (plazo + 21) * rng.uniform(0.8, 1.5) - stock - en_camino)
                q = np.ceil(q / mpr) * mpr
                if q > 0:
                    fl = d + timedelta(days=plazo + int(rng.integers(-5, 8)))
                    llegadas[fl] = llegadas.get(fl, 0) + q
                    compras.append({"codigo_tela": cod, "fecha_pedido": d, "fecha_llegada": fl, "metros": q})
            stock = max(0.0, stock - dia.get(d, 0))
            if d == CORTE:
                inv.append({"codigo_tela": cod, "fecha_corte": d, "stock_metros": round(stock, 1)})
            d += timedelta(days=1)

    pd.DataFrame(cat).to_excel(CARPETA / "catalogo.xlsx", index=False)
    pd.DataFrame(ventas).to_excel(CARPETA / "ventas.xlsx", index=False)
    pd.DataFrame(inv).to_excel(CARPETA / "inventario_inicial.xlsx", index=False)
    pd.DataFrame(compras).to_excel(CARPETA / "compras.xlsx", index=False)
    print(f"Datos ficticios en {CARPETA}: {len(cat)} telas, {len(ventas)} ventas, {len(compras)} compras.")


if __name__ == "__main__":
    main()
