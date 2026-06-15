import os
import tempfile
from pathlib import Path

import pytest

TEST_ROOT = Path(tempfile.mkdtemp(prefix="autodemand-tests-"))
os.environ["AUTODEMAND_DATA_DIR"] = str(TEST_ROOT / "data")
os.environ["AUTODEMAND_DATABASE_URL"] = f"sqlite:///{TEST_ROOT / 'test.db'}"
os.environ["AUTODEMAND_DEFAULT_PROJECTS_ROOT"] = str(TEST_ROOT / "projects")
os.environ["AUTODEMAND_RUN_MIGRATIONS"] = "false"

from app.db import Base, SessionLocal, engine  # noqa: E402


@pytest.fixture(autouse=True)
def clean_database():
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session
