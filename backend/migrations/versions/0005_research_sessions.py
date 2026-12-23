"""Research-driven project sessions.

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "research_sessions" not in inspector.get_table_names():
        op.create_table(
            "research_sessions",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("topic", sa.String(500), nullable=False),
            sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
            sa.Column("source_urls", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("requested_video_types", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("idea_count", sa.Integer(), nullable=False, server_default="5"),
            sa.Column("research_depth", sa.String(20), nullable=False, server_default="standard"),
            sa.Column("status", sa.String(30), nullable=False, server_default="draft"),
            sa.Column("report", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("error", sa.Text(), nullable=False, server_default=""),
            sa.Column("model", sa.String(100), nullable=False, server_default=""),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_research_sessions_topic", "research_sessions", ["topic"])
        op.create_index("ix_research_sessions_status", "research_sessions", ["status"])
    columns = {x["name"] for x in inspector.get_columns("projects")}
    if "research_session_id" not in columns:
        with op.batch_alter_table("projects") as batch:
            batch.add_column(sa.Column("research_session_id", sa.String(36), nullable=True))
            batch.create_foreign_key("fk_projects_research_session", "research_sessions", ["research_session_id"], ["id"])
            batch.create_index("ix_projects_research_session_id", ["research_session_id"])


def downgrade():
    with op.batch_alter_table("projects") as batch:
        batch.drop_index("ix_projects_research_session_id")
        batch.drop_constraint("fk_projects_research_session", type_="foreignkey")
        batch.drop_column("research_session_id")
    op.drop_index("ix_research_sessions_status", table_name="research_sessions")
    op.drop_index("ix_research_sessions_topic", table_name="research_sessions")
    op.drop_table("research_sessions")
