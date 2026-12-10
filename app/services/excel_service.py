from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from sqlalchemy.orm import Session, joinedload

from app.models import Despacho, Movimiento, SerialInventario, Ubicacion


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
