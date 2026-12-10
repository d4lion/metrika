from datetime import datetime, timezone
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.domain import (
    DomainError,
    calcular_cobertura_valle_aburra,
    normalize_serial,
    normalize_ubicacion_lookup,
    parse_ubicacion_codigo,
)
from app.models import (
    Despacho,
    Movimiento,
    Producto,
    SerialInventario,
    Ubicacion,
)


def next_operacion_id(db: Session) -> int:
    max_op = db.query(func.max(Movimiento.operacion_id)).scalar()
    return (max_op or 0) + 1


def find_ubicacion_by_codigo(db: Session, raw_codigo: str) -> Ubicacion | None:
    norm = normalize_ubicacion_lookup(raw_codigo)
    return db.query(Ubicacion).filter(Ubicacion.codigo_normalizado == norm).first()


def crear_ubicacion(
    db: Session,
    raw_codigo: str,
    area_m2: float = 0,
    observacion: str | None = None,
) -> Ubicacion:
    parsed = parse_ubicacion_codigo(raw_codigo)
    existing = db.query(Ubicacion).filter(
        Ubicacion.codigo_normalizado == parsed["codigo_normalizado"]
    ).first()
    if existing:
        raise DomainError(f"La ubicación {parsed['codigo']} ya existe.")

    ubic = Ubicacion(
        codigo=parsed["codigo"],
        codigo_normalizado=parsed["codigo_normalizado"],
        cedi=parsed["cedi"],
        area=parsed["area"],
        calle=parsed["calle"],
        modulo=parsed["modulo"],
        nivel=parsed["nivel"],
        lugar=parsed["lugar"],
        area_m2=area_m2,
        activa=True,
        observacion=observacion,
    )
    db.add(ubic)
    db.commit()
    db.refresh(ubic)
    return ubic


def generar_ubicaciones_lote(
    db: Session,
    cedi: str,
    area: str,
    calle_inicio: int,
    calle_fin: int,
    modulo_inicio: int,
    modulo_fin: int,
    nivel_inicio: int,
    nivel_fin: int,
    lugar_inicio: int,
    lugar_fin: int,
    area_m2: float = 0,
) -> int:
    """Genera ubicaciones en lote siguiendo el formato CEDI(2)+Area(2)+Calle(2)+Modulo(2)+Nivel(2)--Lugar(2). Omite existentes."""
    if calle_inicio > calle_fin or modulo_inicio > modulo_fin or nivel_inicio > nivel_fin or lugar_inicio > lugar_fin:
        raise DomainError("El rango inicial no puede ser mayor al rango final.")

    cedi_s = f"{int(cedi):02d}"
    area_s = f"{int(area):02d}"

    existentes = {row[0] for row in db.query(Ubicacion.codigo_normalizado).all()}
    nuevas: list[Ubicacion] = []

    for c in range(calle_inicio, calle_fin + 1):
        for m in range(modulo_inicio, modulo_fin + 1):
            for n in range(nivel_inicio, nivel_fin + 1):
                for l in range(lugar_inicio, lugar_fin + 1):
                    c_s, m_s, n_s, l_s = f"{c:02d}", f"{m:02d}", f"{n:02d}", f"{l:02d}"
                    norm = f"{cedi_s}{area_s}{c_s}{m_s}{n_s}{l_s}"
                    if norm in existentes:
                        continue
                    nuevas.append(
                        Ubicacion(
                            codigo=f"{cedi_s}{area_s}{c_s}{m_s}{n_s}--{l_s}",
                            codigo_normalizado=norm,
                            cedi=cedi_s,
                            area=area_s,
                            calle=c_s,
                            modulo=m_s,
                            nivel=n_s,
                            lugar=l_s,
                            area_m2=area_m2,
                            activa=True,
                        )
                    )

    if len(nuevas) > 2000:
        raise DomainError("El lote excede el máximo de 2000 ubicaciones por operación.")

    if nuevas:
        db.add_all(nuevas)
        db.commit()
    return len(nuevas)


