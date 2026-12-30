"""Store human-approved scene planning examples."""

from alembic import op
from app.database.models import ScenePlanTrainingExample

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    ScenePlanTrainingExample.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    ScenePlanTrainingExample.__table__.drop(op.get_bind(), checkfirst=True)
