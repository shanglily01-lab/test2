"""Local entry point for the project rolling wallet without live trading services."""
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse

from app.api.auth_api import router as auth_router
from app.api.paper_roll_api import router
from app.auth.auth_service import init_auth_service
from app.services.paper_roll import schedule_tick
from app.utils.config_loader import load_config
from app.web.template_pages import render_desktop_page


async def run_wallet():
    while True:
        schedule_tick()
        await asyncio.sleep(20)


@asynccontextmanager
async def lifespan(app):
    cfg = load_config()
    init_auth_service(cfg['database']['mysql'], cfg.get('auth', {}))
    task = asyncio.create_task(run_wallet())
    try:
        yield
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.state.roll_only = True
app.include_router(router)
for route in auth_router.routes:
    if route.path in {'/auth/login', '/auth/me', '/auth/refresh', '/auth/verify', '/auth/logout'}:
        app.add_api_route('/api'+route.path, route.endpoint, methods=route.methods)


@app.get('/')
def home():
    return RedirectResponse('/paper_roll')


@app.get('/login')
def login(request: Request):
    return render_desktop_page(request, 'login.html')
