from sqlalchemy import inspect
from app.database.connection import engine

def test_alembic_initializes_schema(client):
    tables=set(inspect(engine).get_table_names())
    assert "alembic_version" in tables
    assert {"projects","stories","scenes","jobs","assets"}.issubset(tables)
