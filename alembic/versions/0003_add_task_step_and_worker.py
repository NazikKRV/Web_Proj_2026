"""add_task_step_and_worker

Revision ID: 0003_add_task_step_and_worker
Revises: 0002_add_user_is_admin
Create Date: 2026-11-07 21:08:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_add_task_step_and_worker"
down_revision: Union[str, None] = "0002_add_user_is_admin"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "matrix_tasks",
        sa.Column(
            "current_step",
            sa.String(length=255),
            nullable=False,
            server_default="Waiting in queue",
        ),
    )
    op.add_column(
        "matrix_tasks",
        sa.Column("worker_node", sa.String(length=128), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("matrix_tasks", "worker_node")
    op.drop_column("matrix_tasks", "current_step")
