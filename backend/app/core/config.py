from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+psycopg2://telas_user:telas_pass@db:5432/telas_db"
    jwt_secret_key: str = "change-this-secret-key"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60
    environment: str = "development"
    allowed_origins: str = "*"  # dominio(s) del frontend separados por coma, en producción
    # Parámetros del modelo que se calibran con los datos de cada empresa
    # (variables de entorno MODELO_VENTANA_CONSUMO_DIAS y MODELO_MARGEN_H_DIAS).
    # Valores calibrados con los datos de la empresa: diciembre 2025 a mayo 2026
    # para elegirlos y junio a noviembre 2026 para probarlos (evaluacion/).
    modelo_ventana_consumo_dias: int = 90
    modelo_margen_h_dias: float = 10.0
    # Margen de seguridad según la variabilidad de la venta (z). Vacío = H fijo.
    modelo_margen_z_variabilidad: float | None = 2.33
    # Regla validada por la experta: no pedir si la demanda está por debajo de lo
    # normal o la venta va bajando (y el color no está en riesgo de agotarse).
    modelo_no_pedir_si_cae: bool = True
    # Índice estacional: meses completos mínimos para estimarlo y si se usa para
    # proyectar la demanda del horizonte (MODELO_MESES_MINIMOS_ESTACIONALIDAD,
    # MODELO_USAR_ESTACIONALIDAD).
    modelo_meses_minimos_estacionalidad: int = 24
    modelo_usar_estacionalidad: bool = True

    @property
    def lista_origenes_permitidos(self) -> list[str]:
        if self.allowed_origins == "*":
            return ["*"]
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    class Config:
        env_file = ".env"


settings = Settings()
