from datetime import datetime, timezone
from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(60), unique=True, nullable=False, index=True)
    nombre: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    rol: Mapped[str] = mapped_column(String(20), nullable=False, default="OPERADOR")  # ADMIN | OPERADOR | CONSULTA
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class Ubicacion(Base):
    __tablename__ = "ubicaciones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    codigo: Mapped[str] = mapped_column(String(24), unique=True, nullable=False, index=True)
    codigo_normalizado: Mapped[str] = mapped_column(String(20), unique=True, nullable=False, index=True)
    cedi: Mapped[str] = mapped_column(String(2), nullable=False, index=True)
    area: Mapped[str] = mapped_column(String(2), nullable=False, index=True)
    calle: Mapped[str] = mapped_column(String(2), nullable=False, index=True)
    modulo: Mapped[str] = mapped_column(String(2), nullable=False, index=True)
    nivel: Mapped[str] = mapped_column(String(2), nullable=False, default="00", index=True)
    lugar: Mapped[str] = mapped_column(String(2), nullable=False)
    area_m2: Mapped[float] = mapped_column(Numeric(10, 4), nullable=False, default=0)
    activa: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    observacion: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    seriales: Mapped[list["SerialInventario"]] = relationship("SerialInventario", back_populates="ubicacion")


class Producto(Base):
    __tablename__ = "productos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    referencia: Mapped[str] = mapped_column(String(80), unique=True, nullable=False, index=True)
    nombre: Mapped[str] = mapped_column(String(180), nullable=False)
    tipo: Mapped[str] = mapped_column(String(50), nullable=False, default="GENERAL", index=True)
    descripcion: Mapped[str | None] = mapped_column(Text, nullable=True)
    activo: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    seriales: Mapped[list["SerialInventario"]] = relationship("SerialInventario", back_populates="producto")


class SerialInventario(Base):
    __tablename__ = "seriales"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    serial: Mapped[str] = mapped_column(String(120), unique=True, nullable=False, index=True)
    producto_id: Mapped[int] = mapped_column(ForeignKey("productos.id"), nullable=False, index=True)
    ubicacion_id: Mapped[int | None] = mapped_column(ForeignKey("ubicaciones.id"), nullable=True, index=True)
    estado: Mapped[str] = mapped_column(String(20), nullable=False, default="EN_BODEGA", index=True)
    ultimo_movimiento_id: Mapped[int | None] = mapped_column(
        ForeignKey("movimientos.id", use_alter=True, name="fk_serial_ultimo_mov"),
        nullable=True,
    )
    fecha_ingreso: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)

    producto: Mapped["Producto"] = relationship("Producto", back_populates="seriales")
    ubicacion: Mapped["Ubicacion | None"] = relationship("Ubicacion", back_populates="seriales")
    movimientos: Mapped[list["Movimiento"]] = relationship(
        "Movimiento",
        back_populates="serial_obj",
        foreign_keys="Movimiento.serial_id",
        order_by="Movimiento.id.desc()",
    )


