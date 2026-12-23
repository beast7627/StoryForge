from pathlib import Path
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect
from app.core.config import settings
from app.database.connection import Base,engine
from app.database import models  # noqa: F401

def upgrade_database()->None:
    config=Config(str(Path(__file__).resolve().parents[2]/"alembic.ini"));config.set_main_option("script_location",str(Path(__file__).resolve().parents[2]/"migrations"));config.set_main_option("sqlalchemy.url",settings.database_url)
    tables=set(inspect(engine).get_table_names())
    expected=set(Base.metadata.tables)
    if expected-tables:
        Base.metadata.create_all(bind=engine)
        tables=set(inspect(engine).get_table_names())
    if tables and "alembic_version" not in tables:
        command.stamp(config,"0001")
    command.upgrade(config,"head")
