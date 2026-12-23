"""Project video format and orientation.

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa
revision="0004";down_revision="0003";branch_labels=None;depends_on=None
def upgrade():
    inspector=sa.inspect(op.get_bind());columns={x["name"] for x in inspector.get_columns("projects")}
    if "video_format" not in columns:op.add_column("projects",sa.Column("video_format",sa.String(30),nullable=False,server_default="long-form"))
    if "orientation" not in columns:op.add_column("projects",sa.Column("orientation",sa.String(20),nullable=False,server_default="landscape"))
    if "target_duration_seconds" not in columns:op.add_column("projects",sa.Column("target_duration_seconds",sa.Integer(),nullable=False,server_default="600"))
    indexes={x["name"] for x in inspector.get_indexes("projects")}
    if "ix_projects_video_format" not in indexes:op.create_index("ix_projects_video_format","projects",["video_format"])
    if "ix_projects_orientation" not in indexes:op.create_index("ix_projects_orientation","projects",["orientation"])
def downgrade():
    with op.batch_alter_table("projects") as batch:
        batch.drop_index("ix_projects_orientation");batch.drop_index("ix_projects_video_format");batch.drop_column("target_duration_seconds");batch.drop_column("orientation");batch.drop_column("video_format")
