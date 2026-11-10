from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlmodel import Session, select
from app.api.deps import get_current_user
from app.db import get_session
from app.models.task import MatrixTask, TaskStatus
from app.models.user import User
from app.schemas.task import MatrixTaskCreate, MatrixTaskRead
from app.services.queue_service import (
    check_and_autoscale_workers,
    enforce_user_task_limits,
    enrich_task_with_queue_info,
)
from app.worker.celery_app import celery_app
from app.worker.tasks import multiply_matrices_task

router = APIRouter(prefix="/api/tasks", tags=["tasks"])


@router.post("", response_model=MatrixTaskRead, status_code=status.HTTP_201_CREATED)
def create_matrix_task(
    payload: MatrixTaskCreate,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> MatrixTaskRead:
    enforce_user_task_limits(session, current_user.id)

    task = MatrixTask(
        user_id=current_user.id,
        rows_a=payload.rows_a,
        cols_a=payload.cols_a,
        cols_b=payload.cols_b,
        min_val=payload.min_val,
        max_val=payload.max_val,
        random_seed=payload.random_seed,
        status=TaskStatus.QUEUED,
        progress=0,
        current_step="Waiting in queue",
    )
    session.add(task)
    session.commit()
    session.refresh(task)

    check_and_autoscale_workers(session)

    try:
        async_result = multiply_matrices_task.delay(task.id)
        task.celery_task_id = async_result.id
        enriched = enrich_task_with_queue_info(session, task)
        task.queue_position = enriched.queue_position
        session.add(task)
        session.commit()
        session.refresh(task)
    except Exception as exc:
        task.status = TaskStatus.FAILED
        task.current_step = "Failed to enqueue task in broker"
        task.error_message = str(exc)[:1024]
        task.finished_at = datetime.now(timezone.utc)
        session.add(task)
        session.commit()
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Task broker is currently unavailable",
        )

    return enriched


@router.get("", response_model=list[MatrixTaskRead])
def list_user_tasks(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=50),
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> list[MatrixTaskRead]:
    statement = (
        select(MatrixTask)
        .where(MatrixTask.user_id == current_user.id)
        .order_by(MatrixTask.created_at.desc())
        .offset(skip)
        .limit(limit)
    )
    tasks = list(session.exec(statement).all())
    return [enrich_task_with_queue_info(session, t) for t in tasks]


@router.get("/{task_id}", response_model=MatrixTaskRead)
def get_task_status(
    task_id: int,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> MatrixTaskRead:
    task = session.get(MatrixTask, task_id)
    if task is None or (task.user_id != current_user.id and not current_user.is_admin):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Task not found",
        )
    return enrich_task_with_queue_info(session, task)


@router.post("/{task_id}/cancel", response_model=MatrixTaskRead)
def cancel_task(
    task_id: int,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> MatrixTaskRead:
    task = session.get(MatrixTask, task_id)
    if task is None or (task.user_id != current_user.id and not current_user.is_admin):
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
    task.current_step = "Cancelled by user"
    task.queue_position = None
    task.finished_at = datetime.now(timezone.utc)
    session.add(task)
    session.commit()
    session.refresh(task)
    return enrich_task_with_queue_info(session, task)


@router.delete("/{task_id}")
def delete_task(
    task_id: int,
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    task = session.get(MatrixTask, task_id)
    if task is None or (task.user_id != current_user.id and not current_user.is_admin):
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


@router.delete("")
def clear_user_task_history(
    session: Session = Depends(get_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, str]:
    tasks = list(
        session.exec(
            select(MatrixTask).where(
                MatrixTask.user_id == current_user.id,
                MatrixTask.status.not_in([TaskStatus.QUEUED, TaskStatus.PROCESSING]),
            )
        ).all()
    )
    for t in tasks:
        session.delete(t)
    session.commit()
    return {"status": "ok", "message": f"Deleted {len(tasks)} tasks"}
