from datetime import datetime, timezone
from sqlalchemy import func
from sqlalchemy.orm import Session, joinedload

from app.domain import DomainError, normalize_serial
from app.models import Conteo, ConteoDetalle, SerialInventario, Ubicacion, User
from app.services.wms_service import registrar_ajuste, registrar_reubicacion


def crear_conteo_ruteado(
    db: Session,
    asignado_a_id: int,
    creado_por_id: int,
    titulo: str | None = None,
    filtro_area: str = "",
    filtro_calle: str = "",
    observacion: str | None = None,
) -> Conteo:
    if not titulo or not titulo.strip():
        max_id = db.query(func.max(Conteo.id)).scalar() or 0
        titulo = f"Jornada #{max_id + 1}"

    asignado = db.query(User).filter(User.id == asignado_a_id, User.activo.is_(True)).first()
    if not asignado:
        raise DomainError("El usuario asignado no existe o está inactivo.")

    ubic_q = (
        db.query(Ubicacion)
        .options(joinedload(Ubicacion.seriales).joinedload(SerialInventario.producto))
        .filter(Ubicacion.activa.is_(True))
    )
    if filtro_area.strip():
        ubic_q = ubic_q.filter(Ubicacion.area == filtro_area.strip().zfill(2))
    if filtro_calle.strip():
        ubic_q = ubic_q.filter(Ubicacion.calle == filtro_calle.strip().zfill(2))

    ubicaciones = ubic_q.order_by(Ubicacion.codigo_normalizado.asc()).all()

    detalles_data: list[tuple[int, Ubicacion, SerialInventario]] = []
    orden = 0
    for u in ubicaciones:
        activos = [s for s in u.seriales if s.estado == "EN_BODEGA"]
        if not activos:
            continue
        orden += 1
        for s in sorted(activos, key=lambda x: x.serial):
            detalles_data.append((orden, u, s))

    if not detalles_data:
        raise DomainError("No hay unidades en bodega para los filtros seleccionados.")

    conteo = Conteo(
        titulo=titulo.strip(),
        estado="PENDIENTE",
        asignado_a_id=asignado.id,
        creado_por_id=creado_por_id,
        observacion=observacion.strip() if observacion else None,
    )
    db.add(conteo)
    db.flush()

    for ord_ruta, u, s in detalles_data:
        db.add(
            ConteoDetalle(
                conteo_id=conteo.id,
                orden_ruta=ord_ruta,
                ubicacion_id=u.id,
                serial_id=s.id,
                serial_esperado=s.serial,
                referencia_esperada=s.producto.referencia if s.producto else "",
                nombre_esperado=s.producto.nombre if s.producto else "",
                estado_item="PENDIENTE",
            )
        )

    db.commit()
    db.refresh(conteo)
    return conteo


def marcar_detalle_conteo(
    db: Session,
    conteo_id: int,
    detalle_id: int,
    estado_item: str,
    observacion: str | None = None,
) -> ConteoDetalle:
    if estado_item not in ("PENDIENTE", "CONFIRMADO", "FALTANTE"):
        raise DomainError("Estado de ítem inválido.")

    conteo = db.query(Conteo).filter(Conteo.id == conteo_id).first()
    if not conteo or conteo.estado not in ("PENDIENTE", "EN_PROGRESO"):
        raise DomainError("Este conteo ya está cerrado o cancelado.")

    det = (
        db.query(ConteoDetalle)
        .filter(ConteoDetalle.id == detalle_id, ConteoDetalle.conteo_id == conteo_id)
        .first()
    )
    if not det:
        raise DomainError("Ítem de conteo no encontrado.")

    det.estado_item = estado_item
    if observacion is not None and observacion.strip():
        det.observacion = observacion.strip()
    if conteo.estado == "PENDIENTE":
        conteo.estado = "EN_PROGRESO"

    db.commit()
    db.refresh(det)
    return det


