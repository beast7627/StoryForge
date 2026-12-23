import os

os.environ["STORYFORGE_DATABASE_URL"] = "sqlite:///./test_storyforge.db"
os.environ["STORYFORGE_PROJECTS_ROOT"] = "./test_projects"

import pytest
from fastapi.testclient import TestClient

from sqlalchemy import text
from app.database.connection import Base, engine
from app.main import app


@pytest.fixture(autouse=True)
def clean_database():
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))
    yield
    Base.metadata.drop_all(bind=engine)
    with engine.begin() as connection:
        connection.execute(text("DROP TABLE IF EXISTS alembic_version"))


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client

