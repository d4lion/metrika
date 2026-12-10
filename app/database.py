from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.config import settings

is_sqlite = settings.DATABASE_URL.startswith("sqlite")

engine_kwargs = {"echo": False}
if is_sqlite:
    engine_kwargs["connect_args"] = {"check_same_thread": False}

engine = create_engine(settings.DATABASE_URL, **engine_kwargs)

if is_sqlite:
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def ensure_immutability_triggers():
    """Crea triggers en la base de datos para impedir UPDATE y DELETE sobre movimientos."""
    with engine.begin() as conn:
        dialect = engine.dialect.name
        if dialect == "sqlite":
            conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_movimientos_no_update
                BEFORE UPDATE ON movimientos
                BEGIN
                    SELECT RAISE(ABORT, 'Los movimientos del WMS son inmutables y no pueden modificarse');
                END;
            """))
            conn.execute(text("""
                CREATE TRIGGER IF NOT EXISTS trg_movimientos_no_delete
                BEFORE DELETE ON movimientos
                BEGIN
                    SELECT RAISE(ABORT, 'Los movimientos del WMS son inmutables y no pueden eliminarse');
                END;
            """))
        elif dialect == "postgresql":
            conn.execute(text("""
                CREATE OR REPLACE FUNCTION prevent_movimientos_mutation()
                RETURNS TRIGGER AS $$
                BEGIN
                    RAISE EXCEPTION 'Los movimientos del WMS son inmutables y no pueden modificarse o eliminarse';
                END;
                $$ LANGUAGE plpgsql;
            """))
            conn.execute(text("""
                DROP TRIGGER IF EXISTS trg_movimientos_no_update ON movimientos;
                CREATE TRIGGER trg_movimientos_no_update
                BEFORE UPDATE ON movimientos
                FOR EACH ROW EXECUTE FUNCTION prevent_movimientos_mutation();
            """))
            conn.execute(text("""
                DROP TRIGGER IF EXISTS trg_movimientos_no_delete ON movimientos;
                CREATE TRIGGER trg_movimientos_no_delete
                BEFORE DELETE ON movimientos
                FOR EACH ROW EXECUTE FUNCTION prevent_movimientos_mutation();
            """))
