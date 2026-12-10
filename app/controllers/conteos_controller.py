from urllib.parse import urlencode
from fastapi import APIRouter, Depends, Form, Query, Request
from sqlalchemy.orm import Session, joinedload

from app.auth import get_current_user, require_roles
from app.controllers.deps import redirect_with_msg, render
from app.database import get_db
from app.domain import normalize_ubicacion_lookup
from app.models import Conteo, ConteoDetalle, SerialInventario, User
from app.services.conteo_service import (
    cerrar_conteo,
    crear_conteo_ruteado,
    marcar_detalle_conteo,
    registrar_serial_en_ubicacion_ruta,
)

router = APIRouter(tags=["Inventarios Ruteados"])


def _build_ejecutar_url(conteo_id: int, desde: str = "", hasta: str = "", anchor: str = "") -> str:
    params = {}
    if desde.strip():
        params["desde"] = desde.strip()
    if hasta.strip():
        params["hasta"] = hasta.strip()
    base = f"/conteos/{conteo_id}/ejecutar"
    if params:
        base = f"{base}?{urlencode(params)}"
    if anchor:
        base = f"{base}#{anchor}"
    return base


@router.get("/conteos")
def conteos_list(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conteos = (
        db.query(Conteo)
        .options(joinedload(Conteo.asignado_a), joinedload(Conteo.detalles))
        .order_by(Conteo.id.desc())
        .all()
    )
    usuarios = db.query(User).filter(User.activo.is_(True)).order_by(User.nombre.asc()).all()
    return render(
        request,
        "operacion/conteos.html",
        {
            "user": user,
            "conteos": conteos,
            "usuarios": usuarios,
            "active_menu": "conteos",
        },
    )


@router.post("/conteos/crear")
def conteos_crear(
    asignado_a_id: int = Form(...),
    observacion: str = Form(""),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        c = crear_conteo_ruteado(
            db,
            asignado_a_id=asignado_a_id,
            creado_por_id=user.id,
            observacion=observacion or None,
        )
        return redirect_with_msg(f"/conteos/{c.id}/ejecutar", ok=f"{c.titulo} iniciada.")
    except Exception as exc:
        return redirect_with_msg("/conteos", err=str(exc))


@router.get("/conteos/{conteo_id}/ejecutar")
def conteos_ejecutar(
    conteo_id: int,
    request: Request,
    desde: str = Query(""),
    hasta: str = Query(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    conteo = (
        db.query(Conteo)
        .options(
            joinedload(Conteo.asignado_a),
            joinedload(Conteo.detalles).joinedload(ConteoDetalle.ubicacion),
            joinedload(Conteo.detalles).joinedload(ConteoDetalle.ubicacion_encontrada),
        )
        .filter(Conteo.id == conteo_id)
        .first()
    )
    if not conteo:
        return redirect_with_msg("/conteos", err="Jornada no encontrada.")

    pasos_todos: list[dict] = []
    mapa_pasos: dict[int, dict] = {}
    estado_por_serial_id: dict[int, str] = {}

    for det in conteo.detalles:
        if det.serial_id:
            estado_por_serial_id[det.serial_id] = det.estado_item
        if det.orden_ruta not in mapa_pasos:
            entry = {
                "orden": det.orden_ruta,
                "ubicacion": det.ubicacion,
                "items": [],
            }
            mapa_pasos[det.orden_ruta] = entry
            pasos_todos.append(entry)
        mapa_pasos[det.orden_ruta]["items"].append(det)

    # Filtro opcional de tramo: Desde ubicación X hasta ubicación Y
    desde_norm = normalize_ubicacion_lookup(desde) if desde.strip() else ""
    hasta_norm = normalize_ubicacion_lookup(hasta) if hasta.strip() else ""

    pasos_filtrados = pasos_todos
    if desde_norm:
        pasos_filtrados = [p for p in pasos_filtrados if p["ubicacion"].codigo_normalizado >= desde_norm]
    if hasta_norm:
        pasos_filtrados = [p for p in pasos_filtrados if p["ubicacion"].codigo_normalizado <= hasta_norm]

    todas_ubicaciones_json = [
        {
            "codigo": p["ubicacion"].codigo,
            "codigo_normalizado": p["ubicacion"].codigo_normalizado,
            "orden": p["orden"],
            "cantidad": len(p["items"]),
        }
        for p in pasos_todos
    ]

    # Sugerencias aproximadas de productos/seriales en bodega (marcando si están FALTANTE en otra ubicación)
    seriales_bodega = (
        db.query(SerialInventario)
        .options(joinedload(SerialInventario.producto), joinedload(SerialInventario.ubicacion))
        .filter(SerialInventario.estado == "EN_BODEGA")
        .all()
    )
    seriales_sugerencia_json = [
        {
            "serial": s.serial,
            "referencia": s.producto.referencia if s.producto else "",
            "nombre": s.producto.nombre if s.producto else "",
            "ubicacion": s.ubicacion.codigo if s.ubicacion else "",
            "ubicacion_norm": s.ubicacion.codigo_normalizado if s.ubicacion else "",
            "faltante": estado_por_serial_id.get(s.id) == "FALTANTE",
        }
        for s in seriales_bodega
    ]

    resumen = {
        "total": len(conteo.detalles),
        "confirmados": sum(1 for d in conteo.detalles if d.estado_item == "CONFIRMADO"),
        "faltantes": sum(1 for d in conteo.detalles if d.estado_item == "FALTANTE"),
        "reubicados": sum(1 for d in conteo.detalles if d.estado_item == "REUBICADO_AQUI"),
        "pendientes": sum(1 for d in conteo.detalles if d.estado_item == "PENDIENTE"),
    }

    return render(
        request,
        "operacion/conteo_ejecutar.html",
        {
            "user": user,
            "conteo": conteo,
            "pasos": pasos_filtrados,
            "total_ubicaciones": len(pasos_todos),
            "todas_ubicaciones_json": todas_ubicaciones_json,
            "seriales_sugerencia_json": seriales_sugerencia_json,
            "desde": desde.strip(),
            "hasta": hasta.strip(),
            "resumen": resumen,
            "active_menu": "conteos",
        },
    )


@router.post("/conteos/{conteo_id}/detalle/{detalle_id}")
def conteos_marcar_item(
    conteo_id: int,
    detalle_id: int,
    estado_item: str = Form(...),
    desde: str = Form(""),
    hasta: str = Form(""),
    anchor: str = Form(""),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    target = _build_ejecutar_url(conteo_id, desde, hasta, anchor)
    try:
        marcar_detalle_conteo(db, conteo_id, detalle_id, estado_item)
        return redirect_with_msg(target)
    except Exception as exc:
        return redirect_with_msg(target, err=str(exc))


@router.post("/conteos/{conteo_id}/escanear")
def conteos_escanear_serial(
    conteo_id: int,
    ubicacion_id: int = Form(...),
    orden_ruta: int = Form(...),
    serial: str = Form(...),
    mover_ahora: str = Form(""),
    desde: str = Form(""),
    hasta: str = Form(""),
    anchor: str = Form(""),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    target = _build_ejecutar_url(conteo_id, desde, hasta, anchor)
    try:
        msg = registrar_serial_en_ubicacion_ruta(
            db,
            conteo_id=conteo_id,
            ubicacion_actual_id=ubicacion_id,
            orden_ruta=orden_ruta,
            raw_serial=serial,
            usuario_id=user.id,
            mover_ahora=(mover_ahora == "1"),
        )
        return redirect_with_msg(target, ok=msg)
    except Exception as exc:
        return redirect_with_msg(target, err=str(exc))


@router.post("/conteos/{conteo_id}/cerrar")
def conteos_cerrar(
    conteo_id: int,
    accion: str = Form(...),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        c = cerrar_conteo(db, conteo_id, accion, user.id)
        return redirect_with_msg("/conteos", ok=f"{c.titulo} actualizada a {c.estado}.")
    except Exception as exc:
        return redirect_with_msg(f"/conteos/{conteo_id}/ejecutar", err=str(exc))
