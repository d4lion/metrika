from io import BytesIO
from datetime import datetime, timezone
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy.orm import Session, joinedload

from app.domain import normalize_serial, normalize_ubicacion_lookup
from app.models import Despacho, Movimiento, Producto, SerialInventario, Ubicacion
from app.services.seed_service import inferir_tipo_producto
from app.services.wms_service import next_operacion_id


def _create_styled_workbook(sheet_name: str, headers: list[str]) -> tuple[Workbook, object]:
    wb = Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(headers)

    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    for cell in ws[1]:
        cell.fill = header_fill
        cell.font = header_font
    return wb, ws


def _to_bytes(wb: Workbook) -> BytesIO:
    buf = BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf


def export_inventario_xlsx(db: Session) -> BytesIO:
    headers = [
        "id",
        "serial",
        "estado",
        "producto_id",
        "referencia",
        "producto_nombre",
        "ubicacion_id",
        "ubicacion_codigo",
        "area_m2",
        "fecha_ingreso",
    ]
    wb, ws = _create_styled_workbook("Inventario", headers)
    rows = (
        db.query(SerialInventario)
        .options(
            joinedload(SerialInventario.producto),
            joinedload(SerialInventario.ubicacion),
        )
        .order_by(SerialInventario.id.asc())
        .all()
    )
    for s in rows:
        ws.append([
            s.id,
            s.serial,
            s.estado,
            s.producto_id,
            s.producto.referencia if s.producto else "",
            s.producto.nombre if s.producto else "",
            s.ubicacion_id,
            s.ubicacion.codigo if s.ubicacion else "",
            float(s.ubicacion.area_m2) if s.ubicacion else 0,
            s.fecha_ingreso.strftime("%Y-%m-%d %H:%M:%S") if s.fecha_ingreso else "",
        ])
    return _to_bytes(wb)


def export_movimientos_xlsx(db: Session) -> BytesIO:
    headers = [
        "id",
        "operacion_id",
        "tipo_movimiento",
        "serial_id",
        "serial",
        "ubicacion_origen_id",
        "ubicacion_origen",
        "ubicacion_destino_id",
        "ubicacion_destino",
        "despacho_id",
        "movimiento_referencia_id",
        "motivo",
        "usuario_id",
        "usuario",
        "created_at",
    ]
    wb, ws = _create_styled_workbook("Movimientos", headers)
    rows = (
        db.query(Movimiento)
        .options(
            joinedload(Movimiento.serial_obj),
            joinedload(Movimiento.ubicacion_origen),
            joinedload(Movimiento.ubicacion_destino),
            joinedload(Movimiento.usuario),
        )
        .order_by(Movimiento.id.asc())
        .all()
    )
    for m in rows:
        ws.append([
            m.id,
            m.operacion_id,
            m.tipo_movimiento,
            m.serial_id,
            m.serial_obj.serial if m.serial_obj else "",
            m.ubicacion_origen_id,
            m.ubicacion_origen.codigo if m.ubicacion_origen else "",
            m.ubicacion_destino_id,
            m.ubicacion_destino.codigo if m.ubicacion_destino else "",
            m.despacho_id,
            m.movimiento_referencia_id,
            m.motivo or "",
            m.usuario_id,
            m.usuario.username if m.usuario else "",
            m.created_at.strftime("%Y-%m-%d %H:%M:%S") if m.created_at else "",
        ])
    return _to_bytes(wb)


def export_ubicaciones_xlsx(db: Session) -> BytesIO:
    headers = [
        "id",
        "codigo",
        "codigo_normalizado",
        "cedi",
        "area",
        "calle",
        "modulo",
        "nivel",
        "lugar",
        "area_m2",
        "activa",
        "seriales_en_bodega",
    ]
    wb, ws = _create_styled_workbook("Ubicaciones", headers)
    rows = (
        db.query(Ubicacion)
        .options(joinedload(Ubicacion.seriales))
        .order_by(Ubicacion.id.asc())
        .all()
    )
    for u in rows:
        en_bodega = sum(1 for s in u.seriales if s.estado == "EN_BODEGA")
        ws.append([
            u.id,
            u.codigo,
            u.codigo_normalizado,
            u.cedi,
            u.area,
            u.calle,
            u.modulo,
            u.nivel,
            u.lugar,
            float(u.area_m2),
            "SI" if u.activa else "NO",
            en_bodega,
        ])
    return _to_bytes(wb)


