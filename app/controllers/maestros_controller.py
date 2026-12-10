from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app.auth import get_current_user, require_roles
from app.controllers.deps import redirect_with_msg, render
from app.database import get_db
from app.domain import normalize_ubicacion_lookup
from app.models import Producto, SerialInventario, Ubicacion, User
from app.services.excel_service import (
    export_productos_plantilla_xlsx,
    export_ubicaciones_xlsx,
    import_productos_xlsx,
)
from app.services.wms_service import crear_ubicacion, generar_ubicaciones_lote

router = APIRouter(tags=["Maestros"])


# ---------------- UBICACIONES ----------------

@router.get("/ubicaciones")
def ubicaciones_list(
    request: Request,
    q: str = Query(""),
    filtro: str = Query("todas"),
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=10, le=100),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    # Resumen global agregado en SQL sin cargar las 1700+ entidades en memoria
    total_ubic = db.query(func.count(Ubicacion.id)).scalar() or 0
    uso_rows = (
        db.query(
            Ubicacion.id,
            Ubicacion.area_m2,
        )
        .filter(
            Ubicacion.id.in_(
                db.query(SerialInventario.ubicacion_id)
                .filter(SerialInventario.estado == "EN_BODEGA", SerialInventario.ubicacion_id.isnot(None))
                .distinct()
            )
        )
        .all()
    )
    en_uso = len(uso_rows)
    m2_en_uso = sum(float(r.area_m2) for r in uso_rows)

    # Subquery de ocupación por ubicación
    ocup_sub = (
        db.query(
            SerialInventario.ubicacion_id.label("uid"),
            func.count(SerialInventario.id).label("cnt"),
        )
        .filter(SerialInventario.estado == "EN_BODEGA", SerialInventario.ubicacion_id.isnot(None))
        .group_by(SerialInventario.ubicacion_id)
        .subquery()
    )

    cnt_col = func.coalesce(ocup_sub.c.cnt, 0)
    query = db.query(Ubicacion, cnt_col.label("ocupados")).outerjoin(ocup_sub, Ubicacion.id == ocup_sub.c.uid)

    q_clean = q.strip()
    if q_clean:
        norm_q = normalize_ubicacion_lookup(q_clean)
        query = query.filter(
            or_(
                Ubicacion.codigo.ilike(f"%{q_clean}%"),
                Ubicacion.codigo_normalizado.ilike(f"%{norm_q}%"),
            )
        )

    if filtro == "en_uso":
        query = query.filter(cnt_col > 0)
    elif filtro == "vacias":
        query = query.filter(cnt_col == 0)

    total_filtrado = query.count()
    total_pages = max(1, (total_filtrado + per_page - 1) // per_page)
    page = min(page, total_pages)

    rows = (
        query.order_by(Ubicacion.codigo_normalizado.asc())
        .offset((page - 1) * per_page)
        .limit(per_page)
        .all()
    )
    ubicaciones_page = [{"ubic": u, "ocupados": int(cnt)} for u, cnt in rows]

    return render(
        request,
        "maestros/ubicaciones.html",
        {
            "user": user,
            "ubicaciones": ubicaciones_page,
            "q": q_clean,
            "filtro": filtro,
            "page": page,
            "per_page": per_page,
            "total_filtrado": total_filtrado,
            "total_pages": total_pages,
            "resumen_ubic": {
                "total": total_ubic,
                "en_uso": en_uso,
                "vacias": total_ubic - en_uso,
                "m2_en_uso": m2_en_uso,
            },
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
    nivel_inicio: int = Form(1),
    nivel_fin: int = Form(1),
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
            nivel_inicio=nivel_inicio,
            nivel_fin=nivel_fin,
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


@router.get("/productos/plantilla")
def productos_plantilla(user: User = Depends(get_current_user)):
    buf = export_productos_plantilla_xlsx()
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=plantilla_productos.xlsx"},
    )


@router.post("/productos/importar")
async def productos_importar(
    archivo: UploadFile = File(...),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        content = await archivo.read()
        res = import_productos_xlsx(db, content)
        return redirect_with_msg(
            "/productos",
            ok=f"Importación completada: {res['creados']} productos creados ({res['omitidos']} omitidos por referencia existente).",
        )
    except Exception as exc:
        return redirect_with_msg("/productos", err=str(exc))
