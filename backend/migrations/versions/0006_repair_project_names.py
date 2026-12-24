"""Repair overlong project names saved by the old duplicate endpoint."""

from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    projects = sa.table("projects", sa.column("id"), sa.column("name"))
    connection = op.get_bind()
    rows = connection.execute(sa.select(projects.c.id, projects.c.name).where(
        sa.func.length(projects.c.name) > 160,
    )).all()
    for project_id, name in rows:
        corrected = name[:155].rstrip() + " Copy" if name.endswith(" Copy") else name[:160]
        connection.execute(projects.update().where(projects.c.id == project_id).values(name=corrected))


def downgrade():
    # The database cannot reconstruct an overlong legacy name after normalization.
    pass
