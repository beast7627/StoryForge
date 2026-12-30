"""Add versioned video profiles and approved prompt examples."""

from alembic import op
from app.database.models import ProjectCreativeBrief, PromptTrainingExample, VideoProfile, VideoProfileVersion

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None

TABLES = (VideoProfile, VideoProfileVersion, ProjectCreativeBrief, PromptTrainingExample)


def upgrade():
    for model in TABLES:
        model.__table__.create(op.get_bind(), checkfirst=True)


def downgrade():
    for model in reversed(TABLES):
        model.__table__.drop(op.get_bind(), checkfirst=True)
