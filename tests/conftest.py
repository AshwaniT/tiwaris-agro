import shutil

import pytest
from fastapi.testclient import TestClient


@pytest.fixture(scope="session")
def seeded(tmp_path_factory):
    from app.seed import seed

    path = tmp_path_factory.mktemp("db") / "seed.db"
    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("TIWARIS_DB", str(path))
        seed()
    return path


@pytest.fixture
def client(seeded, tmp_path, monkeypatch):
    """A client on its own copy of the seeded database."""
    path = tmp_path / "test.db"
    shutil.copy(seeded, path)
    monkeypatch.setenv("TIWARIS_DB", str(path))
    monkeypatch.setenv("ADMIN_KEY", "test-key")
    from app.main import app

    with TestClient(app) as c:
        yield c
