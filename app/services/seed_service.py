from sqlalchemy.orm import Session

from app.auth import hash_password
from app.config import settings
from app.models import User


def inferir_tipo_producto(nombre: str) -> str:
    up = nombre.upper()
    if "NEVERA" in up or up.startswith("NEV."):
        return "NEVERA"
    if "LAVADORA" in up or up.startswith("LAV.") or "LAV." in up or "LAVA-" in up or "TORRE LAV" in up:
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


def seed_initial_data(db: Session) -> None:
    """
    En producción no se cargan datos de negocio automáticos.
    Únicamente crea el usuario administrador inicial si la tabla users está vacía.
    """
    if db.query(User.id).first() is not None:
        return

    admin = User(
        username=settings.DEFAULT_ADMIN_USER,
        nombre="Administrador Principal",
        password_hash=hash_password(settings.DEFAULT_ADMIN_PASS),
        rol="ADMIN",
        activo=True,
    )
    db.add(admin)
    db.commit()
