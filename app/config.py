import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class Settings:
    APP_NAME: str = os.getenv("APP_NAME", "Metrika WMS")
    _raw_db_url: str = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR / 'metrika_wms.db'}")
    # Railway y otros PaaS entregan postgres://; SQLAlchemy 2.x requiere postgresql://
    DATABASE_URL: str = (
        _raw_db_url.replace("postgres://", "postgresql://", 1)
        if _raw_db_url.startswith("postgres://")
        else _raw_db_url
    )
    SECRET_KEY: str = os.getenv("SECRET_KEY", "cambia-esta-clave-secreta-en-produccion")
    DEFAULT_ADMIN_USER: str = os.getenv("DEFAULT_ADMIN_USER", "admin")
    DEFAULT_ADMIN_PASS: str = os.getenv("DEFAULT_ADMIN_PASS", "admin123")


settings = Settings()
