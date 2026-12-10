import csv
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy.orm import Session

from app.auth import hash_password
from app.config import settings
from app.domain import normalize_serial, parse_ubicacion_codigo
from app.models import Movimiento, Producto, SerialInventario, Ubicacion, User

DATA_CSV_PATH = Path(__file__).resolve().parent.parent / "data" / "lagobo_inventario.csv"


def inferir_tipo_producto(nombre: str) -> str:
    up = nombre.upper()
    if "NEVERA" in up or up.startswith("NEV."):
        return "NEVERA"
    if "LAVADORA" in up or "LAV." in up or "LAVA-" in up or "TORRE LAV" in up:
        return "LAVADORA"
    if "T.V." in up or "TV " in up:
        return "TELEVISOR"
    if "CONGELADOR" in up:
        return "CONGELADOR"
    if up.startswith("EST ") or "ESTUFA" in up:
        return "ESTUFA"
    if "VITRINA" in up:
        return "VITRINA"
    return "GENERAL"


def seed_initial_data(db: Session, load_inventory_baseline: bool = True) -> None:
    """Crea el usuario administrador inicial y, si la BD está vacía, carga el inventario base de Lagobo."""
    admin = db.query(User).filter(User.username == settings.DEFAULT_ADMIN_USER).first()
    if not admin:
        admin = User(
            username=settings.DEFAULT_ADMIN_USER,
            nombre="Administrador Principal",
            password_hash=hash_password(settings.DEFAULT_ADMIN_PASS),
            rol="ADMIN",
            activo=True,
        )
        db.add(admin)
        db.commit()
        db.refresh(admin)

    if not load_inventory_baseline or not DATA_CSV_PATH.exists():
        return

    if db.query(Producto.id).first() is not None:
        return

    ubic_cache: dict[str, Ubicacion] = {}
    prod_cache: dict[str, Producto] = {}
    seen_serials: set[str] = set()

    def _get_or_create_ubicacion(raw_ubic: str) -> Ubicacion:
        clean = raw_ubic.strip()
        if not clean or clean.lower() == "nan":
            key = "9000000000"
            if key not in ubic_cache:
                u = Ubicacion(
                    codigo="90000000--00",
                    codigo_normalizado=key,
                    cedi="90",
                    area="00",
                    calle="00",
                    modulo="00",
                    lugar="00",
                    area_m2=0,
                    activa=True,
                    observacion="Zona temporal / Sin ubicación en conteo inicial",
                )
                db.add(u)
                db.flush()
                ubic_cache[key] = u
            return ubic_cache[key]

        parsed = parse_ubicacion_codigo(clean)
        key = parsed["codigo_normalizado"]
        if key not in ubic_cache:
            u = Ubicacion(
                codigo=parsed["codigo"],
                codigo_normalizado=key,
                cedi=parsed["cedi"],
                area=parsed["area"],
                calle=parsed["calle"],
                modulo=parsed["modulo"],
                lugar=parsed["lugar"],
                area_m2=1.50,
                activa=True,
            )
            db.add(u)
            db.flush()
            ubic_cache[key] = u
        return ubic_cache[key]

    with DATA_CSV_PATH.open("r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            fisico = (row.get("Fisico") or "").strip()
            if fisico != "1":
                continue

            raw_serial = row.get("SERIAL PARSEADO") or row.get("SERIAL") or ""
            try:
                serial_code = normalize_serial(raw_serial)
            except ValueError:
                continue

            if serial_code in seen_serials:
                continue
            seen_serials.add(serial_code)

            ref = (row.get("Referencia") or "").strip().upper()
            nombre_prod = " ".join((row.get("Desc. item") or "").split())
            if not ref or not nombre_prod:
                continue

            if ref not in prod_cache:
                p = Producto(
                    referencia=ref,
                    nombre=nombre_prod,
                    tipo=inferir_tipo_producto(nombre_prod),
                    activo=True,
                )
                db.add(p)
                db.flush()
                prod_cache[ref] = p
            prod = prod_cache[ref]

            ubic = _get_or_create_ubicacion(row.get("Ubicación") or "")

            s_obj = SerialInventario(
                serial=serial_code,
                producto_id=prod.id,
                ubicacion_id=ubic.id,
                estado="EN_BODEGA",
                fecha_ingreso=datetime.now(timezone.utc),
            )
            db.add(s_obj)
            db.flush()

            mov = Movimiento(
                operacion_id=1,
                tipo_movimiento="ENTRADA",
                serial_id=s_obj.id,
                ubicacion_origen_id=None,
                ubicacion_destino_id=ubic.id,
                motivo="Carga inicial inventario base Lagobo (B091)",
                usuario_id=admin.id,
            )
            db.add(mov)
            db.flush()
            s_obj.ultimo_movimiento_id = mov.id

    db.commit()
