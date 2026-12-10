from collections import defaultdict
from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session, joinedload

from app.auth import get_current_user, require_roles
from app.controllers.deps import redirect_with_msg, render
from app.database import get_db
from app.models import Despacho, Movimiento, Producto, SerialInventario, Ubicacion, User
from app.services.excel_service import (
    export_despachos_xlsx,
    export_entradas_plantilla_xlsx,
    export_inventario_xlsx,
    export_movimientos_xlsx,
    import_entradas_masivas_xlsx,
)
from app.domain import MUNICIPIOS_VALLE_ABURRA_DISPLAY
from app.services.wms_service import (
    find_ubicacion_by_codigo,
    registrar_ajuste,
    registrar_despacho_salidas,
    registrar_entrada,
    registrar_reubicacion,
    registrar_serial_trocado,
)

router = APIRouter(tags=["Operación WMS"])


# ---------------- INVENTARIO VISIBLE (CEDI), KARDEX Y CEMENTERIO ----------------

@router.get("/inventario")
def inventario_list(
    request: Request,
    q: str = Query(""),
    modo: str = Query("todo"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = (
        db.query(SerialInventario)
        .join(SerialInventario.producto)
        .outerjoin(SerialInventario.ubicacion)
        .options(
            joinedload(SerialInventario.producto),
            joinedload(SerialInventario.ubicacion),
        )
        .filter(SerialInventario.estado.in_(["EN_BODEGA", "BLOQUEADO"]))
    )

    q_clean = q.strip()
    if q_clean:
        like_pat = f"%{q_clean}%"
        if modo == "referencia":
            query = query.filter(Producto.referencia.ilike(like_pat))
        elif modo == "serial":
            query = query.filter(SerialInventario.serial.ilike(like_pat))
        elif modo == "nombre":
            query = query.filter(Producto.nombre.ilike(like_pat))
        else:
            query = query.filter(
                or_(
                    Producto.referencia.ilike(like_pat),
                    SerialInventario.serial.ilike(like_pat),
                    Producto.nombre.ilike(like_pat),
                )
            )

    seriales = query.order_by(SerialInventario.id.desc()).all()

    # Resumen agrupado: Referencia -> Ubicaciones donde se encuentra
    resumen_map: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"total": 0, "ubicaciones": defaultdict(int)}
    )
    for s in seriales:
        ref = s.producto.referencia if s.producto else "SIN-REF"
        nom = s.producto.nombre if s.producto else ""
        cod_ubic = s.ubicacion.codigo if s.ubicacion else "SIN-UBICACION"
        resumen_map[(ref, nom)]["total"] += 1
        resumen_map[(ref, nom)]["ubicaciones"][cod_ubic] += 1

    resumen_referencias = [
        {
            "referencia": ref,
            "nombre": nom,
            "total": data["total"],
            "ubicaciones": sorted(data["ubicaciones"].items()),
        }
        for (ref, nom), data in sorted(resumen_map.items())
    ]

    # Sugerencias inteligentes para el buscador de stock en bodega
    activos_all = (
        db.query(SerialInventario)
        .options(joinedload(SerialInventario.producto), joinedload(SerialInventario.ubicacion))
        .filter(SerialInventario.estado.in_(["EN_BODEGA", "BLOQUEADO"]))
        .all()
    )
    sugerencias_stock = []
    vistos_sug = set()
    for s in activos_all:
        if s.producto:
            if s.producto.referencia not in vistos_sug:
                vistos_sug.add(s.producto.referencia)
                sugerencias_stock.append({"valor": s.producto.referencia, "sub": s.producto.nombre, "tipo": "Referencia"})
            if s.producto.nombre not in vistos_sug:
                vistos_sug.add(s.producto.nombre)
                sugerencias_stock.append({"valor": s.producto.nombre, "sub": s.producto.referencia, "tipo": "Nombre"})
        sugerencias_stock.append({
            "valor": s.serial,
            "sub": f"{s.producto.referencia if s.producto else ''} · {s.ubicacion.codigo if s.ubicacion else ''}",
            "tipo": "Serial",
        })

    return render(
        request,
        "operacion/inventario.html",
        {
            "user": user,
            "seriales": seriales,
            "resumen_referencias": resumen_referencias,
            "sugerencias_stock": sugerencias_stock,
            "q": q_clean,
            "modo": modo,
            "active_menu": "inventario",
        },
    )


