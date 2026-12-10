from fastapi import APIRouter, Depends, Request
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.auth import get_current_user
from app.controllers.deps import render
from app.database import get_db
from app.models import Conteo, Despacho, Movimiento, Producto, SerialInventario, Ubicacion, User

router = APIRouter(tags=["Dashboard"])


@router.get("/")
def dashboard(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    total_seriales_bodega = (
        db.query(func.count(SerialInventario.id))
        .filter(SerialInventario.estado == "EN_BODEGA")
        .scalar()
        or 0
    )
    total_ubicaciones = db.query(func.count(Ubicacion.id)).filter(Ubicacion.activa.is_(True)).scalar() or 0
    ubicaciones_en_uso = (
        db.query(func.count(func.distinct(SerialInventario.ubicacion_id)))
        .filter(SerialInventario.estado == "EN_BODEGA", SerialInventario.ubicacion_id.isnot(None))
        .scalar()
        or 0
    )
    total_m2 = db.query(func.coalesce(func.sum(Ubicacion.area_m2), 0)).filter(Ubicacion.activa.is_(True)).scalar() or 0

    m2_ocupados = (
        db.query(func.coalesce(func.sum(Ubicacion.area_m2), 0))
        .filter(
            Ubicacion.id.in_(
                db.query(SerialInventario.ubicacion_id)
                .filter(SerialInventario.estado == "EN_BODEGA", SerialInventario.ubicacion_id.isnot(None))
                .distinct()
            )
        )
        .scalar()
        or 0
    )

    total_productos = db.query(func.count(Producto.id)).filter(Producto.activo.is_(True)).scalar() or 0
    total_movimientos = db.query(func.count(Movimiento.id)).scalar() or 0
    total_despachos = db.query(func.count(Despacho.id)).scalar() or 0
    total_cementerio = (
        db.query(func.count(SerialInventario.id))
        .filter(SerialInventario.estado.in_(["DESPACHADO", "BAJA"]))
        .scalar()
        or 0
    )
    total_conteos_activos = (
        db.query(func.count(Conteo.id))
        .filter(Conteo.estado.in_(["PENDIENTE", "EN_PROGRESO"]))
        .scalar()
        or 0
    )
    total_usuarios = db.query(func.count(User.id)).filter(User.activo.is_(True)).scalar() or 0

    ultimos_movimientos = (
        db.query(Movimiento)
        .options(
            joinedload(Movimiento.serial_obj),
            joinedload(Movimiento.ubicacion_origen),
            joinedload(Movimiento.ubicacion_destino),
            joinedload(Movimiento.usuario),
        )
        .order_by(Movimiento.id.desc())
        .limit(8)
        .all()
    )

    return render(
        request,
        "dashboard/index.html",
        {
            "user": user,
            "active_menu": "dashboard",
            "stats": {
                "seriales_bodega": total_seriales_bodega,
                "ubicaciones": total_ubicaciones,
                "ubicaciones_en_uso": ubicaciones_en_uso,
                "total_m2": float(total_m2),
                "m2_ocupados": float(m2_ocupados),
                "productos": total_productos,
                "movimientos": total_movimientos,
                "despachos": total_despachos,
                "cementerio": total_cementerio,
                "conteos_activos": total_conteos_activos,
                "usuarios": total_usuarios,
            },
            "ultimos_movimientos": ultimos_movimientos,
        },
    )
