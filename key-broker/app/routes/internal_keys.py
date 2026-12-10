"""Internal Zone 4 Key Broker API routes (store, replace, unwrap-for-call, delete, shred)."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app.core.kill_switch import KillSwitchStore
from app.core.redaction import redact_string
from app.core.secrets import SecretStr
from app.core.service_auth import (
    ReplayStore,
    ServiceAuthError,
    ServiceScope,
    VerifiedServiceClaims,
    load_ed25519_public_key,
    verify_service_token,
)
from app.db.repository import (
    BrokerVaultService,
    KeyInactiveError,
    KeyNotFoundError,
    KillSwitchActiveError,
    ProviderMismatchError,
)

router = APIRouter(prefix="/internal/v1", tags=["Internal Key Broker"])
logger = logging.getLogger("velqora.key_broker.routes")


class KillSwitchUpdateRequest(BaseModel):
    global_decrypt_disabled: bool = False
    disabled_providers: list[str] = Field(default_factory=list, max_length=64)
    reason: str = Field(min_length=1, max_length=500)


class StoreKeyRequest(BaseModel):
    user_id: uuid.UUID
    provider_id: str = Field(min_length=1, max_length=64)
    plaintext: SecretStr


class ReplaceKeyRequest(BaseModel):
    user_id: uuid.UUID
    key_id: uuid.UUID
    plaintext: SecretStr


class UnwrapForCallRequest(BaseModel):
    user_id: uuid.UUID
    key_id: uuid.UUID
    provider_id: str = Field(min_length=1, max_length=64)


class DeleteKeyRequest(BaseModel):
    user_id: uuid.UUID
    key_id: uuid.UUID


class RecordTestRequest(BaseModel):
    user_id: uuid.UUID
    key_id: uuid.UUID
    mark_invalid: bool = False


class RecordUseRequest(BaseModel):
    user_id: uuid.UUID
    key_id: uuid.UUID
    mark_invalid: bool = False


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized",
    )


def require_scope(required_scope: ServiceScope) -> Callable[..., object]:
    """Dependency verifying Ed25519 service token, aud, sub, scope, exp<=60s, and jti replay."""

    async def _verify(
        request: Request,
        authorization: Annotated[str | None, Header()] = None,
    ) -> VerifiedServiceClaims:
        if not authorization or not authorization.startswith("Bearer "):
            raise _unauthorized()
        raw_token = authorization.removeprefix("Bearer ").strip()

        pub_b64: str = getattr(request.app.state, "service_auth_public_key", "")
        if not pub_b64:
            raise _unauthorized()

        replay_store: ReplayStore = request.app.state.replay_store
        try:
            public_key = load_ed25519_public_key(pub_b64)
            return await verify_service_token(
                raw_token,
                public_key=public_key,
                required_scope=required_scope,
                replay_store=replay_store,
            )
        except ServiceAuthError as exc:
            raise _unauthorized() from exc
        except Exception as exc:
            raise _unauthorized() from exc

    return _verify


def _get_vault_service(request: Request) -> BrokerVaultService:
    svc: BrokerVaultService = request.app.state.vault_service
    return svc


def _get_kill_switch_store(request: Request) -> KillSwitchStore:
    store: KillSwitchStore = request.app.state.kill_switch_store
    return store


def _request_id(x_request_id: str | None) -> str:
    return x_request_id or str(uuid.uuid4())


def _error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


@router.post("/keys/store", status_code=201)
async def store_key(
    body: StoreKeyRequest,
    claims: Annotated[VerifiedServiceClaims, Depends(require_scope("store"))],
    vault: Annotated[BrokerVaultService, Depends(_get_vault_service)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    try:
        result = await vault.store_key(
            user_id=str(body.user_id),
            provider_id=body.provider_id,
            plaintext=body.plaintext,
            actor=claims.sub,
            request_id=_request_id(x_request_id),
        )
        return JSONResponse(status_code=201, content=result)
    except KillSwitchActiveError:
        return _error_response(503, "KILL_SWITCH_ACTIVE", "Key Broker kill-switch is active")


@router.post("/keys/replace")
async def replace_key(
    body: ReplaceKeyRequest,
    claims: Annotated[VerifiedServiceClaims, Depends(require_scope("replace"))],
    vault: Annotated[BrokerVaultService, Depends(_get_vault_service)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    try:
        result = await vault.replace_key(
            user_id=str(body.user_id),
            key_id=str(body.key_id),
            plaintext=body.plaintext,
            actor=claims.sub,
            request_id=_request_id(x_request_id),
        )
        return JSONResponse(status_code=200, content=result)
    except KillSwitchActiveError:
        return _error_response(503, "KILL_SWITCH_ACTIVE", "Key Broker kill-switch is active")
    except KeyNotFoundError:
        return _error_response(404, "NOT_FOUND", "Key not found")


@router.post("/keys/unwrap-for-call")
async def unwrap_for_call(
    body: UnwrapForCallRequest,
    claims: Annotated[VerifiedServiceClaims, Depends(require_scope("unwrap"))],
    vault: Annotated[BrokerVaultService, Depends(_get_vault_service)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    try:
        result = await vault.unwrap_for_call(
            user_id=str(body.user_id),
            key_id=str(body.key_id),
            provider_id=body.provider_id,
            actor=claims.sub,
            request_id=_request_id(x_request_id),
        )
        secret_obj: SecretStr = result.pop("plaintext")
        payload = {
            **result,
            "plaintext": secret_obj.get_secret_value(),
        }
        del secret_obj
        return JSONResponse(status_code=200, content=payload)
    except KillSwitchActiveError:
        return _error_response(503, "kill_switch_active", "Key Broker kill-switch is active")
    except KeyNotFoundError:
        return _error_response(404, "NOT_FOUND", "Key not found")
    except ProviderMismatchError:
        return _error_response(403, "PROVIDER_MISMATCH", "Provider mismatch")
    except KeyInactiveError:
        return _error_response(403, "KEY_INACTIVE", "Key is not active")


@router.post("/keys/record-test")
async def record_test(
    body: RecordTestRequest,
    claims: Annotated[VerifiedServiceClaims, Depends(require_scope("test"))],
    vault: Annotated[BrokerVaultService, Depends(_get_vault_service)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    try:
        status_val = await vault.record_test_outcome(
            user_id=str(body.user_id),
            key_id=str(body.key_id),
            mark_invalid=body.mark_invalid,
            actor=claims.sub,
            request_id=_request_id(x_request_id),
        )
        return JSONResponse(
            status_code=200,
            content={
                "key_id": str(body.key_id),
                "status": status_val,
                "audited": True,
            },
        )
    except KeyNotFoundError:
        return _error_response(404, "NOT_FOUND", "Key not found")


@router.post("/keys/record-use")
async def record_use(
    body: RecordUseRequest,
    claims: Annotated[VerifiedServiceClaims, Depends(require_scope("use"))],
    vault: Annotated[BrokerVaultService, Depends(_get_vault_service)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    try:
        status_val = await vault.record_use_outcome(
            user_id=str(body.user_id),
            key_id=str(body.key_id),
            mark_invalid=body.mark_invalid,
            actor=claims.sub,
            request_id=_request_id(x_request_id),
        )
        return JSONResponse(
            status_code=200,
            content={
                "key_id": str(body.key_id),
                "status": status_val,
                "audited": True,
            },
        )
    except KeyNotFoundError:
        return _error_response(404, "NOT_FOUND", "Key not found")


@router.post("/keys/delete")
async def delete_key(
    body: DeleteKeyRequest,
    claims: Annotated[VerifiedServiceClaims, Depends(require_scope("delete"))],
    vault: Annotated[BrokerVaultService, Depends(_get_vault_service)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    try:
        await vault.delete_key(
            user_id=str(body.user_id),
            key_id=str(body.key_id),
            actor=claims.sub,
            request_id=_request_id(x_request_id),
        )
        return JSONResponse(
            status_code=200,
            content={"key_id": str(body.key_id), "deleted": True},
        )
    except KeyNotFoundError:
        return _error_response(404, "NOT_FOUND", "Key not found")


@router.post("/users/{user_id}/shred")
async def shred_user(
    user_id: uuid.UUID,
    claims: Annotated[VerifiedServiceClaims, Depends(require_scope("shred"))],
    vault: Annotated[BrokerVaultService, Depends(_get_vault_service)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    deleted_count = await vault.shred_user(
        user_id=str(user_id),
        actor=claims.sub,
        request_id=_request_id(x_request_id),
    )
    return JSONResponse(
        status_code=200,
        content={
            "user_id": str(user_id),
            "shredded": True,
            "deleted_keys_count": deleted_count,
        },
    )


@router.get("/users/{user_id}/audit")
async def list_user_audit(
    user_id: uuid.UUID,
    _claims: Annotated[VerifiedServiceClaims, Depends(require_scope("audit"))],
    vault: Annotated[BrokerVaultService, Depends(_get_vault_service)],
) -> JSONResponse:
    events = await vault.list_user_audit(user_id=str(user_id))
    return JSONResponse(
        status_code=200,
        content={"user_id": str(user_id), "events": events},
    )


@router.get("/kill-switch")
async def get_kill_switch(
    _claims: Annotated[VerifiedServiceClaims, Depends(require_scope("kill_switch"))],
    store: Annotated[KillSwitchStore, Depends(_get_kill_switch_store)],
) -> JSONResponse:
    state = await store.get_state()
    return JSONResponse(status_code=200, content=state.to_dict())


@router.post("/kill-switch")
async def set_kill_switch(
    body: KillSwitchUpdateRequest,
    claims: Annotated[VerifiedServiceClaims, Depends(require_scope("kill_switch"))],
    store: Annotated[KillSwitchStore, Depends(_get_kill_switch_store)],
    x_request_id: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    req_id = _request_id(x_request_id)
    state = await store.set_state(
        global_decrypt_disabled=body.global_decrypt_disabled,
        disabled_providers=body.disabled_providers,
        reason=body.reason,
    )
    logger.warning(
        "BROKER_AUDIT event=kill_switch_update actor=%s global=%s disabled_providers=%s "
        "reason=%s request_id=%s",
        claims.sub,
        state.global_decrypt_disabled,
        list(state.disabled_providers),
        redact_string(state.reason),
        redact_string(req_id),
    )
    return JSONResponse(status_code=200, content=state.to_dict())