def registrar_entrada(
    db: Session,
    raw_serial: str,
    producto_id: int,
    ubicacion_id: int,
    usuario_id: int,
    motivo: str | None = None,
) -> Movimiento:
    serial_code = normalize_serial(raw_serial)
    producto = db.query(Producto).filter(Producto.id == producto_id, Producto.activo.is_(True)).first()
    if not producto:
        raise DomainError("Producto no encontrado o inactivo.")

    ubicacion = db.query(Ubicacion).filter(Ubicacion.id == ubicacion_id, Ubicacion.activa.is_(True)).first()
    if not ubicacion:
        raise DomainError("Ubicación no encontrada o inactiva.")

    serial_obj = db.query(SerialInventario).filter(SerialInventario.serial == serial_code).first()
    if serial_obj:
        if serial_obj.estado == "EN_BODEGA":
            raise DomainError(f"El serial {serial_code} ya se encuentra EN_BODEGA.")
        serial_obj.producto_id = producto.id
        serial_obj.ubicacion_id = ubicacion.id
        serial_obj.estado = "EN_BODEGA"
    else:
        serial_obj = SerialInventario(
            serial=serial_code,
            producto_id=producto.id,
            ubicacion_id=ubicacion.id,
            estado="EN_BODEGA",
            fecha_ingreso=datetime.now(timezone.utc),
        )
        db.add(serial_obj)
        db.flush()

    op_id = next_operacion_id(db)
    mov = Movimiento(
        operacion_id=op_id,
        tipo_movimiento="ENTRADA",
        serial_id=serial_obj.id,
        ubicacion_origen_id=None,
        ubicacion_destino_id=ubicacion.id,
        motivo=motivo or "Ingreso de mercancía al CEDI",
        usuario_id=usuario_id,
    )
    db.add(mov)
    db.flush()
    serial_obj.ultimo_movimiento_id = mov.id
    db.commit()
    db.refresh(mov)
    return mov


def registrar_reubicacion(
    db: Session,
    raw_serial: str,
    ubicacion_destino_id: int,
    usuario_id: int,
    motivo: str | None = None,
) -> Movimiento:
    serial_code = normalize_serial(raw_serial)
    serial_obj = db.query(SerialInventario).filter(SerialInventario.serial == serial_code).first()
    if not serial_obj or serial_obj.estado != "EN_BODEGA":
        raise DomainError(f"El serial {serial_code} no está disponible en bodega.")

    destino = db.query(Ubicacion).filter(Ubicacion.id == ubicacion_destino_id, Ubicacion.activa.is_(True)).first()
    if not destino:
        raise DomainError("Ubicación destino no encontrada o inactiva.")

    if serial_obj.ubicacion_id == destino.id:
        raise DomainError("El serial ya se encuentra en esa ubicación.")

    origen_id = serial_obj.ubicacion_id
    op_id = next_operacion_id(db)
    mov = Movimiento(
        operacion_id=op_id,
        tipo_movimiento="REUBICACION",
        serial_id=serial_obj.id,
        ubicacion_origen_id=origen_id,
        ubicacion_destino_id=destino.id,
        motivo=motivo or "Reubicación interna en CEDI",
        usuario_id=usuario_id,
    )
    db.add(mov)
    db.flush()

    serial_obj.ubicacion_id = destino.id
    serial_obj.ultimo_movimiento_id = mov.id
    db.commit()
    db.refresh(mov)
    return mov


