from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from alembic import command
from app.config import get_settings


def alembic_config() -> Config:
    path = Path(__file__).parents[1] / "alembic.ini"
    return Config(str(path))


def test_queue_migration_recovers_partially_upgraded_database(monkeypatch, tmp_path: Path):
    database = tmp_path / "legacy.db"
    monkeypatch.setenv("AUTODEMAND_DATABASE_URL", f"sqlite:///{database}")
    monkeypatch.setenv("AUTODEMAND_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    try:
        command.upgrade(alembic_config(), "4904a16492cd")
        engine = create_engine(f"sqlite:///{database}")
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE implementation_runs "
                    "ADD COLUMN priority INTEGER DEFAULT 0 NOT NULL"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE implementation_runs "
                    "ADD COLUMN attempts INTEGER DEFAULT 0 NOT NULL"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE implementation_runs "
                    "ADD COLUMN max_attempts INTEGER DEFAULT 3 NOT NULL"
                )
            )
        command.upgrade(alembic_config(), "head")

        inspector = inspect(engine)
        columns = {
            column["name"] for column in inspector.get_columns("implementation_runs")
        }
        assert {"priority", "attempts", "max_attempts"} <= columns
        assert "technology_routes" in inspector.get_table_names()
        with engine.connect() as connection:
            version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        assert version == "d7e4b2c19a63"
    finally:
        get_settings.cache_clear()