@router.get("/kardex")
def kardex_consulta(
    request: Request,
    q: str = Query(""),
    tipo: str = Query("serial"),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q_clean = q.strip()
    query = (
        db.query(Movimiento)
        .join(Movimiento.serial_obj)
        .join(SerialInventario.producto)
        .options(
            joinedload(Movimiento.serial_obj).joinedload(SerialInventario.producto),
            joinedload(Movimiento.ubicacion_origen),
            joinedload(Movimiento.ubicacion_destino),
            joinedload(Movimiento.despacho),
            joinedload(Movimiento.usuario),
        )
    )

    if q_clean:
        like_pat = f"%{q_clean}%"
        if tipo == "referencia":
            query = query.filter(Producto.referencia.ilike(like_pat))
        else:
            query = query.filter(SerialInventario.serial.ilike(like_pat))
        movimientos = query.order_by(Movimiento.id.desc()).limit(500).all()
    else:
        movimientos = query.order_by(Movimiento.id.desc()).limit(100).all()

    return render(
        request,
        "operacion/kardex.html",
        {
            "user": user,
            "movimientos": movimientos,
            "q": q_clean,
            "tipo": tipo,
            "active_menu": "kardex",
        },
    )


@router.get("/cementerio")
def cementerio_list(
    request: Request,
    q: str = Query(""),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q_clean = q.strip()
    query = (
        db.query(SerialInventario)
        .join(SerialInventario.producto)
        .options(
            joinedload(SerialInventario.producto),
            joinedload(SerialInventario.movimientos).joinedload(Movimiento.despacho),
            joinedload(SerialInventario.movimientos).joinedload(Movimiento.ubicacion_origen),
        )
        .filter(SerialInventario.estado.in_(["DESPACHADO", "BAJA"]))
    )

    if q_clean:
        like_pat = f"%{q_clean}%"
        query = query.filter(
            or_(
                SerialInventario.serial.ilike(like_pat),
                Producto.referencia.ilike(like_pat),
                Producto.nombre.ilike(like_pat),
            )
        )

    seriales_salidos = query.order_by(SerialInventario.updated_at.desc()).all()
    return render(
        request,
        "operacion/cementerio.html",
        {
            "user": user,
            "seriales": seriales_salidos,
            "q": q_clean,
            "active_menu": "cementerio",
        },
    )


@router.get("/inventario/serial/{serial_id}")
def serial_kardex(
    serial_id: int,
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    serial_obj = (
        db.query(SerialInventario)
        .options(
            joinedload(SerialInventario.producto),
            joinedload(SerialInventario.ubicacion),
        )
        .filter(SerialInventario.id == serial_id)
        .first()
    )
    if not serial_obj:
        return redirect_with_msg("/inventario", err="Serial no encontrado.")

    movimientos = (
        db.query(Movimiento)
        .options(
            joinedload(Movimiento.ubicacion_origen),
            joinedload(Movimiento.ubicacion_destino),
            joinedload(Movimiento.despacho),
            joinedload(Movimiento.usuario),
        )
        .filter(Movimiento.serial_id == serial_obj.id)
        .order_by(Movimiento.id.desc())
        .all()
    )
    return render(
        request,
        "operacion/kardex_serial.html",
        {
            "user": user,
            "serial_obj": serial_obj,
            "movimientos": movimientos,
            "active_menu": "inventario",
        },
    )


@router.get("/inventario/exportar")
def inventario_exportar(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    buf = export_inventario_xlsx(db)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=inventario_metrika.xlsx"},
    )


# ---------------- MOVIMIENTOS (LEDGER INMUTABLE) ----------------

@router.get("/movimientos")
def movimientos_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    movimientos = (
        db.query(Movimiento)
        .options(
            joinedload(Movimiento.serial_obj),
            joinedload(Movimiento.ubicacion_origen),
            joinedload(Movimiento.ubicacion_destino),
            joinedload(Movimiento.despacho),
            joinedload(Movimiento.usuario),
        )
        .order_by(Movimiento.id.desc())
        .limit(500)
        .all()
    )
    productos = (
        db.query(Producto)
        .filter(Producto.activo.is_(True))
        .order_by(Producto.referencia.asc())
        .all()
    )
    ubicaciones = (
        db.query(Ubicacion)
        .filter(Ubicacion.activa.is_(True))
        .order_by(Ubicacion.codigo.asc())
        .all()
    )
    despachos = db.query(Despacho).order_by(Despacho.id.desc()).limit(100).all()
    seriales_all = (
        db.query(SerialInventario)
        .options(joinedload(SerialInventario.producto), joinedload(SerialInventario.ubicacion))
        .order_by(SerialInventario.id.desc())
        .all()
    )

    productos_json = [
        {"id": p.id, "referencia": p.referencia, "nombre": p.nombre, "tipo": p.tipo}
        for p in productos
    ]
    ubicaciones_json = [
        {"id": u.id, "codigo": u.codigo, "codigo_normalizado": u.codigo_normalizado}
        for u in ubicaciones
    ]
    seriales_json = [
        {
            "serial": s.serial,
            "producto_id": s.producto_id,
            "referencia": s.producto.referencia if s.producto else "",
            "nombre": s.producto.nombre if s.producto else "",
            "ubicacion": s.ubicacion.codigo if s.ubicacion else "",
            "estado": s.estado,
        }
        for s in seriales_all
    ]

    return render(
        request,
        "operacion/movimientos.html",
        {
            "user": user,
            "movimientos": movimientos,
            "productos": productos,
            "ubicaciones": ubicaciones,
            "despachos": despachos,
            "productos_json": productos_json,
            "ubicaciones_json": ubicaciones_json,
            "seriales_json": seriales_json,
            "active_menu": "movimientos",
        },
    )


@router.post("/movimientos/entrada")
def mov_entrada(
    serial: str = Form(...),
    producto_id: str = Form(""),
    producto_texto: str = Form(""),
    ubicacion_codigo: str = Form(...),
    motivo: str = Form(""),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        prod = None
        if producto_id.strip().isdigit():
            prod = db.query(Producto).filter(Producto.id == int(producto_id.strip()), Producto.activo.is_(True)).first()
        if not prod and producto_texto.strip():
            ref_part = producto_texto.split("—")[0].strip().upper()
            prod = db.query(Producto).filter(Producto.referencia == ref_part, Producto.activo.is_(True)).first()
        if not prod:
            raise ValueError("Debes seleccionar o escribir una referencia de producto válida.")

        ubic = find_ubicacion_by_codigo(db, ubicacion_codigo)
        if not ubic:
            raise ValueError(f"Ubicación '{ubicacion_codigo}' no encontrada (puedes usar 90010101--01 o 9001010101).")
        mov = registrar_entrada(db, serial, prod.id, ubic.id, user.id, motivo=motivo or None)
        return redirect_with_msg("/movimientos", ok=f"Entrada registrada (Mov #{mov.id}) en {ubic.codigo}.")
    except Exception as exc:
        return redirect_with_msg("/movimientos", err=str(exc))


@router.get("/movimientos/entrada-masiva/plantilla")
def mov_entrada_masiva_plantilla(user: User = Depends(get_current_user)):
    buf = export_entradas_plantilla_xlsx()
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=plantilla_entradas_masivas.xlsx"},
    )


@router.post("/movimientos/entrada-masiva")
async def mov_entrada_masiva(
    archivo: UploadFile = File(...),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        content = await archivo.read()
        cantidad = import_entradas_masivas_xlsx(db, content, user.id)
        return redirect_with_msg(
            "/movimientos",
            ok=f"Entrada masiva registrada: {cantidad} unidades ingresadas al ledger.",
        )
    except Exception as exc:
        return redirect_with_msg("/movimientos", err=str(exc))


@router.post("/movimientos/reubicacion")
def mov_reubicacion(
    serial: str = Form(...),
    ubicacion_destino_codigo: str = Form(...),
    motivo: str = Form(""),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        ubic = find_ubicacion_by_codigo(db, ubicacion_destino_codigo)
        if not ubic:
            raise ValueError(f"Ubicación destino '{ubicacion_destino_codigo}' no encontrada.")
        mov = registrar_reubicacion(db, serial, ubic.id, user.id, motivo=motivo or None)
        return redirect_with_msg("/movimientos", ok=f"Serial reubicado a {ubic.codigo} (Mov #{mov.id}).")
    except Exception as exc:
        return redirect_with_msg("/movimientos", err=str(exc))


@router.post("/movimientos/ajuste")
def mov_ajuste(
    tipo_ajuste: str = Form(...),
    serial: str = Form(...),
    nuevo_estado: str = Form(...),
    ubicacion_destino_codigo: str = Form(""),
    despacho_id: str = Form(""),
    motivo: str = Form(...),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        ubic_id = None
        if ubicacion_destino_codigo.strip():
            ubic = find_ubicacion_by_codigo(db, ubicacion_destino_codigo)
            if not ubic:
                raise ValueError(f"Ubicación '{ubicacion_destino_codigo}' no encontrada.")
            ubic_id = ubic.id
        desp_id = int(despacho_id) if despacho_id.strip() else None
        mov = registrar_ajuste(
            db,
            tipo_ajuste=tipo_ajuste,
            raw_serial=serial,
            nuevo_estado=nuevo_estado,
            ubicacion_destino_id=ubic_id,
            motivo=motivo,
            usuario_id=user.id,
            despacho_id=desp_id,
        )
        return redirect_with_msg("/movimientos", ok=f"Ajuste {tipo_ajuste} registrado (Mov #{mov.id}).")
    except Exception as exc:
        return redirect_with_msg("/movimientos", err=str(exc))


@router.post("/movimientos/serial-trocado")
def mov_serial_trocado(
    serial_registrado: str = Form(...),
    serial_fisico: str = Form(...),
    ubicacion_retorno_codigo: str = Form(...),
    despacho_id: str = Form(""),
    motivo: str = Form(...),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        ubic = find_ubicacion_by_codigo(db, ubicacion_retorno_codigo)
        if not ubic:
            raise ValueError(f"Ubicación de retorno '{ubicacion_retorno_codigo}' no encontrada.")
        desp_id = int(despacho_id) if despacho_id.strip() else None
        m1, m2 = registrar_serial_trocado(
            db,
            raw_serial_registrado=serial_registrado,
            raw_serial_fisico=serial_fisico,
            ubicacion_retorno_id=ubic.id,
            motivo=motivo,
            usuario_id=user.id,
            despacho_id=desp_id,
        )
        return redirect_with_msg(
            "/movimientos",
            ok=f"Serial trocado resuelto atómicamente (Operación #{m1.operacion_id}: Mov #{m1.id} y #{m2.id}).",
        )
    except Exception as exc:
        return redirect_with_msg("/movimientos", err=str(exc))


@router.get("/movimientos/exportar")
def movimientos_exportar(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    buf = export_movimientos_xlsx(db)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=movimientos_metrika.xlsx"},
    )


# ---------------- DESPACHOS Y SALIDAS ----------------

@router.get("/despachos")
def despachos_page(
    request: Request,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    despachos = (
        db.query(Despacho)
        .options(
            joinedload(Despacho.usuario),
            joinedload(Despacho.movimientos).joinedload(Movimiento.serial_obj).joinedload(SerialInventario.producto),
            joinedload(Despacho.movimientos).joinedload(Movimiento.ubicacion_origen),
        )
        .order_by(Despacho.id.desc())
        .all()
    )
    despachos_detalle_json = {
        d.id: {
            "destinatario": d.destinatario,
            "municipio": d.municipio_destino,
            "items": [
                {
                    "serial_id": m.serial_id,
                    "serial": m.serial_obj.serial if m.serial_obj else "",
                    "referencia": m.serial_obj.producto.referencia if m.serial_obj and m.serial_obj.producto else "",
                    "nombre": m.serial_obj.producto.nombre if m.serial_obj and m.serial_obj.producto else "",
                    "origen": m.ubicacion_origen.codigo if m.ubicacion_origen else "—",
                    "tipo_mov": m.tipo_movimiento,
                }
                for m in d.movimientos
            ],
        }
        for d in despachos
    }
    seriales_disponibles = (
        db.query(SerialInventario)
        .options(joinedload(SerialInventario.producto), joinedload(SerialInventario.ubicacion))
        .filter(SerialInventario.estado == "EN_BODEGA")
        .order_by(SerialInventario.id.desc())
        .all()
    )
    seriales_bodega_json = [
        {
            "serial": s.serial,
            "referencia": s.producto.referencia if s.producto else "",
            "nombre": s.producto.nombre if s.producto else "",
            "ubicacion": s.ubicacion.codigo if s.ubicacion else "SIN-UBIC",
        }
        for s in seriales_disponibles
    ]
    return render(
        request,
        "operacion/despachos.html",
        {
            "user": user,
            "despachos": despachos,
            "despachos_detalle_json": despachos_detalle_json,
            "seriales_bodega_json": seriales_bodega_json,
            "municipios_valle": MUNICIPIOS_VALLE_ABURRA_DISPLAY,
            "active_menu": "despachos",
        },
    )


@router.post("/despachos/crear")
def despachos_crear(
    tipo_salida: str = Form(...),
    municipio_destino: str = Form(...),
    departamento_destino: str = Form("Antioquia"),
    direccion_destino: str = Form(...),
    destinatario: str = Form(...),
    documento_remision: str = Form(""),
    observacion: str = Form(""),
    seriales_texto: str = Form(...),
    user: User = Depends(require_roles("ADMIN", "OPERADOR")),
    db: Session = Depends(get_db),
):
    try:
        # Permite separar seriales por salto de línea o coma (ideal para pistola lectora)
        raw_list = [item.strip() for line in seriales_texto.splitlines() for item in line.split(",")]
        desp = registrar_despacho_salidas(
            db,
            tipo_salida=tipo_salida,
            municipio_destino=municipio_destino,
            departamento_destino=departamento_destino,
            direccion_destino=direccion_destino,
            destinatario=destinatario,
            seriales_raw=raw_list,
            usuario_id=user.id,
            documento_remision=documento_remision or None,
            observacion=observacion or None,
        )
        return redirect_with_msg(
            "/despachos",
            ok=f"Despacho #{desp.id} registrado ({desp.cobertura} - {desp.municipio_destino}).",
        )
    except Exception as exc:
        return redirect_with_msg("/despachos", err=str(exc))


@router.get("/despachos/exportar")
def despachos_exportar(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    buf = export_despachos_xlsx(db)
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=despachos_metrika.xlsx"},
    )