def registrar_ajuste(
    db: Session,
    tipo_ajuste: str,
    raw_serial: str,
    nuevo_estado: str,
    ubicacion_destino_id: int | None,
    motivo: str,
    usuario_id: int,
    despacho_id: int | None = None,
    movimiento_referencia_id: int | None = None,
) -> Movimiento:
    if tipo_ajuste not in ("AJUSTE_STOCK", "AJUSTE_ERROR_OPERACION", "AJUSTE_ERROR_DESPACHO"):
        raise DomainError("Tipo de ajuste inválido.")
    if not motivo or not motivo.strip():
        raise DomainError("El motivo es obligatorio para cualquier ajuste.")
    if nuevo_estado not in ("EN_BODEGA", "DESPACHADO", "BLOQUEADO", "BAJA"):
        raise DomainError("Estado destino inválido.")

    serial_code = normalize_serial(raw_serial)
    serial_obj = db.query(SerialInventario).filter(SerialInventario.serial == serial_code).first()
    if not serial_obj:
        raise DomainError(f"El serial {serial_code} no existe en el sistema.")

    if nuevo_estado == "EN_BODEGA" and not ubicacion_destino_id:
        raise DomainError("Debes indicar la ubicación destino si el serial queda EN_BODEGA.")

    origen_id = serial_obj.ubicacion_id
    op_id = next_operacion_id(db)
    mov = Movimiento(
        operacion_id=op_id,
        tipo_movimiento=tipo_ajuste,
        serial_id=serial_obj.id,
        ubicacion_origen_id=origen_id,
        ubicacion_destino_id=ubicacion_destino_id if nuevo_estado in ("EN_BODEGA", "BLOQUEADO") else None,
        despacho_id=despacho_id,
        movimiento_referencia_id=movimiento_referencia_id or serial_obj.ultimo_movimiento_id,
        motivo=motivo.strip(),
        usuario_id=usuario_id,
    )
    db.add(mov)
    db.flush()

    serial_obj.estado = nuevo_estado
    serial_obj.ubicacion_id = mov.ubicacion_destino_id
    serial_obj.ultimo_movimiento_id = mov.id
    db.commit()
    db.refresh(mov)
    return mov


def registrar_serial_trocado(
    db: Session,
    raw_serial_registrado: str,
    raw_serial_fisico: str,
    ubicacion_retorno_id: int,
    motivo: str,
    usuario_id: int,
    despacho_id: int | None = None,
) -> tuple[Movimiento, Movimiento]:
    if not motivo or not motivo.strip():
        raise DomainError("El motivo es obligatorio para registrar un SERIAL_TROCADO.")

    s_a_code = normalize_serial(raw_serial_registrado)
    s_b_code = normalize_serial(raw_serial_fisico)
    if s_a_code == s_b_code:
        raise DomainError("Los seriales trocados deben ser distintos.")

    serial_a = db.query(SerialInventario).filter(SerialInventario.serial == s_a_code).first()
    serial_b = db.query(SerialInventario).filter(SerialInventario.serial == s_b_code).first()

    if not serial_a:
        raise DomainError(f"El serial registrado {s_a_code} no existe.")
    if not serial_b:
        raise DomainError(f"El serial físico {s_b_code} no existe.")
    if serial_b.estado != "EN_BODEGA":
        raise DomainError(f"El serial físico {s_b_code} debe estar EN_BODEGA para regularizar su salida.")

    ubic_retorno = db.query(Ubicacion).filter(Ubicacion.id == ubicacion_retorno_id, Ubicacion.activa.is_(True)).first()
    if not ubic_retorno:
        raise DomainError("Ubicación de retorno inválida.")

    op_id = next_operacion_id(db)
    ref_a = serial_a.ultimo_movimiento_id

    if despacho_id is None and ref_a:
        last_mov_a = db.query(Movimiento).filter(Movimiento.id == ref_a).first()
        if last_mov_a:
            despacho_id = last_mov_a.despacho_id

    mov_retorno_a = Movimiento(
        operacion_id=op_id,
        tipo_movimiento="SERIAL_TROCADO",
        serial_id=serial_a.id,
        ubicacion_origen_id=serial_a.ubicacion_id,
        ubicacion_destino_id=ubic_retorno.id,
        despacho_id=despacho_id,
        movimiento_referencia_id=ref_a,
        motivo=f"[Retorno serial trocado por {s_b_code}] {motivo.strip()}",
        usuario_id=usuario_id,
    )
    mov_salida_b = Movimiento(
        operacion_id=op_id,
        tipo_movimiento="SERIAL_TROCADO",
        serial_id=serial_b.id,
        ubicacion_origen_id=serial_b.ubicacion_id,
        ubicacion_destino_id=None,
        despacho_id=despacho_id,
        movimiento_referencia_id=ref_a,
        motivo=f"[Salida real trocada por {s_a_code}] {motivo.strip()}",
        usuario_id=usuario_id,
    )
    db.add(mov_retorno_a)
    db.add(mov_salida_b)
    db.flush()

    serial_a.estado = "EN_BODEGA"
    serial_a.ubicacion_id = ubic_retorno.id
    serial_a.ultimo_movimiento_id = mov_retorno_a.id

    serial_b.estado = "DESPACHADO"
    serial_b.ubicacion_id = None
    serial_b.ultimo_movimiento_id = mov_salida_b.id

    db.commit()
    db.refresh(mov_retorno_a)
    db.refresh(mov_salida_b)
    return mov_retorno_a, mov_salida_b


