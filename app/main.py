from fastapi import FastAPI
from app.api.admin import router as admin_router
from app.api.auth import router as auth_router
from app.api.health import router as health_router
from app.api.tasks import router as tasks_router
from app.core.config import settings

app = FastAPI(title=settings.PROJECT_NAME, debug=settings.DEBUG)

app.include_router(health_router)
app.include_router(auth_router)
app.include_router(tasks_router)
app.include_router(admin_router)
