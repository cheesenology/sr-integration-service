from dataclasses import dataclass, replace

from asyncpg import Pool
from fastapi import status
from loguru import logger

from src.exceptions import StoredProcedureError

from .call_log import save_call_log
from .credentials import (
    ip_is_allowed,
    is_client_code,
    new_access_token,
    secret_matches,
    sha256_hex,
)
from .errors import OAuthErrorCode, OAuthTokenError
from .models import TOKEN_TTL_SECONDS, CallEvent, CallLogEntry, PartnerAccount
from .repo import PartnerAuthRepository

GRANT_TYPE = "client_credentials"


@dataclass(frozen=True, slots=True)
class TokenRequest:
    client_code: str
    client_secret: str
    grant_type: str | None
    scope: str | None
    ip: str | None
    method: str
    path: str


@dataclass(frozen=True, slots=True)
class IssuedToken:
    access_token: str
    expires_in: int
    scope: str


class PartnerTokenService:
    """Takes a connection per step: a refusal is logged after the read has given its one back."""

    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def issue_token(self, request: TokenRequest) -> IssuedToken:
        account = await self._find_account(request.client_code)
        if account is None:
            secret_matches(request.client_secret, None)  # the same work as for a known partner
            logger.warning("Partner token refused: unknown client, ip={ip}", ip=request.ip)
            raise OAuthTokenError(OAuthErrorCode.INVALID_CLIENT, "unknown client")

        try:
            self._check_account(account, request)
            scopes = self._scopes_to_give(account, request.scope)
            token = new_access_token()
            await self._save_token(token, account, scopes, request)
        except OAuthTokenError as exc:
            entry = self._log_entry(request, account, CallEvent.TOKEN_DENY, exc.status_code)
            await save_call_log(self._pool, replace(entry, error=f"{exc.code}: {exc.reason}"))
            raise
        return IssuedToken(token, TOKEN_TTL_SECONDS, " ".join(scopes))

    async def _find_account(self, code: str) -> PartnerAccount | None:
        if not is_client_code(code):
            return None
        async with self._pool.acquire() as connection, connection.transaction():
            return await PartnerAuthRepository(connection).find_account(code)

    @staticmethod
    def _check_account(account: PartnerAccount, request: TokenRequest) -> None:
        if not secret_matches(request.client_secret, account.secret_hash):
            raise OAuthTokenError(OAuthErrorCode.INVALID_CLIENT, "wrong secret")
        if not account.is_active:
            raise OAuthTokenError(OAuthErrorCode.INVALID_CLIENT, "partner is switched off")
        if not ip_is_allowed(request.ip, account.allowed_ips):
            raise OAuthTokenError(OAuthErrorCode.INVALID_CLIENT, "address is not allowed")
        if not request.grant_type:
            raise OAuthTokenError(OAuthErrorCode.INVALID_REQUEST, "no grant_type")
        if request.grant_type != GRANT_TYPE:
            raise OAuthTokenError(OAuthErrorCode.UNSUPPORTED_GRANT_TYPE, "another grant_type")

    @staticmethod
    def _scopes_to_give(account: PartnerAccount, requested: str | None) -> list[str]:
        """What the partner asks for, or all it has when it asks for nothing."""
        scopes = sorted(set((requested or "").split())) or list(account.scopes)
        if not scopes:
            raise OAuthTokenError(OAuthErrorCode.INVALID_SCOPE, "partner has no scopes")
        if not set(scopes) <= set(account.scopes):
            raise OAuthTokenError(OAuthErrorCode.INVALID_SCOPE, "scope is not given to the partner")
        return scopes

    async def _save_token(
        self, token: str, account: PartnerAccount, scopes: list[str], request: TokenRequest
    ) -> None:
        """The token and its line in the journal: both are saved or neither."""
        entry = self._log_entry(request, account, CallEvent.TOKEN_ISSUE, status.HTTP_200_OK)
        try:
            async with self._pool.acquire() as connection, connection.transaction():
                repository = PartnerAuthRepository(connection)
                token_id = await repository.save_token(
                    sha256_hex(token), account.client_id, scopes, TOKEN_TTL_SECONDS
                )
                await repository.write_call_log(
                    replace(entry, token_id=token_id, scope=" ".join(scopes))
                )
        except StoredProcedureError as exc:
            # Switched off or changed between our read and the write.
            raise OAuthTokenError(OAuthErrorCode.INVALID_CLIENT, exc.message) from exc

    @staticmethod
    def _log_entry(
        request: TokenRequest, account: PartnerAccount, event: CallEvent, status_code: int
    ) -> CallLogEntry:
        return CallLogEntry(
            event=event,
            client_id=account.client_id,
            method=request.method,
            path=request.path,
            status_code=status_code,
            ip=request.ip,
        )