class Despacho(Base):
    __tablename__ = "despachos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    tipo_salida: Mapped[str] = mapped_column(String(30), nullable=False, index=True)  # TRANSFERENCIA | DOMICILIO_CLIENTE
    cobertura: Mapped[str] = mapped_column(String(30), nullable=False, index=True)  # DENTRO_VALLE_ABURRA | FUERA_VALLE_ABURRA
    municipio_destino: Mapped[str] = mapped_column(String(120), nullable=False)
    departamento_destino: Mapped[str] = mapped_column(String(120), nullable=False, default="Antioquia")
    direccion_destino: Mapped[str] = mapped_column(String(255), nullable=False)
    destinatario: Mapped[str] = mapped_column(String(160), nullable=False)
    documento_remision: Mapped[str | None] = mapped_column(String(80), nullable=True)
    observacion: Mapped[str | None] = mapped_column(Text, nullable=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    usuario: Mapped["User"] = relationship("User")
    movimientos: Mapped[list["Movimiento"]] = relationship("Movimiento", back_populates="despacho")


class Movimiento(Base):
    __tablename__ = "movimientos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    operacion_id: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    tipo_movimiento: Mapped[str] = mapped_column(String(35), nullable=False, index=True)
    serial_id: Mapped[int] = mapped_column(ForeignKey("seriales.id"), nullable=False, index=True)
    ubicacion_origen_id: Mapped[int | None] = mapped_column(ForeignKey("ubicaciones.id"), nullable=True)
    ubicacion_destino_id: Mapped[int | None] = mapped_column(ForeignKey("ubicaciones.id"), nullable=True)
    despacho_id: Mapped[int | None] = mapped_column(ForeignKey("despachos.id"), nullable=True, index=True)
    movimiento_referencia_id: Mapped[int | None] = mapped_column(ForeignKey("movimientos.id"), nullable=True)
    motivo: Mapped[str | None] = mapped_column(Text, nullable=True)
    usuario_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    serial_obj: Mapped["SerialInventario"] = relationship(
        "SerialInventario",
        back_populates="movimientos",
        foreign_keys=[serial_id],
    )
    ubicacion_origen: Mapped["Ubicacion | None"] = relationship("Ubicacion", foreign_keys=[ubicacion_origen_id])
    ubicacion_destino: Mapped["Ubicacion | None"] = relationship("Ubicacion", foreign_keys=[ubicacion_destino_id])
    despacho: Mapped["Despacho | None"] = relationship("Despacho", back_populates="movimientos")
    usuario: Mapped["User"] = relationship("User")


class Conteo(Base):
    __tablename__ = "conteos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    titulo: Mapped[str] = mapped_column(String(160), nullable=False)
    estado: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDIENTE", index=True)
    # PENDIENTE | EN_PROGRESO | CERRADO_SIN_AJUSTE | AJUSTADO | CANCELADO
    asignado_a_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    creado_por_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    observacion: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    cerrado_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    asignado_a: Mapped["User"] = relationship("User", foreign_keys=[asignado_a_id])
    creado_por: Mapped["User"] = relationship("User", foreign_keys=[creado_por_id])
    detalles: Mapped[list["ConteoDetalle"]] = relationship(
        "ConteoDetalle",
        back_populates="conteo",
        order_by="ConteoDetalle.orden_ruta.asc(), ConteoDetalle.id.asc()",
        cascade="all, delete-orphan",
    )


class ConteoDetalle(Base):
    __tablename__ = "conteo_detalles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conteo_id: Mapped[int] = mapped_column(ForeignKey("conteos.id"), nullable=False, index=True)
    orden_ruta: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    ubicacion_id: Mapped[int] = mapped_column(ForeignKey("ubicaciones.id"), nullable=False, index=True)
    serial_id: Mapped[int | None] = mapped_column(ForeignKey("seriales.id"), nullable=True, index=True)
    serial_esperado: Mapped[str] = mapped_column(String(120), nullable=False)
    referencia_esperada: Mapped[str] = mapped_column(String(80), nullable=False)
    nombre_esperado: Mapped[str] = mapped_column(String(180), nullable=False)
    estado_item: Mapped[str] = mapped_column(String(30), nullable=False, default="PENDIENTE")
    # PENDIENTE | CONFIRMADO | FALTANTE | REUBICADO_AQUI
    ubicacion_encontrada_id: Mapped[int | None] = mapped_column(ForeignKey("ubicaciones.id"), nullable=True)
    observacion: Mapped[str | None] = mapped_column(Text, nullable=True)

    conteo: Mapped["Conteo"] = relationship("Conteo", back_populates="detalles")
    ubicacion: Mapped["Ubicacion"] = relationship("Ubicacion", foreign_keys=[ubicacion_id])
    ubicacion_encontrada: Mapped["Ubicacion | None"] = relationship("Ubicacion", foreign_keys=[ubicacion_encontrada_id])
    serial_obj: Mapped["SerialInventario | None"] = relationship("SerialInventario")