def registrar_despacho_salidas(
    db: Session,
    tipo_salida: str,
    municipio_destino: str,
    departamento_destino: str,
    direccion_destino: str,
    destinatario: str,
    seriales_raw: list[str],
    usuario_id: int,
    documento_remision: str | None = None,
    observacion: str | None = None,
) -> Despacho:
    if tipo_salida not in ("TRANSFERENCIA", "DOMICILIO_CLIENTE"):
        raise DomainError("Tipo de salida inválido.")

    seriales_limpios = []
    vistos = set()
    for s in seriales_raw:
        if not s.strip():
            continue
        norm = normalize_serial(s)
        if norm not in vistos:
            vistos.add(norm)
            seriales_limpios.append(norm)

    if not seriales_limpios:
        raise DomainError("Debes ingresar al menos un serial para despachar.")

    objetos_serial: list[SerialInventario] = []
    for code in seriales_limpios:
        obj = db.query(SerialInventario).filter(SerialInventario.serial == code).first()
        if not obj:
            raise DomainError(f"El serial {code} no existe en el sistema.")
        if obj.estado != "EN_BODEGA":
            raise DomainError(f"El serial {code} no está EN_BODEGA (estado actual: {obj.estado}).")
        objetos_serial.append(obj)

    cobertura = calcular_cobertura_valle_aburra(municipio_destino)

    despacho = Despacho(
        tipo_salida=tipo_salida,
        cobertura=cobertura,
        municipio_destino=municipio_destino.strip(),
        departamento_destino=departamento_destino.strip() or "Antioquia",
        direccion_destino=direccion_destino.strip(),
        destinatario=destinatario.strip(),
        documento_remision=documento_remision.strip() if documento_remision else None,
        observacion=observacion.strip() if observacion else None,
        usuario_id=usuario_id,
    )
    db.add(despacho)
    db.flush()

    op_id = next_operacion_id(db)
    for obj in objetos_serial:
        mov = Movimiento(
            operacion_id=op_id,
            tipo_movimiento="SALIDA",
            serial_id=obj.id,
            ubicacion_origen_id=obj.ubicacion_id,
            ubicacion_destino_id=None,
            despacho_id=despacho.id,
            motivo=f"Despacho #{despacho.id} ({tipo_salida} - {cobertura})",
            usuario_id=usuario_id,
        )
        db.add(mov)
        db.flush()
        obj.estado = "DESPACHADO"
        obj.ubicacion_id = None
        obj.ultimo_movimiento_id = mov.id

    db.commit()
    db.refresh(despacho)
    return despacho
