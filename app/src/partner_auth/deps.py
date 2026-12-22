from collections.abc import Awaitable, Callable
from typing import Annotated

from asyncpg import Pool
from fastapi import Depends, Request
from fastapi.openapi.models import OAuthFlowClientCredentials, OAuthFlows
from fastapi.security import OAuth2
from fastapi.security.utils import get_authorization_scheme_param
from loguru import logger

from src.database import get_db_pool

from .call_log import PartnerCall, client_ip, remember_call
from .credentials import ip_is_allowed, is_access_token, is_scope_name, sha256_hex
from .errors import insufficient_scope, invalid_token
from .models import TOKEN_PATH, Partner
from .repo import PartnerAuthRepository
from .service import PartnerTokenService

_partner_oauth2 = OAuth2(
    flows=OAuthFlows(clientCredentials=OAuthFlowClientCredentials(tokenUrl=TOKEN_PATH, scopes={})),
    scheme_name="PartnerOAuth2",
    description="Токен партнёра: `POST /oauth/token`, client credentials.",
    auto_error=False,
)


async def _authenticate(
    request: Request, authorization: str | None, pool: Pool, scope: str | None
) -> Partner:
    scheme, token = get_authorization_scheme_param(authorization)
    if scheme.lower() != "bearer" or not is_access_token(token):
        raise invalid_token()

    # A connection of its own, given back before the route takes one: a request that holds
    # one connection and waits for a second can stop the whole pool.
    async with pool.acquire() as connection, connection.transaction():
        partner = await PartnerAuthRepository(connection).find_partner_by_token(sha256_hex(token))
    if partner is None:
        raise invalid_token()

    remember_call(request, PartnerCall(partner, scope, pool))
    if not ip_is_allowed(client_ip(request), partner.allowed_ips):
        logger.warning(
            "Partner {code}: address {ip} is not allowed",
            code=partner.code,
            ip=client_ip(request),
        )
        raise invalid_token()
    return partner


def partner_auth(scope: str) -> Callable[..., Awaitable[Partner]]:
    """The check of a partner route: a live token that has ``scope``. Returns who is calling.

    ``partner: Annotated[Partner, Depends(partner_auth("orders.read"))]``. A wrong name of the scope
    stops the service at start, so a route cannot open by a typo.
    """
    if not is_scope_name(scope):
        raise ValueError(f"Invalid partner scope: {scope!r}")

    async def verify(
        request: Request,
        authorization: Annotated[str | None, Depends(_partner_oauth2)],
        pool: Annotated[Pool, Depends(get_db_pool)],
    ) -> Partner:
        partner = await _authenticate(request, authorization, pool, scope)
        if scope not in partner.scopes:
            raise insufficient_scope(scope)
        return partner

    return verify


async def _partner_without_scope(
    request: Request,
    authorization: Annotated[str | None, Depends(_partner_oauth2)],
    pool: Annotated[Pool, Depends(get_db_pool)],
) -> Partner:
    return await _authenticate(request, authorization, pool, None)


# Only for ``/partner/me``, which gives no data. A route with data takes ``partner_auth``.
AnyPartnerDep = Annotated[Partner, Depends(_partner_without_scope)]


def get_partner_token_service(
    pool: Annotated[Pool, Depends(get_db_pool)],
) -> PartnerTokenService:
    return PartnerTokenService(pool)


PartnerTokenServiceDep = Annotated[PartnerTokenService, Depends(get_partner_token_service)]
