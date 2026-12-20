from unittest.mock import patch

import hmac
import pytest
from fastapi import Depends, FastAPI, Request
from fastapi.testclient import TestClient

from app import api_key_repository
from app.auth import (
    MASTER_REQUIRED_DETAIL,
    is_secret_config_key,
    require_master,
    verify_api_key,
)
from app.database import get_config, get_db_connection, init_db, set_config

MASTER = "master-test-key"
MISSING = "Could not validate credentials. Missing API Key."
INVALID = "Could not validate credentials. Invalid API Key."


@pytest.fixture
def client():
    init_db()
    conn = get_db_connection()
    try:
        conn.execute("DELETE FROM api_keys")
        conn.commit()
    finally:
        conn.close()
    from app.main import app as main_app
    main_app.dependency_overrides.clear()
    prev = get_config("api_key")
    set_config("api_key", MASTER)

    app = FastAPI()

    @app.get("/who")
    def who(request: Request, _p=Depends(verify_api_key)):
        return request.state.principal.kind

    @app.get("/op", dependencies=[Depends(require_master)])
    def op():
        return "ok"

    c = TestClient(app)
    c.app_ref = app
    yield c
    app.dependency_overrides.clear()
    set_config("api_key", prev if prev is not None else "")


def test_master_key_header_is_master(client):
    r = client.get("/who", headers={"X-API-Key": MASTER})
    assert r.status_code == 200 and r.json() == "master"


def test_managed_key_header_is_managed(client):
    raw, _ = api_key_repository.generate_and_create("ci")
    r = client.get("/who", headers={"X-API-Key": raw})
    assert r.status_code == 200 and r.json() == "managed"


def test_managed_key_query_param_is_managed(client):
    raw, _ = api_key_repository.generate_and_create("ci")
    r = client.get(f"/who?api_key={raw}")
    assert r.status_code == 200 and r.json() == "managed"


def test_revoked_managed_key_is_403_invalid(client):
    raw, row = api_key_repository.generate_and_create("ci")
    api_key_repository.revoke_api_key(row["id"])
    r = client.get("/who", headers={"X-API-Key": raw})
    assert r.status_code == 403 and r.json()["detail"] == INVALID


def test_wrong_key_is_403_invalid(client):
    r = client.get("/who", headers={"X-API-Key": "nope"})
    assert r.status_code == 403 and r.json()["detail"] == INVALID


def test_missing_key_is_403_missing(client):
    r = client.get("/who")
    assert r.status_code == 403 and r.json()["detail"] == MISSING


def test_no_master_and_no_managed_match_is_500(client):
    with patch("app.auth.get_config", return_value=None), \
         patch("app.auth.resolve_secret", return_value=None):
        r = client.get("/who", headers={"X-API-Key": "nope"})
    assert r.status_code == 500
    assert r.json()["detail"] == "API Key not configured in system settings."


def test_no_master_but_valid_managed_is_managed(client):
    raw, _ = api_key_repository.generate_and_create("ci")
    with patch("app.auth.get_config", return_value=None), \
         patch("app.auth.resolve_secret", return_value=None):
        r = client.get("/who", headers={"X-API-Key": raw})
    assert r.status_code == 200 and r.json() == "managed"


def test_master_compare_uses_compare_digest(client):
    with patch("app.auth.hmac.compare_digest", wraps=hmac.compare_digest) as m:
        r = client.get("/who", headers={"X-API-Key": MASTER})
    assert r.status_code == 200
    assert m.called


def test_require_master_allows_master_denies_managed(client):
    assert client.get("/op", headers={"X-API-Key": MASTER}).status_code == 200
    raw, _ = api_key_repository.generate_and_create("ci")
    r = client.get("/op", headers={"X-API-Key": raw})
    assert r.status_code == 403 and r.json()["detail"] == MASTER_REQUIRED_DETAIL


def test_require_master_passes_non_principal_override(client):
    client.app_ref.dependency_overrides[verify_api_key] = lambda: True
    assert client.get("/op").status_code == 200


def test_is_secret_config_key():
    for k in ["api_key", "nvidia_api_key", "target_pg_password",
              "target_oracle_password", "foo_token", "X_SECRET"]:
        assert is_secret_config_key(k), k
    for k in ["llm_model", "target_pg_host", "custom_relations"]:
        assert not is_secret_config_key(k), k


def test_managed_request_sets_last_used_at(client):
    api_key_repository._reset_touch_cache()
    raw, row = api_key_repository.generate_and_create("ci")
    assert api_key_repository.get_api_key(row["id"])["last_used_at"] is None
    r = client.get("/who", headers={"X-API-Key": raw})
    assert r.status_code == 200
    assert api_key_repository.get_api_key(row["id"])["last_used_at"] is not None


def test_touch_failure_does_not_fail_request(client):
    raw, _ = api_key_repository.generate_and_create("ci")
    with patch("app.api_key_repository.touch_last_used", return_value=False):
        r = client.get("/who", headers={"X-API-Key": raw})
    assert r.status_code == 200
