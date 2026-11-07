from datetime import datetime, timezone
from enum import Enum
from typing import TYPE_CHECKING, Any, Optional
from sqlalchemy import Column, JSON
from sqlmodel import Field, Relationship, SQLModel

if TYPE_CHECKING:
    from app.models.user import User


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TaskStatus(str, Enum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    TIMEOUT = "TIMEOUT"
    CANCELLED = "CANCELLED"


class MatrixTask(SQLModel, table=True):
    __tablename__ = "matrix_tasks"

    id: Optional[int] = Field(default=None, primary_key=True)
    celery_task_id: Optional[str] = Field(default=None, index=True, max_length=128)
    user_id: int = Field(foreign_key="users.id", index=True)

    rows_a: int = Field(ge=2, le=5000)
    cols_a: int = Field(ge=2, le=5000)
    cols_b: int = Field(ge=2, le=5000)
    min_val: float = Field(default=-10.0)
    max_val: float = Field(default=10.0)
    random_seed: Optional[int] = Field(default=None)

    status: TaskStatus = Field(default=TaskStatus.QUEUED, index=True)
    progress: int = Field(default=0, ge=0, le=100)
    current_step: str = Field(default="Waiting in queue", max_length=255)
    worker_node: Optional[str] = Field(default=None, max_length=128)
    queue_position: Optional[int] = Field(default=None)

    execution_time_sec: Optional[float] = Field(default=None)
    result_summary: Optional[dict[str, Any]] = Field(
        default=None, sa_column=Column(JSON, nullable=True)
    )
    error_message: Optional[str] = Field(default=None, max_length=1024)

    created_at: datetime = Field(default_factory=utc_now)
    started_at: Optional[datetime] = Field(default=None)
    finished_at: Optional[datetime] = Field(default=None)

    user: Optional["User"] = Relationship(back_populates="tasks")
