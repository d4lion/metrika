from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session, joinedload

from app.auth import get_current_user, require_roles
from app.controllers.deps import redirect_with_msg, render
from app.database import get_db
from app.models import Producto, Ubicacion, User
from app.services.excel_service import export_ubicaciones_xlsx
from app.services.wms_service import crear_ubicacion, generar_ubicaciones_lote

router = APIRouter(tags=["Maestros"])


# ---------------- UBICACIONES ----------------

@router.get("/ubicaciones")
def ubicaciones_list(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ubicaciones = (
        db.query(Ubicacion)
        .options(joinedload(Ubicacion.seriales))
        .order_by(Ubicacion.id.asc())
        .all()
    )
    return render(
        request,
        "maestros/ubicaciones.html",
        {
            "user": user,
            "ubicaciones": ubicaciones,
            "active_menu": "ubicaciones",
        },
    )


@router.post("/ubicaciones/crear")
def ubicaciones_crear(
    codigo: str = Form(...),
    area_m2: float = Form(0),
    observacion: str = Form(""),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        ubic = crear_ubicacion(db, codigo, area_m2=area_m2, observacion=observacion or None)
        return redirect_with_msg("/ubicaciones", ok=f"Ubicación {ubic.codigo} creada (ID #{ubic.id}).")
    except Exception as exc:
        return redirect_with_msg("/ubicaciones", err=str(exc))


@router.post("/ubicaciones/lote")
def ubicaciones_lote(
    cedi: str = Form("90"),
    area: str = Form("01"),
    calle_inicio: int = Form(...),
    calle_fin: int = Form(...),
    modulo_inicio: int = Form(...),
    modulo_fin: int = Form(...),
    lugar_inicio: int = Form(...),
    lugar_fin: int = Form(...),
    area_m2: float = Form(0),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        creadas = generar_ubicaciones_lote(
            db,
            cedi=cedi,
            area=area,
            calle_inicio=calle_inicio,
            calle_fin=calle_fin,
            modulo_inicio=modulo_inicio,
            modulo_fin=modulo_fin,
            lugar_inicio=lugar_inicio,
            lugar_fin=lugar_fin,
            area_m2=area_m2,
        )
        return redirect_with_msg("/ubicaciones", ok=f"Se generaron {creadas} ubicaciones nuevas.")
    except Exception as exc:
        return redirect_with_msg("/ubicaciones", err=str(exc))


@router.post("/ubicaciones/{ubicacion_id}/actualizar")
def ubicaciones_actualizar(
    ubicacion_id: int,
    area_m2: float = Form(...),
    activa: str | None = Form(None),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    ubic = db.query(Ubicacion).filter(Ubicacion.id == ubicacion_id).first()
    if not ubic:
        return redirect_with_msg("/ubicaciones", err="Ubicación no encontrada.")
    ubic.area_m2 = area_m2
    ubic.activa = activa == "on"
    db.commit()
    return redirect_with_msg("/ubicaciones", ok=f"Ubicación {ubic.codigo} actualizada.")


@router.get("/ubicaciones/exportar")
def ubicaciones_exportar(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    buf = export_ubicaciones_xlsx(db)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=ubicaciones_metrika.xlsx"},
    )


# ---------------- PRODUCTOS ----------------

TIPOS_PRODUCTO = ("GENERAL", "NEVERA", "LAVADORA", "TELEVISOR", "CONGELADOR", "ESTUFA", "VITRINA", "OTRO")


@router.get("/productos")
def productos_list(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    productos = db.query(Producto).order_by(Producto.id.asc()).all()
    return render(
        request,
        "maestros/productos.html",
        {
            "user": user,
            "productos": productos,
            "tipos_producto": TIPOS_PRODUCTO,
            "active_menu": "productos",
        },
    )


@router.post("/productos/crear")
def productos_crear(
    referencia: str = Form(...),
    nombre: str = Form(...),
    tipo: str = Form("GENERAL"),
    descripcion: str = Form(""),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    ref = referencia.strip().upper()
    nom = nombre.strip()
    tipo_clean = tipo.strip().upper() or "GENERAL"
    if not ref or not nom:
        return redirect_with_msg("/productos", err="Referencia y nombre son obligatorios.")
    dup = db.query(Producto).filter(Producto.referencia == ref).first()
    if dup:
        return redirect_with_msg("/productos", err=f"La referencia '{ref}' ya existe.")
    db.add(
        Producto(
            referencia=ref,
            nombre=nom,
            tipo=tipo_clean,
            descripcion=descripcion.strip() or None,
            activo=True,
        )
    )
    db.commit()
    return redirect_with_msg("/productos", ok=f"Producto '{ref} - {nom}' creado.")
