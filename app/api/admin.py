from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, func, select
from app.api.deps import get_current_admin
from app.core.config import settings
from app.db import get_session
from app.models.task import MatrixTask, TaskStatus
from app.models.user import User
from app.schemas.task import (
    AdminSystemOverview,
    AdminTaskItem,
    MatrixTaskRead,
    WorkerScaleRequest,
    WorkerScaleResponse,
)
from app.services.queue_service import enrich_task_with_queue_info
from app.worker.celery_app import celery_app

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _get_current_worker_concurrency() -> tuple[list[str], int]:
    workers_online: list[str] = []
    total_concurrency = 0
    try:
        stats_resp = celery_app.control.inspect(timeout=0.6).stats()
        if isinstance(stats_resp, dict):
            workers_online = list(stats_resp.keys())
            for worker_data in stats_resp.values():
                if isinstance(worker_data, dict):
                    pool_info = worker_data.get("pool", {})
                    processes = pool_info.get("processes", [])
                    if isinstance(processes, list) and processes:
                        total_concurrency += len(processes)
                    else:
                        max_c = pool_info.get("max-concurrency")
                        if isinstance(max_c, int):
                            total_concurrency += max_c
    except Exception:
        workers_online = []

    if total_concurrency <= 0:
        total_concurrency = settings.CELERY_WORKER_CONCURRENCY * max(
            1, len(workers_online)
        )
    return workers_online, total_concurrency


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

    workers_online, total_capacity = _get_current_worker_concurrency()
    load_percent = round(
        min(100.0, (active_count / max(1, total_capacity)) * 100.0), 1
    )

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
        max_worker_concurrency_limit=settings.MAX_WORKER_CONCURRENCY,
        max_backend_instances_limit=settings.MAX_BACKEND_INSTANCES,
        active_tasks_count=active_count,
        queued_tasks_count=queued_count,
        completed_tasks_count=completed_count,
        failed_or_timeout_count=failed_timeout_count,
        cancelled_tasks_count=cancelled_count,
        cluster_load_percent=load_percent,
        workers_online=workers_online,
        tasks=admin_tasks,
    )


@router.post("/scale", response_model=WorkerScaleResponse)
def scale_worker_pool(
    payload: WorkerScaleRequest,
    _: User = Depends(get_current_admin),
) -> WorkerScaleResponse:
    _, current_cap = _get_current_worker_concurrency()

    if payload.action == "scale_up":
        if current_cap >= settings.MAX_WORKER_CONCURRENCY:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Maximum horizontal worker capacity reached ({settings.MAX_WORKER_CONCURRENCY})",
            )
        grow_by = min(payload.step, settings.MAX_WORKER_CONCURRENCY - current_cap)
        try:
            celery_app.control.pool_grow(n=grow_by)
        except Exception:
            pass
        new_cap = current_cap + grow_by
        settings.CELERY_WORKER_CONCURRENCY = new_cap
        return WorkerScaleResponse(
            previous_concurrency=current_cap,
            current_concurrency=new_cap,
            max_concurrency_limit=settings.MAX_WORKER_CONCURRENCY,
            message=f"Scaled up worker pool from {current_cap} to {new_cap} processes",
        )

    if current_cap <= settings.MIN_WORKER_CONCURRENCY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Minimum worker capacity reached ({settings.MIN_WORKER_CONCURRENCY})",
        )
    shrink_by = min(payload.step, current_cap - settings.MIN_WORKER_CONCURRENCY)
    try:
        celery_app.control.pool_shrink(n=shrink_by)
    except Exception:
        pass
    new_cap = current_cap - shrink_by
    settings.CELERY_WORKER_CONCURRENCY = new_cap
    return WorkerScaleResponse(
        previous_concurrency=current_cap,
        current_concurrency=new_cap,
        max_concurrency_limit=settings.MAX_WORKER_CONCURRENCY,
        message=f"Scaled down worker pool from {current_cap} to {new_cap} processes",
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
