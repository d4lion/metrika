import os
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DatabaseError
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.domain import calcular_cobertura_valle_aburra
from app.main import app
from app.models import Movimiento, Producto, SerialInventario, Ubicacion, User
from app.services.seed_service import seed_initial_data
from app.services.wms_service import (
    crear_ubicacion,
    find_ubicacion_by_codigo,
    registrar_ajuste,
    registrar_despacho_salidas,
    registrar_entrada,
    registrar_reubicacion,
    registrar_serial_trocado,
)

TEST_DB_PATH = "test_metrika_wms.db"


@pytest.fixture()
def db_session():
    if os.path.exists(TEST_DB_PATH):
        os.remove(TEST_DB_PATH)
    engine = create_engine(f"sqlite:///{TEST_DB_PATH}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)

    with engine.begin() as conn:
        conn.execute(text("""
            CREATE TRIGGER IF NOT EXISTS trg_movimientos_no_update
            BEFORE UPDATE ON movimientos
            BEGIN
                SELECT RAISE(ABORT, 'Los movimientos del WMS son inmutables');
            END;
        """))
        conn.execute(text("""
            CREATE TRIGGER IF NOT EXISTS trg_movimientos_no_delete
            BEFORE DELETE ON movimientos
            BEGIN
                SELECT RAISE(ABORT, 'Los movimientos del WMS son inmutables');
            END;
        """))

    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = TestingSessionLocal()
    seed_initial_data(db)
    try:
        yield db
    finally:
        db.close()
        engine.dispose()
        if os.path.exists(TEST_DB_PATH):
            os.remove(TEST_DB_PATH)


def test_produccion_sin_seed_y_bulk_productos_excel(db_session):
    from io import BytesIO
    from openpyxl import Workbook

    # En producción no se cargan productos, ubicaciones ni seriales de prueba automáticamente
    admin = db_session.query(User).filter(User.username == "admin").first()
    assert admin is not None and admin.id == 1
    assert db_session.query(Producto).count() == 0
    assert db_session.query(Ubicacion).count() == 0
    assert db_session.query(SerialInventario).count() == 0

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        client.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False)

        tpl = client.get("/productos/plantilla")
        assert tpl.status_code == 200 and "spreadsheetml" in tpl.headers["content-type"]

        wb = Workbook()
        ws = wb.active
        ws.append(["referencia", "nombre", "tipo", "descripcion"])
        ws.append(["REF-BULK-1", "NEVERA CHALLENGER 300L", "", "De prueba"])
        ws.append(["REF-BULK-2", "LAVADORA LG 15KG", "LAVADORA", ""])
        ws.append(["REF-BULK-1", "DUPLICADA", "", ""])
        buf = BytesIO()
        wb.save(buf)
        buf.seek(0)

        res = client.post(
            "/productos/importar",
            files={"archivo": ("productos.xlsx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            follow_redirects=True,
        )
        assert res.status_code == 200
        assert "2 productos creados" in res.text
        p1 = db_session.query(Producto).filter(Producto.referencia == "REF-BULK-1").first()
        p2 = db_session.query(Producto).filter(Producto.referencia == "REF-BULK-2").first()
        assert p1 is not None and p1.tipo == "NEVERA"
        assert p2 is not None and p2.tipo == "LAVADORA"

        # Crear ubicación y probar entrada masiva de seriales por Excel
        crear_ubicacion(db_session, "9001010101--01", area_m2=1.5)
        tpl_ent = client.get("/movimientos/entrada-masiva/plantilla")
        assert tpl_ent.status_code == 200 and "spreadsheetml" in tpl_ent.headers["content-type"]

        wb2 = Workbook()
        ws2 = wb2.active
        ws2.append(["serial", "referencia", "ubicacion", "motivo"])
        ws2.append(["SN-MAS-1", "REF-BULK-1", "9001010101--01", "Migración"])
        ws2.append(["SN-MAS-2", "REF-BULK-2", "900101010101", "Migración sin guiones"])
        buf2 = BytesIO()
        wb2.save(buf2)
        buf2.seek(0)

        res_ent = client.post(
            "/movimientos/entrada-masiva",
            files={"archivo": ("entradas.xlsx", buf2.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
            follow_redirects=True,
        )
        assert res_ent.status_code == 200
        assert "2 unidades ingresadas" in res_ent.text
        assert db_session.query(SerialInventario).filter(SerialInventario.estado == "EN_BODEGA").count() == 2
    finally:
        app.dependency_overrides.clear()


def test_ubicaciones_10_y_12_digitos_y_multiples_seriales(db_session):
    u1 = crear_ubicacion(db_session, "90010101--01", area_m2=2.5)
    u2 = crear_ubicacion(db_session, "900204050102", area_m2=3.0)
    assert u1.codigo == "90010101--01"
    assert u2.codigo == "9002040501--02"
    assert u2.cedi == "90" and u2.area == "02" and u2.calle == "04" and u2.modulo == "05" and u2.nivel == "01" and u2.lugar == "02"
    assert find_ubicacion_by_codigo(db_session, "9001010101").id == u1.id
    assert find_ubicacion_by_codigo(db_session, "9002040501--02").id == u2.id

    prod = Producto(referencia="REF-01", nombre="Nevera 300L")
    db_session.add(prod)
    db_session.commit()
    db_session.refresh(prod)

    registrar_entrada(db_session, "SN-100", prod.id, u1.id, usuario_id=1)
    registrar_entrada(db_session, "SN-101", prod.id, u1.id, usuario_id=1)

    en_u1 = db_session.query(SerialInventario).filter(SerialInventario.ubicacion_id == u1.id).all()
    assert len(en_u1) == 2


def test_ledger_inmutable_bloquea_update_y_delete(db_session):
    u1 = crear_ubicacion(db_session, "90010101--01", area_m2=1.5)
    prod = Producto(referencia="REF-02", nombre="Lavadora")
    db_session.add(prod)
    db_session.commit()
    db_session.refresh(prod)

    mov = registrar_entrada(db_session, "SN-200", prod.id, u1.id, usuario_id=1)

    with pytest.raises(DatabaseError):
        db_session.execute(text("UPDATE movimientos SET motivo = 'Alterado' WHERE id = :id"), {"id": mov.id})
        db_session.commit()
    db_session.rollback()

    with pytest.raises(DatabaseError):
        db_session.execute(text("DELETE FROM movimientos WHERE id = :id"), {"id": mov.id})
        db_session.commit()
    db_session.rollback()


def test_despachos_valle_aburra_y_serial_trocado(db_session):
    u1 = crear_ubicacion(db_session, "90010101--01", area_m2=2.0)
    u2 = crear_ubicacion(db_session, "90010101--02", area_m2=2.0)
    prod = Producto(referencia="REF-03", nombre="Televisor 55")
    db_session.add(prod)
    db_session.commit()
    db_session.refresh(prod)

    registrar_entrada(db_session, "SN-A", prod.id, u1.id, usuario_id=1)
    registrar_entrada(db_session, "SN-B", prod.id, u2.id, usuario_id=1)

    assert calcular_cobertura_valle_aburra("Itagüí") == "DENTRO_VALLE_ABURRA"
    assert calcular_cobertura_valle_aburra("Rionegro") == "FUERA_VALLE_ABURRA"

    desp = registrar_despacho_salidas(
        db_session,
        tipo_salida="DOMICILIO_CLIENTE",
        municipio_destino="Envigado",
        departamento_destino="Antioquia",
        direccion_destino="Calle 30 Sur # 43-10",
        destinatario="Cliente Final",
        seriales_raw=["SN-A"],
        usuario_id=1,
    )
    assert desp.cobertura == "DENTRO_VALLE_ABURRA"

    m_ret, m_sal = registrar_serial_trocado(
        db_session,
        raw_serial_registrado="SN-A",
        raw_serial_fisico="SN-B",
        ubicacion_retorno_id=u1.id,
        motivo="Error de lectura en despacho",
        usuario_id=1,
    )
    assert m_ret.operacion_id == m_sal.operacion_id
    assert m_ret.despacho_id == desp.id

    s_a = db_session.query(SerialInventario).filter(SerialInventario.serial == "SN-A").first()
    s_b = db_session.query(SerialInventario).filter(SerialInventario.serial == "SN-B").first()
    assert s_a.estado == "EN_BODEGA" and s_a.ubicacion_id == u1.id
    assert s_b.estado == "DESPACHADO" and s_b.ubicacion_id is None

    registrar_reubicacion(db_session, "SN-A", u2.id, usuario_id=1)
    registrar_ajuste(
        db_session,
        tipo_ajuste="AJUSTE_ERROR_OPERACION",
        raw_serial="SN-A",
        nuevo_estado="BLOQUEADO",
        ubicacion_destino_id=u2.id,
        motivo="Revisión de empaque",
        usuario_id=1,
    )
    db_session.refresh(s_a)
    assert s_a.estado == "BLOQUEADO"


def test_web_login_tarjetas_inicio_y_rutas(db_session):
    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        r = client.get("/", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/login"

        r_login = client.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False)
        assert r_login.status_code == 303 and r_login.headers["location"] == "/"

        home = client.get("/")
        assert home.status_code == 200
        assert "launcher-card" in home.text

        for path in ["/ubicaciones", "/productos", "/inventario", "/kardex", "/cementerio", "/conteos", "/movimientos", "/despachos", "/usuarios"]:
            resp = client.get(path)
            assert resp.status_code == 200

        xlsx = client.get("/ubicaciones/exportar")
        assert xlsx.status_code == 200
        assert "spreadsheetml" in xlsx.headers["content-type"]
    finally:
        app.dependency_overrides.clear()


def test_consulta_inventario_kardex_y_cementerio(db_session):
    u1 = crear_ubicacion(db_session, "90010101--01", area_m2=2.0)
    u2 = crear_ubicacion(db_session, "90010101--02", area_m2=2.0)
    prod = Producto(referencia="REF-99", nombre="NEVERA ESPECIAL TITANIUM")
    db_session.add(prod)
    db_session.commit()
    db_session.refresh(prod)

    registrar_entrada(db_session, "SN-VIVO", prod.id, u1.id, usuario_id=1)
    registrar_entrada(db_session, "SN-SALE", prod.id, u2.id, usuario_id=1)

    registrar_despacho_salidas(
        db_session,
        tipo_salida="DOMICILIO_CLIENTE",
        municipio_destino="Medellín",
        departamento_destino="Antioquia",
        direccion_destino="Calle 10 # 20-30",
        destinatario="Cliente Test",
        seriales_raw=["SN-SALE"],
        usuario_id=1,
    )

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        client.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False)

        # Inventario visible: contiene SN-VIVO pero NO SN-SALE
        inv_ref = client.get("/inventario?modo=referencia&q=REF-99")
        assert inv_ref.status_code == 200
        assert "SN-VIVO" in inv_ref.text
        assert "90010101--01" in inv_ref.text
        assert "SN-SALE" not in inv_ref.text

        inv_nom = client.get("/inventario?modo=nombre&q=TITANIUM")
        assert inv_nom.status_code == 200
        assert "SN-VIVO" in inv_nom.text

        # Cementerio: contiene SN-SALE y NO SN-VIVO
        cem = client.get("/cementerio?q=SN-SALE")
        assert cem.status_code == 200
        assert "SN-SALE" in cem.text
        assert "Medellín" in cem.text

        # Despachos: contiene el producto enviado en el detalle JSON sin romper atributos
        desp_page = client.get("/despachos")
        assert desp_page.status_code == 200
        assert "SN-SALE" in desp_page.text
        assert "verDetalle(1)" in desp_page.text

        # Kardex por referencia y por serial: conserva ambos movimientos
        kardex_ref = client.get("/kardex?tipo=referencia&q=REF-99")
        assert kardex_ref.status_code == 200
        assert "SN-SALE" in kardex_ref.text
        assert "SN-VIVO" in kardex_ref.text

        kardex_ser = client.get("/kardex?tipo=serial&q=SN-SALE")
        assert kardex_ser.status_code == 200
        assert "SALIDA" in kardex_ser.text
    finally:
        app.dependency_overrides.clear()


def test_conteo_ruteado_reubicacion_y_estados_cierre(db_session):
    from app.services.conteo_service import (
        cerrar_conteo,
        crear_conteo_ruteado,
        marcar_detalle_conteo,
        registrar_serial_en_ubicacion_ruta,
    )

    u1 = crear_ubicacion(db_session, "90010101--01", area_m2=2.0)
    u2 = crear_ubicacion(db_session, "90010101--02", area_m2=2.0)
    prod = Producto(referencia="REF-CONTEO", nombre="Lavadora Prueba")
    db_session.add(prod)
    db_session.commit()
    db_session.refresh(prod)

    registrar_entrada(db_session, "SN-C1", prod.id, u1.id, usuario_id=1)
    registrar_entrada(db_session, "SN-C2", prod.id, u2.id, usuario_id=1)

    # 1. Crear conteo ruteado automático: Jornada #1 para todos los artículos
    c1 = crear_conteo_ruteado(db_session, asignado_a_id=1, creado_por_id=1)
    assert c1.titulo == "Jornada #1"
    assert c1.estado == "PENDIENTE"
    assert len(c1.detalles) == 2
    assert c1.detalles[0].ubicacion_id == u1.id and c1.detalles[0].orden_ruta == 1
    assert c1.detalles[1].ubicacion_id == u2.id and c1.detalles[1].orden_ruta == 2

    # Confirmar SN-C1 en u1 y encontrar SN-C2 físicamente en u1 (estaba en u2)
    marcar_detalle_conteo(db_session, c1.id, c1.detalles[0].id, "CONFIRMADO")
    msg = registrar_serial_en_ubicacion_ruta(db_session, c1.id, u1.id, 1, "SN-C2")
    assert "reubicar" in msg.lower()

    # Cerrar con ajuste -> debe reubicar SN-C2 a u1 en el ledger
    cerrar_conteo(db_session, c1.id, "AJUSTAR", usuario_id=1)
    db_session.refresh(c1)
    assert c1.estado == "AJUSTADO"
    s2 = db_session.query(SerialInventario).filter(SerialInventario.serial == "SN-C2").first()
    assert s2.ubicacion_id == u1.id

    # 2. Conteo cerrado sin ajuste y cancelado
    c2 = crear_conteo_ruteado(db_session, asignado_a_id=1, creado_por_id=1)
    assert c2.titulo == "Jornada #2"
    cerrar_conteo(db_session, c2.id, "CERRAR_SIN_AJUSTE", usuario_id=1)
    assert c2.estado == "CERRADO_SIN_AJUSTE"

    c3 = crear_conteo_ruteado(db_session, asignado_a_id=1, creado_por_id=1)
    assert c3.titulo == "Jornada #3"
    cerrar_conteo(db_session, c3.id, "CANCELAR", usuario_id=1)
    assert c3.estado == "CANCELADO"

    # 3. Verificar ruta HTTP de creación, tramo Desde->Hasta y traslado inmediato
    registrar_entrada(db_session, "SN-C3", prod.id, u2.id, usuario_id=1)

    def _override_db():
        yield db_session

    app.dependency_overrides[get_db] = _override_db
    try:
        client = TestClient(app)
        client.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False)
        r_create = client.post("/conteos/crear", data={"asignado_a_id": "1", "observacion": ""}, follow_redirects=True)
        assert r_create.status_code == 200
        assert "Jornada #4" in r_create.text
        assert "90010101--01" in r_create.text
        assert "90010101--02" in r_create.text
        assert "jornadaApp()" in r_create.text

        # Escaneo JSON: confirmado y luego duplicado
        r_scan1 = client.post(
            "/conteos/4/escanear",
            headers={"X-Requested-With": "fetch"},
            data={"ubicacion_id": str(u1.id), "orden_ruta": "1", "serial": "SN-C1"},
        )
        assert r_scan1.status_code == 200 and r_scan1.json()["outcome"] == "confirmed"

        r_dup = client.post(
            "/conteos/4/escanear",
            headers={"X-Requested-With": "fetch"},
            data={"ubicacion_id": str(u1.id), "orden_ruta": "1", "serial": "SN-C1"},
        )
        assert r_dup.status_code == 200 and r_dup.json()["outcome"] == "duplicate"

        # Escaneo JSON: serial de otra ubicación -> relocate_prompt
        r_rel = client.post(
            "/conteos/4/escanear",
            headers={"X-Requested-With": "fetch"},
            data={"ubicacion_id": str(u1.id), "orden_ruta": "1", "serial": "SN-C3"},
        )
        assert r_rel.status_code == 200 and r_rel.json()["outcome"] == "relocate_prompt"

        # Escaneo JSON: serial inexistente -> error 400 (no permite sobrantes sin producto)
        r_sur = client.post(
            "/conteos/4/escanear",
            headers={"X-Requested-With": "fetch"},
            data={"ubicacion_id": str(u1.id), "orden_ruta": "1", "serial": "SN-INEXISTENTE-999"},
        )
        assert r_sur.status_code == 400 and r_sur.json()["outcome"] == "error"

        # Confirmar grupo por referencia en u1 (confirma SN-C2)
        r_grp = client.post(
            "/conteos/4/confirmar-grupo",
            data={"ubicacion_id": str(u1.id), "referencia": "REF-CONTEO"},
        )
        assert r_grp.status_code == 200 and len(r_grp.json()["updated_ids"]) == 1
    finally:
        app.dependency_overrides.clear()
