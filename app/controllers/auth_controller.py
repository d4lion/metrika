from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.auth import (
    ROLES_VALIDOS,
    SESSION_COOKIE,
    SESSION_MAX_AGE,
    create_session_token,
    get_optional_user,
    hash_password,
    require_roles,
    verify_password,
)
from app.controllers.deps import redirect_with_msg, render
from app.database import get_db
from app.models import User

router = APIRouter(tags=["Auth & Usuarios"])


@router.get("/login")
def login_page(request: Request, user: User | None = Depends(get_optional_user)):
    if user:
        return RedirectResponse(url="/", status_code=303)
    return render(request, "auth/login.html", {"active_menu": "login"})


@router.post("/login")
def login_submit(
    request: Request,
    username: str = Form(...),
    password: str = Form(...),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.username == username.strip()).first()
    if not user or not user.activo or not verify_password(password, user.password_hash):
        return render(
            request,
            "auth/login.html",
            {"error": "Usuario o contraseña incorrectos, o cuenta inactiva."},
            status_code=401,
        )

    token = create_session_token(user.id)
    resp = RedirectResponse(url="/", status_code=303)
    resp.set_cookie(
        key=SESSION_COOKIE,
        value=token,
        httponly=True,
        max_age=SESSION_MAX_AGE,
        samesite="lax",
    )
    return resp


@router.get("/logout")
def logout():
    resp = RedirectResponse(url="/login", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


@router.get("/usuarios")
def usuarios_list(
    request: Request,
    user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
):
    usuarios = db.query(User).order_by(User.id.asc()).all()
    return render(
        request,
        "auth/usuarios.html",
        {
            "user": user,
            "usuarios": usuarios,
            "roles": ROLES_VALIDOS,
            "active_menu": "usuarios",
        },
    )


@router.post("/usuarios/crear")
def usuarios_crear(
    username: str = Form(...),
    nombre: str = Form(...),
    password: str = Form(...),
    rol: str = Form(...),
    user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
):
    uname = username.strip().lower()
    if not uname or len(password) < 4:
        return redirect_with_msg("/usuarios", err="Usuario inválido o contraseña muy corta (mínimo 4 caracteres).")
    if rol not in ROLES_VALIDOS:
        return redirect_with_msg("/usuarios", err="Rol inválido.")
    if db.query(User).filter(User.username == uname).first():
        return redirect_with_msg("/usuarios", err=f"El usuario '{uname}' ya existe.")

    nuevo = User(
        username=uname,
        nombre=nombre.strip(),
        password_hash=hash_password(password),
        rol=rol,
        activo=True,
    )
    db.add(nuevo)
    db.commit()
    return redirect_with_msg("/usuarios", ok=f"Usuario '{uname}' creado correctamente.")


@router.post("/usuarios/{target_id}/actualizar")
def usuarios_actualizar(
    target_id: int,
    rol: str = Form(...),
    activo: str | None = Form(None),
    nueva_password: str = Form(""),
    user: User = Depends(require_roles("ADMIN")),
    db: Session = Depends(get_db),
):
    target = db.query(User).filter(User.id == target_id).first()
    if not target:
        return redirect_with_msg("/usuarios", err="Usuario no encontrado.")
    if rol not in ROLES_VALIDOS:
        return redirect_with_msg("/usuarios", err="Rol inválido.")
    if target.id == user.id and not activo:
        return redirect_with_msg("/usuarios", err="No puedes desactivar tu propio usuario administrador.")

    target.rol = rol
    target.activo = activo == "on"
    if nueva_password.strip():
        if len(nueva_password.strip()) < 4:
            return redirect_with_msg("/usuarios", err="La nueva contraseña debe tener al menos 4 caracteres.")
        target.password_hash = hash_password(nueva_password.strip())

    db.commit()
    return redirect_with_msg("/usuarios", ok=f"Usuario '{target.username}' actualizado.")
