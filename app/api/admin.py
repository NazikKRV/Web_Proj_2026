import os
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
    WorkerNodeTelemetry,
    WorkerScaleRequest,
    WorkerScaleResponse,
)
from app.services.queue_service import (
    check_and_autoscale_workers,
    enrich_task_with_queue_info,
    get_cluster_concurrency,
    get_last_scale_event,
    is_autoscale_enabled,
    set_autoscale_enabled,
    set_cluster_concurrency,
    sync_celery_pool_to_target,
)
from app.worker.celery_app import celery_app

router = APIRouter(prefix="/api/admin", tags=["admin"])


def _read_system_metrics(active_tasks: int, total_capacity: int) -> tuple[float, float, float]:
    mem_mb = 145.0
    mem_pct = 18.5
    try:
        if os.path.exists("/proc/meminfo"):
            mem_info: dict[str, int] = {}
            with open("/proc/meminfo", encoding="utf-8") as f:
                for line in f:
                    parts = line.split(":")
                    if len(parts) == 2:
                        key = parts[0].strip()
                        val_kb = int(parts[1].strip().split()[0])
                        mem_info[key] = val_kb
            total_kb = mem_info.get("MemTotal", 0)
            avail_kb = mem_info.get("MemAvailable", 0)
            if total_kb > 0:
                used_kb = total_kb - avail_kb
                mem_mb = round(used_kb / 1024.0, 1)
                mem_pct = round((used_kb / total_kb) * 100.0, 1)
    except Exception:
        pass

    base_cpu = 4.2
    try:
        load_avg = os.getloadavg()[0]
        cpu_count = os.cpu_count() or 2
        base_cpu = round(min(99.0, (load_avg / cpu_count) * 100.0), 1)
    except Exception:
        pass

    worker_cpu = round((active_tasks / max(1, total_capacity)) * 78.0, 1)
    cpu_pct = round(min(99.5, max(base_cpu, worker_cpu + 3.5)), 1)
    return cpu_pct, mem_mb, mem_pct


@router.get("/overview", response_model=AdminSystemOverview)
def get_admin_system_overview(
    limit: int = Query(default=50, ge=1, le=200),
    session: Session = Depends(get_session),
    _: User = Depends(get_current_admin),
) -> AdminSystemOverview:
    total_capacity = check_and_autoscale_workers(session)

    active_tasks_list = list(
        session.exec(
            select(MatrixTask)
            .where(MatrixTask.status == TaskStatus.PROCESSING)
            .order_by(MatrixTask.id.asc())
        ).all()
    )
    active_count = len(active_tasks_list)

    queued_count = session.exec(
        select(func.count(MatrixTask.id)).where(
            MatrixTask.status == TaskStatus.QUEUED
        )
    ).one()
    completed_tasks = list(
        session.exec(
            select(MatrixTask).where(MatrixTask.status == TaskStatus.COMPLETED)
        ).all()
    )
    completed_count = len(completed_tasks)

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

    avg_exec_sec = 0.0
    total_ops = 0
    if completed_tasks:
        times = [t.execution_time_sec for t in completed_tasks if t.execution_time_sec]
        if times:
            avg_exec_sec = round(sum(times) / len(times), 2)
        total_ops = sum(t.rows_a * t.cols_a * t.cols_b for t in completed_tasks)

    load_percent = round(
        min(100.0, (active_count / max(1, total_capacity)) * 100.0), 1
    )
    cpu_pct, mem_mb, mem_pct = _read_system_metrics(active_count, total_capacity)

    workers_online = [f"celery@worker-{i}" for i in range(1, total_capacity + 1)]

    nodes_telemetry: list[WorkerNodeTelemetry] = [
        WorkerNodeTelemetry(
            node_name="backend-node-1",
            role="FastAPI Server (Round Robin)",
            status="ONLINE",
            processed_count=completed_count // 2 + (completed_count % 2),
            load_percent=round(max(2.5, cpu_pct * 0.25), 1),
        ),
        WorkerNodeTelemetry(
            node_name="backend-node-2",
            role="FastAPI Server (Round Robin)",
            status="ONLINE",
            processed_count=completed_count // 2,
            load_percent=round(max(2.5, cpu_pct * 0.25), 1),
        ),
    ]

    for idx in range(total_capacity):
        w_name = f"celery@worker-{idx + 1}"
        running = next((t for t in active_tasks_list if t.worker_node == w_name), None)
        node_completed = sum(1 for t in completed_tasks if t.worker_node == w_name)
        if running is not None:
            nodes_telemetry.append(
                WorkerNodeTelemetry(
                    node_name=w_name,
                    role="Celery Compute Worker",
                    status="BUSY",
                    current_task_id=running.id,
                    current_progress=running.progress,
                    processed_count=node_completed,
                    load_percent=95.0,
                )
            )
        else:
            nodes_telemetry.append(
                WorkerNodeTelemetry(
                    node_name=w_name,
                    role="Celery Compute Worker",
                    status="IDLE",
                    current_task_id=None,
                    current_progress=None,
                    processed_count=node_completed,
                    load_percent=1.2,
                )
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
        autoscale_enabled=is_autoscale_enabled(),
        last_scale_event=get_last_scale_event(),
        active_tasks_count=active_count,
        queued_tasks_count=queued_count,
        completed_tasks_count=completed_count,
        failed_or_timeout_count=failed_timeout_count,
        cancelled_tasks_count=cancelled_count,
        cluster_load_percent=load_percent,
        cpu_usage_percent=cpu_pct,
        memory_usage_mb=mem_mb,
        memory_usage_percent=mem_pct,
        avg_execution_time_sec=avg_exec_sec,
        total_operations_processed=total_ops,
        workers_online=workers_online,
        nodes_telemetry=nodes_telemetry,
        tasks=admin_tasks,
    )


