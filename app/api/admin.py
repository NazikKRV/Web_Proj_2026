from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, func, select
from app.api.deps import get_current_admin
from app.core.config import settings
from app.db import get_session
from app.models.task import MatrixTask, TaskStatus
from app.models.user import User
from app.schemas.task import AdminSystemOverview, AdminTaskItem, MatrixTaskRead
from app.services.queue_service import enrich_task_with_queue_info
from app.worker.celery_app import celery_app

router = APIRouter(prefix="/api/admin", tags=["admin"])


@router.get("/overview", response_model=AdminSystemOverview)
def get_admin_system_overview(
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
    _: User = Depends(get_current_admin),
) -> AdminSystemOverview:
    active_count = session.exec(
        select(func.count(MatrixTask.id)).where(
            MatrixTask.status == TaskStatus.PROCESSING
        )
    ).one()
    queued_count = session.exec(
        select(func.count(MatrixTask.id)).where(
            MatrixTask.status == TaskStatus.QUEUED
        )
    ).one()
    completed_count = session.exec(
        select(func.count(MatrixTask.id)).where(
            MatrixTask.status == TaskStatus.COMPLETED
        )
    ).one()
    failed_timeout_count = session.exec(
        select(func.count(MatrixTask.id)).where(
            MatrixTask.status.in_([TaskStatus.FAILED, TaskStatus.TIMEOUT])
        )
    ).one()
    cancelled_count = session.exec(
        select(func.count(MatrixTask.id)).where(
            MatrixTask.status == TaskStatus.CANCELLED
        )
    ).one()

    workers_online: list[str] = []
    try:
        ping_resp = celery_app.control.inspect(timeout=0.5).ping()
        if isinstance(ping_resp, dict):
            workers_online = list(ping_resp.keys())
    except Exception:
        workers_online = []

    concurrency = max(1, settings.CELERY_WORKER_CONCURRENCY)
    total_capacity = concurrency * max(1, len(workers_online))
    load_percent = round(min(100.0, (active_count / total_capacity) * 100.0), 1)

    rows = session.exec(
        select(MatrixTask, User.username)
        .join(User, MatrixTask.user_id == User.id)
        .order_by(MatrixTask.created_at.desc())
        .limit(limit)
    ).all()

    admin_tasks: list[AdminTaskItem] = []
    for task_obj, username in rows:
        enriched = enrich_task_with_queue_info(session, task_obj)
        admin_tasks.append(
            AdminTaskItem(
                **enriched.model_dump(),
                username=username,
            )
        )

    return AdminSystemOverview(
        instance_name=settings.INSTANCE_NAME,
        worker_concurrency_limit=total_capacity,
        active_tasks_count=active_count,
        queued_tasks_count=queued_count,
        completed_tasks_count=completed_count,
        failed_or_timeout_count=failed_timeout_count,
        cancelled_tasks_count=cancelled_count,
        cluster_load_percent=load_percent,
        workers_online=workers_online,
        tasks=admin_tasks,
    )


@router.post("/tasks/{task_id}/cancel", response_model=MatrixTaskRead)
def admin_cancel_task(
    task_id: int,
    session: Session = Depends(get_session),
    _: User = Depends(get_current_admin),
) -> MatrixTaskRead:
    task = session.get(MatrixTask, task_id)
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found",
        )

    if task.status not in (TaskStatus.QUEUED, TaskStatus.PROCESSING):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Cannot cancel task in {task.status.value} state",
        )

    if task.celery_task_id:
        try:
            celery_app.control.revoke(task.celery_task_id, terminate=True)
        except Exception:
            pass

    task.status = TaskStatus.CANCELLED
    task.current_step = "Terminated by administrator"
    task.queue_position = None
    task.finished_at = datetime.now(timezone.utc)
    session.add(task)
    session.commit()
    session.refresh(task)
    return enrich_task_with_queue_info(session, task)
