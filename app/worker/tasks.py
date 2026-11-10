import math
import multiprocessing
import random
import socket
import time
from datetime import datetime, timezone
from typing import Any
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy.pool import NullPool
from sqlmodel import Session, create_engine
from app.core.config import settings
from app.models.task import MatrixTask, TaskStatus
from app.worker.celery_app import celery_app

worker_engine = create_engine(
    settings.DATABASE_URL,
    poolclass=NullPool,
)


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _get_worker_process_name() -> str:
    proc = multiprocessing.current_process()
    ident = getattr(proc, "_identity", None)
    if ident and len(ident) > 0:
        slot = ((ident[0] - 1) % settings.MAX_WORKER_CONCURRENCY) + 1
        return f"celery@worker-{slot}"
    return "celery@worker-1"


def execute_matrix_multiplication(
    task_id: int,
    db_engine: Any = None,
    celery_task: Any = None,
) -> dict[str, Any]:
    active_engine = db_engine or worker_engine
    worker_hostname = _get_worker_process_name()
    start_perf = time.perf_counter()

    with Session(active_engine) as session:
        task = session.get(MatrixTask, task_id)
        if task is None:
            return {"status": "NOT_FOUND", "task_id": task_id}

        if task.status == TaskStatus.CANCELLED:
            return {"status": "CANCELLED", "task_id": task_id}

        task.status = TaskStatus.PROCESSING
        task.progress = 2
        task.current_step = "Generating random matrices A and B"
        task.worker_node = worker_hostname
        task.started_at = utc_now()
        task.queue_position = 0
        session.add(task)
        session.commit()

        rows_a = task.rows_a
        cols_a = task.cols_a
        cols_b = task.cols_b
        min_val = task.min_val
        max_val = task.max_val
        seed = task.random_seed

    if celery_task is not None and getattr(celery_task.request, "id", None):
        celery_task.update_state(
            state="PROGRESS",
            meta={"progress": 2, "step": "Generating random matrices A and B"},
        )

    try:
        rng = random.Random(seed)
        matrix_a = [
            [rng.uniform(min_val, max_val) for _ in range(cols_a)]
            for _ in range(rows_a)
        ]
        matrix_b_t = [
            [rng.uniform(min_val, max_val) for _ in range(cols_a)]
            for _ in range(cols_b)
        ]

        with Session(active_engine) as session:
            task = session.get(MatrixTask, task_id)
            if task is None or task.status == TaskStatus.CANCELLED:
                return {"status": "CANCELLED", "task_id": task_id}
            task.progress = 10
            task.current_step = f"Multiplying matrices (0/{rows_a} rows)"
            session.add(task)
            session.commit()

        update_interval = max(1, rows_a // 20)
        total_sum = 0.0
        sum_squares = 0.0
        min_element = float("inf")
        max_element = float("-inf")
        preview_rows: list[list[float]] = []

        for i in range(rows_a):
            row_a = matrix_a[i]
            row_c: list[float] = []
            for j in range(cols_b):
                col_b = matrix_b_t[j]
                val = 0.0
                for k in range(cols_a):
                    val += row_a[k] * col_b[k]
                total_sum += val
                sum_squares += val * val
                if val < min_element:
                    min_element = val
                if val > max_element:
                    max_element = val
                if i < 5 and j < 5:
                    row_c.append(round(val, 4))
            if i < 5:
                preview_rows.append(row_c)

            if (i + 1) % update_interval == 0 or (i + 1) == rows_a:
                pct = 10 + int(((i + 1) / rows_a) * 85)
                step_text = f"Multiplying matrices ({i + 1}/{rows_a} rows)"
                with Session(active_engine) as session:
                    task = session.get(MatrixTask, task_id)
                    if task is None or task.status == TaskStatus.CANCELLED:
                        return {"status": "CANCELLED", "task_id": task_id}
                    task.progress = pct
                    task.current_step = step_text
                    session.add(task)
                    session.commit()

                if celery_task is not None and getattr(celery_task.request, "id", None):
                    celery_task.update_state(
                        state="PROGRESS",
                        meta={"progress": pct, "step": step_text},
                    )

        elapsed = round(time.perf_counter() - start_perf, 4)
        frobenius_norm = round(math.sqrt(sum_squares), 4)
        summary = {
            "dimensions_result": [rows_a, cols_b],
            "total_elements": rows_a * cols_b,
            "total_sum": round(total_sum, 4),
            "frobenius_norm": frobenius_norm,
            "min_element": round(min_element, 4),
            "max_element": round(max_element, 4),
            "preview_top_left_5x5": preview_rows,
            "worker_node": worker_hostname,
        }

        with Session(active_engine) as session:
            task = session.get(MatrixTask, task_id)
            if task is not None and task.status != TaskStatus.CANCELLED:
                task.status = TaskStatus.COMPLETED
                task.progress = 100
                task.current_step = "Completed"
                task.execution_time_sec = elapsed
                task.result_summary = summary
                task.finished_at = utc_now()
                session.add(task)
                session.commit()

        return {"status": "COMPLETED", "task_id": task_id, "summary": summary}

    except SoftTimeLimitExceeded:
        elapsed = round(time.perf_counter() - start_perf, 4)
        with Session(active_engine) as session:
            task = session.get(MatrixTask, task_id)
            if task is not None:
                task.status = TaskStatus.TIMEOUT
                task.current_step = "Terminated: soft time limit exceeded"
                task.execution_time_sec = elapsed
                task.error_message = "Task exceeded maximum allowed computation time limit"
                task.finished_at = utc_now()
                session.add(task)
                session.commit()
        return {"status": "TIMEOUT", "task_id": task_id}

    except Exception as exc:
        elapsed = round(time.perf_counter() - start_perf, 4)
        with Session(active_engine) as session:
            task = session.get(MatrixTask, task_id)
            if task is not None:
                task.status = TaskStatus.FAILED
                task.current_step = "Failed with error"
                task.execution_time_sec = elapsed
                task.error_message = str(exc)[:1024]
                task.finished_at = utc_now()
                session.add(task)
                session.commit()
        raise


@celery_app.task(bind=True, name="multiply_matrices_task")
def multiply_matrices_task(self: Any, task_id: int) -> dict[str, Any]:
    return execute_matrix_multiplication(task_id=task_id, celery_task=self)