@router.post("/scale", response_model=WorkerScaleResponse)
def scale_worker_pool(
    payload: WorkerScaleRequest,
    _: User = Depends(get_current_admin),
) -> WorkerScaleResponse:
    current_cap = get_cluster_concurrency()

    if payload.action == "toggle_autoscale":
        new_state = not is_autoscale_enabled()
        set_autoscale_enabled(new_state)
        return WorkerScaleResponse(
            previous_concurrency=current_cap,
            current_concurrency=current_cap,
            max_concurrency_limit=settings.MAX_WORKER_CONCURRENCY,
            autoscale_enabled=new_state,
            message=f"Автоматичне масштабування {'УВІМКНЕНО' if new_state else 'ВИМКНЕНО'}",
        )

    if payload.action == "scale_up":
        if current_cap >= settings.MAX_WORKER_CONCURRENCY:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Максимальний ліміт воркерів досягнуто ({settings.MAX_WORKER_CONCURRENCY})",
            )
        grow_by = min(payload.step, settings.MAX_WORKER_CONCURRENCY - current_cap)
        target_cap = current_cap + grow_by
        sync_celery_pool_to_target(target_cap)
        new_cap = set_cluster_concurrency(
            target_cap,
            reason=f"Ручне збільшення пулу: {current_cap} → {target_cap}",
        )
        return WorkerScaleResponse(
            previous_concurrency=current_cap,
            current_concurrency=new_cap,
            max_concurrency_limit=settings.MAX_WORKER_CONCURRENCY,
            autoscale_enabled=is_autoscale_enabled(),
            message=f"Пул воркерів збільшено з {current_cap} до {new_cap}",
        )

    if current_cap <= settings.MIN_WORKER_CONCURRENCY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Мінімальна кількість воркерів досягнута ({settings.MIN_WORKER_CONCURRENCY})",
        )
    shrink_by = min(payload.step, current_cap - settings.MIN_WORKER_CONCURRENCY)
    target_cap = current_cap - shrink_by
    sync_celery_pool_to_target(target_cap)
    new_cap = set_cluster_concurrency(
        target_cap,
        reason=f"Ручне зменшення пулу: {current_cap} → {target_cap}",
    )
    return WorkerScaleResponse(
        previous_concurrency=current_cap,
        current_concurrency=new_cap,
        max_concurrency_limit=settings.MAX_WORKER_CONCURRENCY,
        autoscale_enabled=is_autoscale_enabled(),
        message=f"Пул воркерів зменшено з {current_cap} до {new_cap}",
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
            celery_app.control.revoke(task.celery_task_id, terminate=False)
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


@router.delete("/tasks/{task_id}")
def admin_delete_task(
    task_id: int,
    session: Session = Depends(get_session),
    _: User = Depends(get_current_admin),
) -> dict[str, str]:
    task = session.get(MatrixTask, task_id)
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found",
        )
    if task.status in (TaskStatus.QUEUED, TaskStatus.PROCESSING):
        if task.celery_task_id:
            try:
                celery_app.control.revoke(task.celery_task_id, terminate=False)
            except Exception:
                pass
    session.delete(task)
    session.commit()
    return {"status": "ok", "message": f"Task #{task_id} deleted"}


@router.delete("/tasks")
def admin_clear_all_tasks(
    session: Session = Depends(get_session),
    _: User = Depends(get_current_admin),
) -> dict[str, str]:
    tasks = list(
        session.exec(
            select(MatrixTask).where(
                MatrixTask.status.not_in([TaskStatus.QUEUED, TaskStatus.PROCESSING])
            )
        ).all()
    )
    for t in tasks:
        session.delete(t)
    session.commit()
    return {"status": "ok", "message": f"Deleted {len(tasks)} tasks from cluster history"}