def registrar_serial_en_ubicacion_ruta(
    db: Session,
    conteo_id: int,
    ubicacion_actual_id: int,
    orden_ruta: int,
    raw_serial: str,
    usuario_id: int | None = None,
    mover_ahora: bool = False,
) -> str:
    """
    Si el serial escaneado pertenece a la ubicación actual, lo confirma.
    Si pertenece a otra ubicación del CEDI (o estaba FALTANTE en otra),
    permite ejecutar la REUBICACION inmediata (mover_ahora=True) o marcarlo REUBICADO_AQUI para el cierre.
    """
    conteo = db.query(Conteo).filter(Conteo.id == conteo_id).first()
    if not conteo or conteo.estado not in ("PENDIENTE", "EN_PROGRESO"):
        raise DomainError("Este conteo ya está cerrado o cancelado.")

    serial_code = normalize_serial(raw_serial)

    # 1. ¿Está esperado en esta ubicación?
    det_local = (
        db.query(ConteoDetalle)
        .filter(
            ConteoDetalle.conteo_id == conteo_id,
            ConteoDetalle.ubicacion_id == ubicacion_actual_id,
            ConteoDetalle.serial_esperado == serial_code,
        )
        .first()
    )
    if det_local:
        det_local.estado_item = "CONFIRMADO"
        if conteo.estado == "PENDIENTE":
            conteo.estado = "EN_PROGRESO"
        db.commit()
        return f"Serial {serial_code} confirmado en su ubicación."

    # 2. ¿Existe en el sistema en otra ubicación?
    serial_obj = (
        db.query(SerialInventario)
        .options(joinedload(SerialInventario.producto), joinedload(SerialInventario.ubicacion))
        .filter(SerialInventario.serial == serial_code)
        .first()
    )
    if not serial_obj:
        raise DomainError(f"El serial {serial_code} no existe en el sistema. Regístralo primero por Movimientos → Entrada.")

    otro_det = (
        db.query(ConteoDetalle)
        .filter(
            ConteoDetalle.conteo_id == conteo_id,
            ConteoDetalle.serial_id == serial_obj.id,
        )
        .first()
    )
    ubic_actual = db.query(Ubicacion).filter(Ubicacion.id == ubicacion_actual_id).first()
    cod_dest = ubic_actual.codigo if ubic_actual else str(ubicacion_actual_id)
    cod_orig = serial_obj.ubicacion.codigo if serial_obj.ubicacion else "SIN-UBIC"

    if mover_ahora and usuario_id and serial_obj.estado == "EN_BODEGA" and serial_obj.ubicacion_id != ubicacion_actual_id:
        registrar_reubicacion(
            db,
            raw_serial=serial_obj.serial,
            ubicacion_destino_id=ubicacion_actual_id,
            usuario_id=usuario_id,
            motivo=f"Traslado en {conteo.titulo}: de {cod_orig} a {cod_dest}",
        )
        if otro_det:
            otro_det.estado_item = "REUBICADO_AQUI"
            otro_det.ubicacion_encontrada_id = ubicacion_actual_id
            otro_det.observacion = f"Movido a {cod_dest}"
        db.add(
            ConteoDetalle(
                conteo_id=conteo.id,
                orden_ruta=orden_ruta,
                ubicacion_id=ubicacion_actual_id,
                serial_id=serial_obj.id,
                serial_esperado=serial_obj.serial,
                referencia_esperada=serial_obj.producto.referencia if serial_obj.producto else "",
                nombre_esperado=serial_obj.producto.nombre if serial_obj.producto else "",
                estado_item="CONFIRMADO",
                ubicacion_encontrada_id=ubicacion_actual_id,
                observacion=f"Movido desde {cod_orig}",
            )
        )
        if conteo.estado == "PENDIENTE":
            conteo.estado = "EN_PROGRESO"
        db.commit()
        return f"Serial {serial_code} trasladado de {cod_orig} a {cod_dest} en el ledger."

    if otro_det:
        otro_det.estado_item = "REUBICADO_AQUI"
        otro_det.ubicacion_encontrada_id = ubicacion_actual_id
        otro_det.observacion = f"Encontrado físicamente en {cod_dest}"
    else:
        db.add(
            ConteoDetalle(
                conteo_id=conteo.id,
                orden_ruta=orden_ruta,
                ubicacion_id=ubicacion_actual_id,
                serial_id=serial_obj.id,
                serial_esperado=serial_obj.serial,
                referencia_esperada=serial_obj.producto.referencia if serial_obj.producto else "",
                nombre_esperado=serial_obj.producto.nombre if serial_obj.producto else "",
                estado_item="REUBICADO_AQUI",
                ubicacion_encontrada_id=ubicacion_actual_id,
                observacion=f"Venía de {cod_orig}",
            )
        )

    if conteo.estado == "PENDIENTE":
        conteo.estado = "EN_PROGRESO"
    db.commit()
    return f"Serial {serial_code} marcado para reubicar de {cod_orig} a {cod_dest}."


