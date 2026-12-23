"""Durable worker job state.

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa
revision="0002";down_revision="0001";branch_labels=None;depends_on=None
def upgrade():
    inspector=sa.inspect(op.get_bind());existing={column["name"] for column in inspector.get_columns("jobs")}
    additions=[sa.Column("payload",sa.Text(),nullable=False,server_default="{}"),sa.Column("attempts",sa.Integer(),nullable=False,server_default="0"),sa.Column("max_attempts",sa.Integer(),nullable=False,server_default="3"),sa.Column("cancel_requested",sa.Boolean(),nullable=False,server_default=sa.false()),sa.Column("worker_id",sa.String(100),nullable=True),sa.Column("heartbeat_at",sa.DateTime(timezone=True),nullable=True)]
    for column in additions:
        if column.name not in existing:op.add_column("jobs",column)
    indexes={index["name"] for index in inspector.get_indexes("jobs")}
    if "ix_jobs_cancel_requested" not in indexes:op.create_index("ix_jobs_cancel_requested","jobs",["cancel_requested"])
    if "ix_jobs_worker_id" not in indexes:op.create_index("ix_jobs_worker_id","jobs",["worker_id"])
def downgrade():
    with op.batch_alter_table("jobs") as batch:
        batch.drop_index("ix_jobs_worker_id");batch.drop_index("ix_jobs_cancel_requested")
        for name in ("heartbeat_at","worker_id","cancel_requested","max_attempts","attempts","payload"):batch.drop_column(name)
