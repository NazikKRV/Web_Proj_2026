"""initial_tables

Revision ID: 0001_initial_tables
Revises: 
Create Date: 2026-11-05 19:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001_initial_tables"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("username", sa.String(length=64), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("hashed_password", sa.String(length=255), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_users_email"), "users", ["email"], unique=True)
    op.create_index(op.f("ix_users_username"), "users", ["username"], unique=True)

    task_status_enum = sa.Enum(
        "QUEUED",
        "PROCESSING",
        "COMPLETED",
        "FAILED",
        "TIMEOUT",
        "CANCELLED",
        name="taskstatus",
    )

    op.create_table(
        "matrix_tasks",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("celery_task_id", sa.String(length=128), nullable=True),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("rows_a", sa.Integer(), nullable=False),
        sa.Column("cols_a", sa.Integer(), nullable=False),
        sa.Column("cols_b", sa.Integer(), nullable=False),
        sa.Column("min_val", sa.Float(), nullable=False),
        sa.Column("max_val", sa.Float(), nullable=False),
        sa.Column("random_seed", sa.Integer(), nullable=True),
        sa.Column("status", task_status_enum, nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("queue_position", sa.Integer(), nullable=True),
        sa.Column("execution_time_sec", sa.Float(), nullable=True),
        sa.Column("result_summary", sa.JSON(), nullable=True),
        sa.Column("error_message", sa.String(length=1024), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_matrix_tasks_celery_task_id"),
        "matrix_tasks",
        ["celery_task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_matrix_tasks_status"),
        "matrix_tasks",
        ["status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_matrix_tasks_user_id"),
        "matrix_tasks",
        ["user_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_matrix_tasks_user_id"), table_name="matrix_tasks")
    op.drop_index(op.f("ix_matrix_tasks_status"), table_name="matrix_tasks")
    op.drop_index(op.f("ix_matrix_tasks_celery_task_id"), table_name="matrix_tasks")
    op.drop_table("matrix_tasks")
    sa.Enum(name="taskstatus").drop(op.get_bind(), checkfirst=True)
    op.drop_index(op.f("ix_users_username"), table_name="users")
    op.drop_index(op.f("ix_users_email"), table_name="users")
    op.drop_table("users")
