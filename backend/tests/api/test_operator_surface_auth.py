import pytest
from fastapi.testclient import TestClient

from app import api_key_repository
from app.auth import MASTER_REQUIRED_DETAIL
from app.database import get_config, get_db_connection, init_db, set_config
from app.main import app

MASTER = "master-test-key"

client = TestClient(app)


@pytest.fixture(autouse=True)
def _setup():
    init_db()
    app.dependency_overrides.clear()
    with get_db_connection() as conn:
        conn.execute("DELETE FROM api_keys")
        conn.commit()
    api_key_repository._reset_touch_cache()
    old_master = get_config("api_key")
    old_db_type = get_config("target_db_type")
    set_config("api_key", MASTER)
    set_config("target_db_type", "sqlite")
    raw, row = api_key_repository.generate_and_create("managed-test")
    yield {"raw": raw, "id": row["id"]}
    with get_db_connection() as conn:
        conn.execute("DELETE FROM api_keys")
        conn.execute("DELETE FROM configs WHERE key IN ('api_key','target_db_type')")
        conn.commit()
    if old_master is not None:
        set_config("api_key", old_master)
    if old_db_type is not None:
        set_config("target_db_type", old_db_type)
    api_key_repository._reset_touch_cache()


def _h(key):
    return {"X-API-Key": key}


FORBIDDEN_FOR_MANAGED = [
    ("GET", "/api/v1/api-keys", None),
    ("POST", "/api/v1/api-keys", {"name": "x"}),
    ("GET", "/api/v1/admin/overview", None),
    ("GET", "/api/v1/admin/queue", None),
    ("POST", "/api/v1/admin/jobs/x/requeue", None),
    ("GET", "/api/debug/traces", None),
    ("POST", "/api/configs/llm_model", {"value": "x"}),
    ("GET", "/api/configs/api_key", None),
    ("GET", "/api/configs/NVIDIA_API_KEY", None),
    ("GET", "/api/debug/jobs/nonexistent-job/bundle", None),
    ("POST", "/api/debug/jobs/nonexistent-job/replay", None),
    ("GET", "/api/configs/nvidia_api_key", None),
    ("GET", "/api/configs/target_pg_password", None),
    ("GET", "/api/configs/target_oracle_password", None),
]


@pytest.mark.parametrize("method,path,body", FORBIDDEN_FOR_MANAGED)
def test_managed_key_forbidden_on_operator_surface(_setup, method, path, body):
    r = client.request(method, path, headers=_h(_setup["raw"]), json=body)
    assert r.status_code == 403
    assert MASTER_REQUIRED_DETAIL in r.text
    assert r.json()["error"]["code"] == "FORBIDDEN"


@pytest.mark.parametrize(
    "path",
    ["/api/v1/workspaces", "/api/v1/organizations", "/api/configs/target_db_type"],
)
def test_managed_key_allowed_on_regular_surface(_setup, path):
    assert client.get(path, headers=_h(_setup["raw"])).status_code == 200


@pytest.mark.parametrize(
    "path", ["/api/v1/api-keys", "/api/configs/api_key", "/api/v1/admin/overview"]
)
def test_master_key_allowed_on_operator_surface(path):
    assert client.get(path, headers=_h(MASTER)).status_code == 200


def test_revoked_key_is_rejected_on_next_request(_setup):
    h = _h(_setup["raw"])
    assert client.get("/api/v1/workspaces", headers=h).status_code == 200
    r = client.post(f"/api/v1/api-keys/{_setup['id']}/revoke", headers=_h(MASTER))
    assert r.status_code == 200
    r = client.get("/api/v1/workspaces", headers=h)
    assert r.status_code == 403
    assert "Invalid API Key" in r.text
