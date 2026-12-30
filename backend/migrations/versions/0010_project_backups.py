"""Catalog retained project snapshots and review dates."""

from alembic import op
from app.database.models import ProjectBackup

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    ProjectBackup.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    ProjectBackup.__table__.drop(op.get_bind(), checkfirst=True)
