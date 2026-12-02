"""Núcleo del modelo de abastecimiento (lógica pura, sin base de datos).

Este paquete contiene TODA la lógica del modelo: minería de datos, motor
difuso Mamdani y política de reposición. Lo usan dos clientes:

- el sistema web (``app/services/*``), que lee los datos de PostgreSQL y
  llama a estas funciones;
- la evaluación offline (``evaluacion/backtest.py``), que lee los Excel/CSV y
  llama a las MISMAS funciones.

Así lo que se evalúa en el paper es exactamente lo que corre en el sistema.
"""
from app.modelo.parametros import ParametrosModelo  # noqa: F401
