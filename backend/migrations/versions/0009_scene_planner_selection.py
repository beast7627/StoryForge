"""Persist the reviewed scene planner selection."""

from alembic import op
from sqlalchemy import select
from app.database.models import ScenePlannerSelection

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    connection = op.get_bind()
    table = ScenePlannerSelection.__table__
    table.create(connection, checkfirst=True)
    if connection.scalar(select(table.c.id).where(table.c.id == 1)) is None:
        connection.execute(table.insert().values(id=1))


def downgrade():
    ScenePlannerSelection.__table__.drop(op.get_bind(), checkfirst=True)