def confirmar_grupo_referencia(
    db: Session,
    conteo_id: int,
    ubicacion_id: int,
    referencia: str,
) -> list[int]:
    conteo = db.query(Conteo).filter(Conteo.id == conteo_id).first()
    if not conteo or conteo.estado not in ("PENDIENTE", "EN_PROGRESO"):
        raise DomainError("Este conteo ya está cerrado o cancelado.")

    items = (
        db.query(ConteoDetalle)
        .filter(
            ConteoDetalle.conteo_id == conteo_id,
            ConteoDetalle.ubicacion_id == ubicacion_id,
            ConteoDetalle.referencia_esperada == referencia.strip().upper(),
            ConteoDetalle.estado_item == "PENDIENTE",
        )
        .all()
    )
    updated_ids = []
    for it in items:
        it.estado_item = "CONFIRMADO"
        updated_ids.append(it.id)

    if updated_ids and conteo.estado == "PENDIENTE":
        conteo.estado = "EN_PROGRESO"
    db.commit()
    return updated_ids


def escanear_en_jornada(
    db: Session,
    conteo_id: int,
    ubicacion_actual_id: int,
    orden_ruta: int,
    raw_input: str,
    usuario_id: int,
    confirm_relocate: bool = False,
    mover_ahora: bool = False,
) -> dict:
    conteo = db.query(Conteo).filter(Conteo.id == conteo_id).first()
    if not conteo or conteo.estado not in ("PENDIENTE", "EN_PROGRESO"):
        raise DomainError("Este conteo ya está cerrado o cancelado.")

    code = normalize_serial(raw_input)
    ubic_actual = db.query(Ubicacion).filter(Ubicacion.id == ubicacion_actual_id).first()
    cod_dest = ubic_actual.codigo if ubic_actual else str(ubicacion_actual_id)

    # 1. Buscar coincidencia exacta por serial en la ubicación activa
    det_local = (
        db.query(ConteoDetalle)
        .filter(
            ConteoDetalle.conteo_id == conteo_id,
            ConteoDetalle.ubicacion_id == ubicacion_actual_id,
            ConteoDetalle.serial_esperado == code,
        )
        .first()
    )
    # Si no coincide por serial, intentar por referencia pendiente en la ubicación activa
    if not det_local:
        det_local = (
            db.query(ConteoDetalle)
            .filter(
                ConteoDetalle.conteo_id == conteo_id,
                ConteoDetalle.ubicacion_id == ubicacion_actual_id,
                ConteoDetalle.referencia_esperada == code,
                ConteoDetalle.estado_item == "PENDIENTE",
            )
            .order_by(ConteoDetalle.id.asc())
            .first()
        )

    if det_local:
        if det_local.estado_item == "CONFIRMADO":
            return {
                "outcome": "duplicate",
                "detalle_id": det_local.id,
                "serial": det_local.serial_esperado,
                "message": f"Duplicado: {det_local.serial_esperado} ya estaba confirmado.",
            }
        prev_estado = det_local.estado_item
        det_local.estado_item = "CONFIRMADO"
        if conteo.estado == "PENDIENTE":
            conteo.estado = "EN_PROGRESO"
        db.commit()
        return {
            "outcome": "confirmed",
            "detalle_id": det_local.id,
            "prev_estado": prev_estado,
            "serial": det_local.serial_esperado,
            "referencia": det_local.referencia_esperada,
            "nombre": det_local.nombre_esperado,
            "message": f"Confirmado: {det_local.serial_esperado}",
        }

    # 2. ¿Existe en el sistema en otra ubicación?
    serial_obj = (
        db.query(SerialInventario)
        .options(joinedload(SerialInventario.producto), joinedload(SerialInventario.ubicacion))
        .filter(SerialInventario.serial == code)
        .first()
    )
    if serial_obj:
        cod_orig = serial_obj.ubicacion.codigo if serial_obj.ubicacion else "SIN-UBIC"
        if not confirm_relocate:
            return {
                "outcome": "relocate_prompt",
                "serial": serial_obj.serial,
                "referencia": serial_obj.producto.referencia if serial_obj.producto else "",
                "nombre": serial_obj.producto.nombre if serial_obj.producto else "",
                "expected_ubicacion": cod_orig,
                "found_ubicacion": cod_dest,
                "message": f"Reubicado: esperado en {cod_orig}, encontrado en {cod_dest}",
            }

        msg = registrar_serial_en_ubicacion_ruta(
            db,
            conteo_id=conteo_id,
            ubicacion_actual_id=ubicacion_actual_id,
            orden_ruta=orden_ruta,
            raw_serial=serial_obj.serial,
            usuario_id=usuario_id,
            mover_ahora=mover_ahora,
        )
        return {
            "outcome": "relocated",
            "serial": serial_obj.serial,
            "message": msg,
        }

    # 3. No existe en el sistema -> no se permiten sobrantes sin producto registrado
    raise DomainError(f"El serial {code} no existe en el sistema. Regístralo primero en Movimientos → Entrada.")


