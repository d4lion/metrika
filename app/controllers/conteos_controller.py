from urllib.parse import urlencode
from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session, joinedload

from app.auth import get_current_user, require_roles
from app.controllers.deps import redirect_with_msg, render
from app.database import get_db
from app.models import Conteo, ConteoDetalle, SerialInventario, User
from app.services.conteo_service import (
    cerrar_conteo,
    confirmar_grupo_referencia,
    crear_conteo_ruteado,
    escanear_en_jornada,
    marcar_detalle_conteo,
)

router = APIRouter(tags=["Inventarios Ruteados"])


def _build_jornada_payload(conteo: Conteo) -> list[dict]:
    pasos: list[dict] = []
    mapa: dict[int, dict] = {}
    for det in conteo.detalles:
        if det.orden_ruta not in mapa:
            entry = {
                "orden": det.orden_ruta,
                "ubicacion_id": det.ubicacion_id,
                "codigo": det.ubicacion.codigo if det.ubicacion else "",
                "codigo_normalizado": det.ubicacion.codigo_normalizado if det.ubicacion else "",
                "finalizada": False,
                "items": [],
            }
            mapa[det.orden_ruta] = entry
            pasos.append(entry)
        mapa[det.orden_ruta]["items"].append({
            "id": det.id,
            "serial": det.serial_esperado,
            "referencia": det.referencia_esperada,
            "nombre": det.nombre_esperado,
            "estado": det.estado_item,
            "observacion": det.observacion or "",
            "ubicacion_codigo": det.ubicacion.codigo if det.ubicacion else "",
        })
    return pasos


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
        )
        .filter(Conteo.id == conteo_id)
        .first()
    )
    if not conteo:
        return redirect_with_msg("/conteos", err="Jornada no encontrada.")

    jornada_ubicaciones = _build_jornada_payload(conteo)

    seriales_bodega = (
        db.query(SerialInventario)
        .options(joinedload(SerialInventario.producto), joinedload(SerialInventario.ubicacion))
        .filter(SerialInventario.estado == "EN_BODEGA")
        .all()
    )
    seriales_catalogo_json = [
        {
            "serial": s.serial,
            "referencia": s.producto.referencia if s.producto else "",
            "nombre": s.producto.nombre if s.producto else "",
            "ubicacion": s.ubicacion.codigo if s.ubicacion else "",
            "ubicacion_norm": s.ubicacion.codigo_normalizado if s.ubicacion else "",
        }
        for s in seriales_bodega
    ]

    return render(
        request,
        "operacion/conteo_ejecutar.html",
        {
            "user": user,
            "conteo": conteo,
            "jornada_ubicaciones_json": jornada_ubicaciones,
            "seriales_catalogo_json": seriales_catalogo_json,
            "desde": desde.strip(),
            "hasta": hasta.strip(),
            "active_menu": "conteos",
        },
    )


@router.post("/conteos/{conteo_id}/detalle/{detalle_id}")
def conteos_marcar_item(
    conteo_id: int,
    detalle_id: int,
    request: Request,
    estado_item: str = Form(...),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    is_ajax = request.headers.get("x-requested-with") == "fetch"
    try:
        det = marcar_detalle_conteo(db, conteo_id, detalle_id, estado_item)
        if is_ajax:
            conteo = db.query(Conteo).filter(Conteo.id == conteo_id).first()
            return JSONResponse({
                "ok": True,
                "detalle_id": det.id,
                "estado_item": det.estado_item,
                "conteo_estado": conteo.estado if conteo else "",
            })
        return redirect_with_msg(f"/conteos/{conteo_id}/ejecutar")
    except Exception as exc:
        if is_ajax:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)
        return redirect_with_msg(f"/conteos/{conteo_id}/ejecutar", err=str(exc))


@router.post("/conteos/{conteo_id}/confirmar-grupo")
def conteos_confirmar_grupo(
    conteo_id: int,
    ubicacion_id: int = Form(...),
    referencia: str = Form(...),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        updated_ids = confirmar_grupo_referencia(db, conteo_id, ubicacion_id, referencia)
        conteo = db.query(Conteo).filter(Conteo.id == conteo_id).first()
        return JSONResponse({
            "ok": True,
            "updated_ids": updated_ids,
            "conteo_estado": conteo.estado if conteo else "",
        })
    except Exception as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@router.post("/conteos/{conteo_id}/escanear")
def conteos_escanear_serial(
    conteo_id: int,
    request: Request,
    ubicacion_id: int = Form(...),
    orden_ruta: int = Form(...),
    serial: str = Form(...),
    confirm_relocate: str = Form(""),
    mover_ahora: str = Form(""),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    is_ajax = request.headers.get("x-requested-with") == "fetch"
    try:
        result = escanear_en_jornada(
            db,
            conteo_id=conteo_id,
            ubicacion_actual_id=ubicacion_id,
            orden_ruta=orden_ruta,
            raw_input=serial,
            usuario_id=user.id,
            confirm_relocate=(confirm_relocate == "1"),
            mover_ahora=(mover_ahora == "1"),
        )
        if is_ajax:
            conteo = (
                db.query(Conteo)
                .options(joinedload(Conteo.detalles).joinedload(ConteoDetalle.ubicacion))
                .filter(Conteo.id == conteo_id)
                .first()
            )
            result["ok"] = True
            result["conteo_estado"] = conteo.estado if conteo else ""
            if result["outcome"] in ("relocated", "surplus_added") and conteo:
                result["ubicaciones"] = _build_jornada_payload(conteo)
            return JSONResponse(result)
        return redirect_with_msg(f"/conteos/{conteo_id}/ejecutar", ok=result["message"])
    except Exception as exc:
        if is_ajax:
            return JSONResponse({"ok": False, "outcome": "error", "error": str(exc)}, status_code=400)
        return redirect_with_msg(f"/conteos/{conteo_id}/ejecutar", err=str(exc))


@router.post("/conteos/{conteo_id}/cerrar")
def conteos_cerrar(
    conteo_id: int,
    accion: str = Form(...),
    confirm_text: str = Form(""),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        if accion == "AJUSTAR" and confirm_text.strip() and confirm_text.strip().upper() != "AJUSTAR":
            raise ValueError("Debes escribir AJUSTAR para confirmar el ajuste de inventario.")
        c = cerrar_conteo(db, conteo_id, accion, user.id)
        return redirect_with_msg("/conteos", ok=f"{c.titulo} actualizada a {c.estado}.")
    except Exception as exc:
        return redirect_with_msg(f"/conteos/{conteo_id}/ejecutar", err=str(exc))
