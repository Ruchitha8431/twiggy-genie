import os
import tempfile

# Must be set before app modules import / init the database.
os.environ.setdefault(
    "TWIGGY_DB_PATH",
    os.path.join(tempfile.mkdtemp(prefix="twiggy-tests-"), "test.db"),
)
os.environ.setdefault("ORDER_STEP_SECONDS", "5")

import pytest
from fastapi.testclient import TestClient

from app import core
from app.main import app


@pytest.fixture(scope="session")
def client():
    core.init_db()
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture()
def eval_user(client):
    response = client.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
    )
    assert response.status_code == 200
    data = response.json()
    return data["user"], {"Authorization": f"Bearer {data['token']}"}, data["token"]
