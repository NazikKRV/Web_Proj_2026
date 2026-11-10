import socket
from collections.abc import Awaitable, Callable
from pathlib import Path
from fastapi import FastAPI, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.tasks import router as tasks_router
from app.core.config import settings

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(title=settings.PROJECT_NAME, debug=settings.DEBUG)


@app.middleware("http")
async def add_backend_instance_header(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    response = await call_next(request)
    instance_id = settings.INSTANCE_NAME or socket.gethostname()
    response.headers["X-Backend-Instance"] = instance_id
    return response


app.include_router(health_router)
app.include_router(auth_router)
app.include_router(tasks_router)
app.include_router(admin_router)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_spa_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")
    