from sqlalchemy import text

from app.auth import hash_password
from app.config import settings
from app.database import Base, SessionLocal, engine, ensure_immutability_triggers
from app.models import Producto, User
from app.services.seed_service import inferir_tipo_producto
from app.services.wms_service import crear_ubicacion, registrar_entrada


DEMO_CATALOGO = [
    ("01007758", "T.V. L.G. 75NU855 BPSA.AWC", "9002040501--02", ["604RMAQC9736", "604RMSSBU342", "604RMTTBU345"]),
    ("01016291", "T.V. CHALLENGER 65KG290 BT2 QLED", "9001010101--01", ["260119'00138", "260119'00143"]),
    ("01150140", "T.V. SHIMASU SH-TV40FAL1F5CO FHD GOOGLE", "9002040303--01", ["26SH03TE40FGC00105", "26SH03TE40FGC00128", "26SH03TE40FGC00350"]),
    ("66034073", "EST HACEB EM AVELLANA T GP NE", "9002040301--01", ["F262548213", "F262548223", "F262548225"]),
    ("06016181", "NEVERA CHALLENGER CR-249L NF TITANIUM", "9002030401--01", ["260214'00127", "260507-04577"]),
    ("06003470", "NEVERA MABE RMP470YCU INOX", "9001030101--04", ["ST2605041937", "ST2605041827"]),
    ("06016290", "NEVERA CHALLENGER CR-290L NF TITANIUM", "9002030201--02", ["260312'04790", "260312'04799"]),
    ("21022163", "LAV. ELECTROLUX EWIX16F3ESG 16K GR 10A", "9002030101--01", ["240086686'53400258", "240086686'53400273", "240086686'53400252"]),
    ("21007313", "LAVADORA L.G. WT13NVTB.DNBECOL NE 13K/29", "9001010703--02", ["602WSGGGS695", "602WSELG868", "602WSYPGS858"]),
    ("16016830", "CONGELADOR CHALLENGER CH-226 152L", "9001023204--01", ["260611-2269140618", "260611-2269140523"]),
]


def main():
    with engine.begin() as conn:
        conn.execute(text("PRAGMA foreign_keys=OFF"))
        conn.execute(text("DROP TRIGGER IF EXISTS trg_movimientos_no_update"))
        conn.execute(text("DROP TRIGGER IF EXISTS trg_movimientos_no_delete"))
        for tbl in ("conteo_detalles", "conteos", "movimientos", "despachos", "seriales", "productos", "ubicaciones", "users"):
            conn.execute(text(f"DROP TABLE IF EXISTS {tbl}"))
        conn.execute(text("PRAGMA foreign_keys=ON"))

    Base.metadata.create_all(bind=engine)
    ensure_immutability_triggers()

    db = SessionLocal()
    try:
        admin = User(
            username=settings.DEFAULT_ADMIN_USER,
            nombre="Administrador Principal",
            password_hash=hash_password(settings.DEFAULT_ADMIN_PASS),
            rol="ADMIN",
            activo=True,
        )
        oper = User(
            username="operador1",
            nombre="Operador Bodega",
            password_hash=hash_password("oper1234"),
            rol="OPERADOR",
            activo=True,
        )
        db.add_all([admin, oper])
        db.commit()
        db.refresh(admin)

        total_seriales = 0
        for ref, nombre, ubic_cod, seriales in DEMO_CATALOGO:
            prod = Producto(
                referencia=ref,
                nombre=nombre,
                tipo=inferir_tipo_producto(nombre),
                activo=True,
            )
            db.add(prod)
            db.commit()
            db.refresh(prod)

            ubic = crear_ubicacion(db, ubic_cod, area_m2=1.50)
            for sn in seriales:
                registrar_entrada(
                    db,
                    raw_serial=sn,
                    producto_id=prod.id,
                    ubicacion_id=ubic.id,
                    usuario_id=admin.id,
                    motivo="Carga inicial controlada (10 referencias)",
                )
                total_seriales += 1

        print(f"OK: {len(DEMO_CATALOGO)} referencias, {len(DEMO_CATALOGO)} ubicaciones, {total_seriales} seriales cargados.")
    finally:
        db.close()


if __name__ == "__main__":
    main()
