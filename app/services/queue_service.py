import redis
from fastapi import HTTPException, status
from sqlmodel import Session, func, select
from app.core.config import settings
from app.models.task import MatrixTask, TaskStatus
from app.schemas.task import MatrixTaskRead

OPERATIONS_PER_SECOND_PER_WORKER = 18_000_000.0
REDIS_CONCURRENCY_KEY = "cluster:worker_concurrency"
REDIS_AUTOSCALE_KEY = "cluster:autoscale_enabled"
REDIS_SCALE_EVENT_KEY = "cluster:last_scale_event"
REDIS_SCALE_LOCK_KEY = "cluster:scale_lock"


def _get_redis() -> redis.Redis | None:
    try:
        r = redis.from_url(settings.REDIS_URL, decode_responses=True)
        r.ping()
        return r
    except Exception:
        return None


def sync_celery_pool_to_target(target_cap: int) -> int:
    return max(
        settings.MIN_WORKER_CONCURRENCY,
        min(settings.MAX_WORKER_CONCURRENCY, target_cap),
    )


def get_cluster_concurrency() -> int:
    r = _get_redis()
    if r is not None:
        val = r.get(REDIS_CONCURRENCY_KEY)
        if val is not None:
            return max(
                settings.MIN_WORKER_CONCURRENCY,
                min(settings.MAX_WORKER_CONCURRENCY, int(val)),
            )
        r.set(REDIS_CONCURRENCY_KEY, str(settings.CELERY_WORKER_CONCURRENCY))
    return settings.CELERY_WORKER_CONCURRENCY


def set_cluster_concurrency(new_val: int, reason: str = "") -> int:
    clamped = max(
        settings.MIN_WORKER_CONCURRENCY,
        min(settings.MAX_WORKER_CONCURRENCY, new_val),
    )
    settings.CELERY_WORKER_CONCURRENCY = clamped
    r = _get_redis()
    if r is not None:
        r.set(REDIS_CONCURRENCY_KEY, str(clamped))
        if reason:
            r.set(REDIS_SCALE_EVENT_KEY, reason)
    return clamped


def is_autoscale_enabled() -> bool:
    r = _get_redis()
    if r is not None:
        val = r.get(REDIS_AUTOSCALE_KEY)
        if val is None:
            r.set(REDIS_AUTOSCALE_KEY, "1")
            return True
        return val == "1"
    return True


def set_autoscale_enabled(enabled: bool) -> bool:
    r = _get_redis()
    if r is not None:
        r.set(REDIS_AUTOSCALE_KEY, "1" if enabled else "0")
        r.set(
            REDIS_SCALE_EVENT_KEY,
            f"Автомасштабування {'увімкнено' if enabled else 'вимкнено'} адміністратором",
        )
    return enabled


def get_last_scale_event() -> str:
    r = _get_redis()
    if r is not None:
        val = r.get(REDIS_SCALE_EVENT_KEY)
        if val:
            return val
    return "Базовий пул (2 воркери)"


def check_and_autoscale_workers(session: Session) -> int:
    current_cap = get_cluster_concurrency()
    if not is_autoscale_enabled():
        return current_cap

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

    total_demand = active_count + queued_count

    if total_demand > current_cap and current_cap < settings.MAX_WORKER_CONCURRENCY:
        r = _get_redis()
        lock_acquired = True
        if r is not None:
            lock_acquired = bool(r.set(REDIS_SCALE_LOCK_KEY, "1", nx=True, ex=1))
        if lock_acquired:
            current_cap = get_cluster_concurrency()
            target_cap = min(
                settings.MAX_WORKER_CONCURRENCY,
                max(current_cap, total_demand),
            )
            if target_cap > current_cap:
                return set_cluster_concurrency(
                    target_cap,
                    reason=f"Авто-розширення: {current_cap} → {target_cap} (навантаження: {total_demand} задач)",
                )

    return current_cap


def estimate_task_duration_sec(rows_a: int, cols_a: int, cols_b: int, progress: int = 0) -> float:
    total_ops = float(rows_a * cols_a * cols_b)
    remaining_ratio = max(0.05, (100.0 - float(progress)) / 100.0)
    est = (total_ops * remaining_ratio) / OPERATIONS_PER_SECOND_PER_WORKER
    return round(max(0.5, est), 1)


def enforce_user_task_limits(session: Session, user_id: int) -> None:
    active_count = session.exec(
        select(func.count(MatrixTask.id)).where(
            MatrixTask.user_id == user_id,
            MatrixTask.status.in_([TaskStatus.QUEUED, TaskStatus.PROCESSING]),
        )
    ).one()
    if active_count >= settings.MAX_ACTIVE_TASKS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                f"Maximum active tasks limit reached ({settings.MAX_ACTIVE_TASKS_PER_USER}). "
                "Please wait for current tasks to finish or cancel one."
            ),
        )

    total_count = session.exec(
        select(func.count(MatrixTask.id)).where(MatrixTask.user_id == user_id)
    ).one()
    if total_count >= settings.MAX_TOTAL_TASKS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Maximum stored task history limit reached ({settings.MAX_TOTAL_TASKS_PER_USER}).",
        )


def enrich_task_with_queue_info(session: Session, task: MatrixTask) -> MatrixTaskRead:
    dto = MatrixTaskRead.model_validate(task)

    if task.status == TaskStatus.PROCESSING:
        dto.queue_position = 0
        dto.estimated_wait_sec = estimate_task_duration_sec(
            task.rows_a, task.cols_a, task.cols_b, task.progress
        )
        dto.queue_message = f"Processing on worker ({task.progress}%)"
        return dto

    if task.status != TaskStatus.QUEUED:
        dto.queue_position = None
        dto.estimated_wait_sec = 0.0
        dto.queue_message = None
        return dto

    concurrency = max(1, check_and_autoscale_workers(session))

    processing_tasks = list(
        session.exec(
            select(MatrixTask).where(MatrixTask.status == TaskStatus.PROCESSING)
        ).all()
    )
    queued_ahead = list(
        session.exec(
            select(MatrixTask)
            .where(
                MatrixTask.status == TaskStatus.QUEUED,
                MatrixTask.id <= (task.id or 0),
            )
            .order_by(MatrixTask.id.asc())
        ).all()
    )

    position = len(queued_ahead) if queued_ahead else 1
    active_count = len(processing_tasks)
    free_slots = max(0, concurrency - active_count)

    if free_slots > 0 and position <= free_slots:
        dto.queue_position = 0
        dto.estimated_wait_sec = estimate_task_duration_sec(
            task.rows_a, task.cols_a, task.cols_b, 0
        )
        dto.queue_message = "Worker available, starting execution immediately"
        return dto

    waiting_pos = max(1, position - free_slots)
    work_ahead_sec = sum(
        estimate_task_duration_sec(t.rows_a, t.cols_a, t.cols_b, t.progress)
        for t in processing_tasks
    ) + sum(
        estimate_task_duration_sec(t.rows_a, t.cols_a, t.cols_b, 0)
        for t in queued_ahead
        if t.id != task.id
    )

    wait_sec = round(max(1.0, work_ahead_sec / concurrency), 1)
    dto.queue_position = waiting_pos
    dto.estimated_wait_sec = wait_sec
    dto.queue_message = (
        f"All workers busy. Queued at position #{waiting_pos} "
        f"(estimated wait: ~{wait_sec}s)"
    )
    return dto
