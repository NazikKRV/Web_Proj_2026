from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator
from app.core.config import settings
from app.models.task import TaskStatus


class MatrixTaskCreate(BaseModel):
    rows_a: int = Field(ge=2, le=settings.MAX_MATRIX_DIMENSION)
    cols_a: int = Field(ge=2, le=settings.MAX_MATRIX_DIMENSION)
    cols_b: int = Field(ge=2, le=settings.MAX_MATRIX_DIMENSION)
    min_val: float = Field(default=-10.0, ge=-10000.0, le=10000.0)
    max_val: float = Field(default=10.0, ge=-10000.0, le=10000.0)
    random_seed: Optional[int] = Field(default=None)

    @model_validator(mode="after")
    def validate_range_and_complexity(self) -> "MatrixTaskCreate":
        if self.min_val >= self.max_val:
            raise ValueError("min_val must be strictly less than max_val")
        total_ops = self.rows_a * self.cols_a * self.cols_b
        max_ops = settings.MAX_MATRIX_DIMENSION ** 3
        if total_ops > max_ops:
            raise ValueError(
                f"Task complexity ({total_ops} operations) exceeds maximum allowed limit ({max_ops})"
            )
        return self


class MatrixTaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    celery_task_id: Optional[str] = None
    user_id: int
    rows_a: int
    cols_a: int
    cols_b: int
    min_val: float
    max_val: float
    random_seed: Optional[int] = None
    status: TaskStatus
    progress: int
    current_step: str
    worker_node: Optional[str] = None
    queue_position: Optional[int] = None
    estimated_wait_sec: Optional[float] = None
    queue_message: Optional[str] = None
    execution_time_sec: Optional[float] = None
    result_summary: Optional[dict[str, Any]] = None
    error_message: Optional[str] = None
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class AdminTaskItem(MatrixTaskRead):
    username: str


class WorkerScaleRequest(BaseModel):
    action: str = Field(pattern=r"^(scale_up|scale_down|toggle_autoscale)$")
    step: int = Field(default=1, ge=1, le=2)


class WorkerScaleResponse(BaseModel):
    previous_concurrency: int
    current_concurrency: int
    max_concurrency_limit: int
    autoscale_enabled: bool
    message: str


class WorkerNodeTelemetry(BaseModel):
    node_name: str
    role: str
    status: str
    current_task_id: Optional[int] = None
    current_progress: Optional[int] = None
    processed_count: int = 0
    load_percent: float = 0.0


class AdminSystemOverview(BaseModel):
    instance_name: str
    worker_concurrency_limit: int
    max_worker_concurrency_limit: int
    max_backend_instances_limit: int
    autoscale_enabled: bool
    last_scale_event: str
    active_tasks_count: int
    queued_tasks_count: int
    completed_tasks_count: int
    failed_or_timeout_count: int
    cancelled_tasks_count: int
    cluster_load_percent: float
    cpu_usage_percent: float
    memory_usage_mb: float
    memory_usage_percent: float
    avg_execution_time_sec: float
    total_operations_processed: int
    workers_online: list[str]
    nodes_telemetry: list[WorkerNodeTelemetry]
    tasks: list[AdminTaskItem]