def export_despachos_xlsx(db: Session) -> BytesIO:
    headers = [
        "id",
        "tipo_salida",
        "cobertura",
        "municipio_destino",
        "departamento_destino",
        "direccion_destino",
        "destinatario",
        "documento_remision",
        "observacion",
        "usuario_id",
        "created_at",
    ]
    wb, ws = _create_styled_workbook("Despachos", headers)
    rows = db.query(Despacho).order_by(Despacho.id.asc()).all()
    for d in rows:
        ws.append([
            d.id,
            d.tipo_salida,
            d.cobertura,
            d.municipio_destino,
            d.departamento_destino,
            d.direccion_destino,
            d.destinatario,
            d.documento_remision or "",
            d.observacion or "",
            d.usuario_id,
            d.created_at.strftime("%Y-%m-%d %H:%M:%S") if d.created_at else "",
        ])
    return _to_bytes(wb)


def export_productos_plantilla_xlsx() -> BytesIO:
    headers = ["referencia", "nombre", "tipo", "descripcion"]
    wb, ws = _create_styled_workbook("Productos", headers)
    ws.append(["06016182", "NEVERA CHALLENGER CR-317L NF TITANIUM", "NEVERA", "Opcional"])
    return _to_bytes(wb)


def import_productos_xlsx(db: Session, file_bytes: bytes) -> dict[str, int]:
    try:
        wb = load_workbook(BytesIO(file_bytes), data_only=True)
    except Exception as exc:
        raise ValueError("El archivo no es un Excel (.xlsx) válido.") from exc

    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError("El archivo Excel está vacío.")

    raw_headers = [str(c).strip().lower() if c is not None else "" for c in rows[0]]
    col_idx: dict[str, int] = {}
    for idx, h in enumerate(raw_headers):
        if h in ("referencia", "ref", "sku"):
            col_idx["referencia"] = idx
        elif h in ("nombre", "producto", "desc. item", "desc"):
            col_idx["nombre"] = idx
        elif h in ("tipo", "categoria"):
            col_idx["tipo"] = idx
        elif h in ("descripcion", "detalle", "observacion"):
            col_idx["descripcion"] = idx

    if "referencia" not in col_idx or "nombre" not in col_idx:
        raise ValueError("El Excel debe tener al menos las columnas 'referencia' y 'nombre'.")

    existentes = {r[0] for r in db.query(Producto.referencia).all()}
    creados = 0
    omitidos = 0
    nuevos: list[Producto] = []

    for row in rows[1:]:
        if not row:
            continue
        raw_ref = row[col_idx["referencia"]] if col_idx["referencia"] < len(row) else None
        raw_nom = row[col_idx["nombre"]] if col_idx["nombre"] < len(row) else None
        if raw_ref is None or raw_nom is None:
            continue

        ref = str(raw_ref).strip().upper()
        nom = " ".join(str(raw_nom).split())
        if not ref or not nom:
            continue

        if ref in existentes:
            omitidos += 1
            continue

        raw_tipo = row[col_idx["tipo"]] if "tipo" in col_idx and col_idx["tipo"] < len(row) else None
        tipo = str(raw_tipo).strip().upper() if raw_tipo is not None and str(raw_tipo).strip() else inferir_tipo_producto(nom)

        raw_desc = row[col_idx["descripcion"]] if "descripcion" in col_idx and col_idx["descripcion"] < len(row) else None
        desc = str(raw_desc).strip() if raw_desc is not None and str(raw_desc).strip() else None

        existentes.add(ref)
        nuevos.append(Producto(referencia=ref, nombre=nom, tipo=tipo, descripcion=desc, activo=True))
        creados += 1

    if nuevos:
        db.add_all(nuevos)
        db.commit()

    return {"creados": creados, "omitidos": omitidos}


def export_entradas_plantilla_xlsx() -> BytesIO:
    headers = ["serial", "referencia", "ubicacion", "motivo"]
    wb, ws = _create_styled_workbook("Entradas", headers)
    ws.append(["260119'00138", "01016291", "9001010101--01", "Migración inicial CEDI"])
    return _to_bytes(wb)


