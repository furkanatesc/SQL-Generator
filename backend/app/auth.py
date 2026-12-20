import hmac
from dataclasses import dataclass
from typing import Literal, Optional

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security.api_key import APIKeyHeader, APIKeyQuery

from app import api_key_repository
from app.database import get_config
from app.secret_resolver import resolve_secret

API_KEY_NAME = "X-API-Key"
api_key_header = APIKeyHeader(name=API_KEY_NAME, auto_error=False)
api_key_query = APIKeyQuery(name="api_key", auto_error=False)

MASTER_REQUIRED_DETAIL = "This operation requires the master API key."

_SECRET_EXACT = {"api_key", "nvidia_api_key"}
_SECRET_SUFFIXES = ("_password", "_secret", "_token", "_api_key")


@dataclass(frozen=True)
class Principal:
    kind: Literal["master", "managed"]
    key_id: Optional[str] = None
    name: Optional[str] = None


def is_secret_config_key(key: str) -> bool:
    k = key.lower()
    return k in _SECRET_EXACT or k.endswith(_SECRET_SUFFIXES)


def verify_api_key(
    api_key_h: str = Security(api_key_header),
    api_key_q: str = Security(api_key_query),
    request: Request = None,
) -> Principal:
    # request is last (FastAPI injects by annotation) so legacy direct calls
    # verify_api_key(key, None) / verify_api_key(api_key_h=...) keep working.
    api_key_h = api_key_h if isinstance(api_key_h, str) else None
    api_key_q = api_key_q if isinstance(api_key_q, str) else None
    api_key = api_key_h or api_key_q
    if not api_key:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Could not validate credentials. Missing API Key.",
        )

    stored_key = get_config("api_key")
    if not stored_key:
        stored_key = resolve_secret("NL2SQL_API_KEY")

    if stored_key and hmac.compare_digest(
        api_key.encode("utf-8"), stored_key.encode("utf-8")
    ):
        principal = Principal(kind="master")
        if request is not None:
            request.state.principal = principal
        return principal

    row = api_key_repository.verify_key(api_key)
    if row:
        principal = Principal(kind="managed", key_id=row.get("id"), name=row.get("name"))
        if principal.key_id:
            api_key_repository.touch_last_used(principal.key_id)
        if request is not None:
            request.state.principal = principal
        return principal

    if not stored_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="API Key not configured in system settings.",
        )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Could not validate credentials. Invalid API Key.",
    )


def require_master(principal=Depends(verify_api_key)):
    if isinstance(principal, Principal) and principal.kind != "master":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=MASTER_REQUIRED_DETAIL,
        )
    return principal
