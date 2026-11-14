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
    # Valores calibrados con los datos de la empresa: mayo a julio de 2026 para
    # elegirlos y agosto a noviembre de 2026 para probarlos.
    modelo_ventana_consumo_dias: int = 30
    modelo_margen_h_dias: float = 10.0

    @property
    def lista_origenes_permitidos(self) -> list[str]:
        if self.allowed_origins == "*":
            return ["*"]
        return [o.strip() for o in self.allowed_origins.split(",") if o.strip()]

    class Config:
        env_file = ".env"


settings = Settings()