def import_entradas_masivas_xlsx(db: Session, file_bytes: bytes, usuario_id: int) -> int:
    try:
        wb = load_workbook(BytesIO(file_bytes), data_only=True)
    except Exception as exc:
        raise ValueError("El archivo no es un Excel (.xlsx) válido.") from exc

    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise ValueError("El archivo Excel está vacío.")

    raw_headers = [str(c).strip().lower() if c is not None else "" for c in rows[0]]
    col_idx: dict[str, int] = {}
    for idx, h in enumerate(raw_headers):
        if h in ("serial", "serie"):
            col_idx["serial"] = idx
        elif h in ("referencia", "ref", "sku"):
            col_idx["referencia"] = idx
        elif h in ("ubicacion", "ubicación", "codigo_ubicacion"):
            col_idx["ubicacion"] = idx
        elif h in ("motivo", "observacion", "remision"):
            col_idx["motivo"] = idx

    if not all(k in col_idx for k in ("serial", "referencia", "ubicacion")):
        raise ValueError("El Excel debe tener las columnas 'serial', 'referencia' y 'ubicacion'.")

    productos_map = {
        p.referencia: p
        for p in db.query(Producto).filter(Producto.activo.is_(True)).all()
    }
    ubicaciones_map = {
        u.codigo_normalizado: u
        for u in db.query(Ubicacion).filter(Ubicacion.activa.is_(True)).all()
    }
    seriales_map = {
        s.serial: s
        for s in db.query(SerialInventario).all()
    }

    parsed_rows: list[tuple[str, Producto, Ubicacion, str]] = []
    vistos_excel: set[str] = set()

    for row_num, row in enumerate(rows[1:], start=2):
        if not row or all(c is None or str(c).strip() == "" for c in row):
            continue

        raw_ser = row[col_idx["serial"]] if col_idx["serial"] < len(row) else None
        raw_ref = row[col_idx["referencia"]] if col_idx["referencia"] < len(row) else None
        raw_ub = row[col_idx["ubicacion"]] if col_idx["ubicacion"] < len(row) else None

        if raw_ser is None or raw_ref is None or raw_ub is None:
            raise ValueError(f"Fila {row_num}: serial, referencia y ubicación son obligatorios.")

        serial_code = normalize_serial(str(raw_ser))
        if serial_code in vistos_excel:
            raise ValueError(f"Fila {row_num}: el serial '{serial_code}' está repetido en el Excel.")
        vistos_excel.add(serial_code)

        existing_ser = seriales_map.get(serial_code)
        if existing_ser and existing_ser.estado == "EN_BODEGA":
            raise ValueError(f"Fila {row_num}: el serial '{serial_code}' ya se encuentra EN_BODEGA.")

        ref = str(raw_ref).strip().upper()
        prod = productos_map.get(ref)
        if not prod:
            raise ValueError(f"Fila {row_num}: la referencia '{ref}' no existe o está inactiva.")

        ub_norm = normalize_ubicacion_lookup(str(raw_ub))
        ubic = ubicaciones_map.get(ub_norm)
        if not ubic:
            raise ValueError(f"Fila {row_num}: la ubicación '{raw_ub}' no existe o está inactiva.")

        raw_mot = row[col_idx["motivo"]] if "motivo" in col_idx and col_idx["motivo"] < len(row) else None
        motivo = str(raw_mot).strip() if raw_mot is not None and str(raw_mot).strip() else "Entrada masiva por Excel"

        parsed_rows.append((serial_code, prod, ubic, motivo))

    if not parsed_rows:
        raise ValueError("El archivo Excel no contiene filas válidas para importar.")

    op_id = next_operacion_id(db)
    now_utc = datetime.now(timezone.utc)

    for serial_code, prod, ubic, motivo in parsed_rows:
        s_obj = seriales_map.get(serial_code)
        if s_obj:
            s_obj.producto_id = prod.id
            s_obj.ubicacion_id = ubic.id
            s_obj.estado = "EN_BODEGA"
        else:
            s_obj = SerialInventario(
                serial=serial_code,
                producto_id=prod.id,
                ubicacion_id=ubic.id,
                estado="EN_BODEGA",
                fecha_ingreso=now_utc,
            )
            db.add(s_obj)
            db.flush()

        mov = Movimiento(
            operacion_id=op_id,
            tipo_movimiento="ENTRADA",
            serial_id=s_obj.id,
            ubicacion_origen_id=None,
            ubicacion_destino_id=ubic.id,
            motivo=motivo,
            usuario_id=usuario_id,
        )
        db.add(mov)
        db.flush()
        s_obj.ultimo_movimiento_id = mov.id

    db.commit()
    return len(parsed_rows)