def cerrar_conteo(
    db: Session,
    conteo_id: int,
    accion: str,
    usuario_id: int,
) -> Conteo:
    conteo = (
        db.query(Conteo)
        .options(joinedload(Conteo.detalles).joinedload(ConteoDetalle.serial_obj))
        .filter(Conteo.id == conteo_id)
        .first()
    )
    if not conteo:
        raise DomainError("Conteo no encontrado.")
    if conteo.estado not in ("PENDIENTE", "EN_PROGRESO"):
        raise DomainError("El conteo ya fue cerrado o cancelado.")

    if accion == "CANCELAR":
        conteo.estado = "CANCELADO"
        conteo.cerrado_at = datetime.now(timezone.utc)
        db.commit()
        return conteo

    if accion == "CERRAR_SIN_AJUSTE":
        conteo.estado = "CERRADO_SIN_AJUSTE"
        conteo.cerrado_at = datetime.now(timezone.utc)
        db.commit()
        return conteo

    if accion == "AJUSTAR":
        for det in conteo.detalles:
            if det.estado_item == "REUBICADO_AQUI" and det.ubicacion_encontrada_id and det.serial_obj:
                if det.serial_obj.estado == "EN_BODEGA" and det.serial_obj.ubicacion_id != det.ubicacion_encontrada_id:
                    registrar_reubicacion(
                        db,
                        raw_serial=det.serial_obj.serial,
                        ubicacion_destino_id=det.ubicacion_encontrada_id,
                        usuario_id=usuario_id,
                        motivo=f"Reubicación por Conteo #{conteo.id} ({conteo.titulo})",
                    )
            elif det.estado_item == "FALTANTE" and det.serial_obj:
                if det.serial_obj.estado == "EN_BODEGA":
                    registrar_ajuste(
                        db,
                        tipo_ajuste="AJUSTE_STOCK",
                        raw_serial=det.serial_obj.serial,
                        nuevo_estado="BLOQUEADO",
                        ubicacion_destino_id=det.ubicacion_id,
                        motivo=f"Faltante detectado en Conteo #{conteo.id} ({conteo.titulo})",
                        usuario_id=usuario_id,
                    )

        conteo.estado = "AJUSTADO"
        conteo.cerrado_at = datetime.now(timezone.utc)
        db.commit()
        return conteo

    raise DomainError("Acción de cierre inválida.")
