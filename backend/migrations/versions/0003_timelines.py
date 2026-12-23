"""Persistent editing timelines."""
from alembic import op
import sqlalchemy as sa
revision="0003";down_revision="0002";branch_labels=None;depends_on=None
def upgrade():
    inspector=sa.inspect(op.get_bind())
    if "timelines" not in inspector.get_table_names():
        op.create_table("timelines",sa.Column("id",sa.String(36),primary_key=True),sa.Column("project_id",sa.String(36),sa.ForeignKey("projects.id"),nullable=False),sa.Column("name",sa.String(200),nullable=False),sa.Column("kind",sa.String(30),nullable=False),sa.Column("resolution",sa.String(20),nullable=False),sa.Column("frame_rate",sa.Integer,nullable=False),sa.Column("created_at",sa.DateTime(timezone=True),nullable=False),sa.Column("updated_at",sa.DateTime(timezone=True),nullable=False));op.create_index("ix_timelines_project_id","timelines",["project_id"])
    if "timeline_items" not in inspector.get_table_names():
        op.create_table("timeline_items",sa.Column("id",sa.String(36),primary_key=True),sa.Column("timeline_id",sa.String(36),sa.ForeignKey("timelines.id"),nullable=False),sa.Column("asset_id",sa.String(36),sa.ForeignKey("assets.id"),nullable=False),sa.Column("position",sa.Integer,nullable=False),sa.Column("track",sa.String(30),nullable=False),sa.Column("start_seconds",sa.Float,nullable=False),sa.Column("duration_seconds",sa.Float,nullable=False),sa.Column("transition",sa.String(50),nullable=False));op.create_index("ix_timeline_items_timeline_id","timeline_items",["timeline_id"]);op.create_index("ix_timeline_items_asset_id","timeline_items",["asset_id"])
def downgrade():op.drop_table("timeline_items");op.drop_table("timelines")
