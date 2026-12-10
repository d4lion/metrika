from pathlib import Path
from urllib.parse import urlencode
from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import settings

VIEWS_DIR = Path(__file__).resolve().parent.parent / "views"
templates = Jinja2Templates(directory=str(VIEWS_DIR))


def render(
    request: Request,
    template_name: str,
    context: dict | None = None,
    status_code: int = 200,
):
    ctx = {
        "request": request,
        "app_name": settings.APP_NAME,
        "flash_ok": request.query_params.get("ok"),
        "flash_err": request.query_params.get("err"),
    }
    if context:
        ctx.update(context)
    return templates.TemplateResponse(request, template_name, ctx, status_code=status_code)


def redirect_with_msg(url: str, ok: str | None = None, err: str | None = None) -> RedirectResponse:
    params = {}
    if ok:
        params["ok"] = ok
    if err:
        params["err"] = err
    if params:
        sep = "&" if "?" in url else "?"
        target = f"{url}{sep}{urlencode(params)}"
    else:
        target = url
    return RedirectResponse(url=target, status_code=303)
