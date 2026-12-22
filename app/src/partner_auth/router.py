from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request, Response
from fastapi.security import HTTPBasic

from src.schema.base import BaseSchema

from .call_log import client_ip
from .deps import AnyPartnerDep, PartnerTokenServiceDep
from .errors import NO_STORE_HEADERS, OAuthErrorCode, OAuthTokenError
from .models import TOKEN_PATH
from .service import TokenRequest

router = APIRouter(tags=["Partner OAuth2"])
partner_router = APIRouter(tags=["Partner OAuth2"])

_basic = HTTPBasic(auto_error=False)


class TokenResponse(BaseSchema):
    access_token: str
    token_type: str = "Bearer"  # noqa: S105 — the name of the scheme
    expires_in: int
    scope: str


class PartnerResponse(BaseSchema):
    code: str
    scopes: list[str]


class TokenErrorResponse(BaseSchema):
    error: OAuthErrorCode


async def _client_credentials(
    request: Request, body_id: str | None, body_secret: str | None
) -> tuple[str, str]:
    """Basic, or the body for a partner that cannot send Basic. Both at once are refused."""
    try:
        basic = await _basic(request)
    except HTTPException as exc:
        raise OAuthTokenError(OAuthErrorCode.INVALID_CLIENT, "malformed Basic header") from exc
    if basic is not None:
        if body_secret:
            raise OAuthTokenError(OAuthErrorCode.INVALID_REQUEST, "credentials sent twice")
        return basic.username, basic.password
    if not body_id or not body_secret:
        raise OAuthTokenError(OAuthErrorCode.INVALID_CLIENT, "no credentials")
    return body_id, body_secret


@router.post(
    TOKEN_PATH,
    response_model=TokenResponse,
    summary="Выдать токен партнёру",
    description=(
        "OAuth2 client credentials. Вызывает сервер партнёра: `client_id` и `client_secret` через "
        "Basic (или в теле формы, если Basic невозможен), `grant_type=client_credentials`. Без "
        "`scope` токен получает все области партнёра. Функции БД: `admin.api_partner__read_by_code`, "
        "`admin.api_partner_token__issue`. Выдача и отказ пишутся в `admin.api_call_log_tab`."
    ),
    responses={
        400: {"model": TokenErrorResponse, "description": "Неверный запрос или область"},
        401: {"model": TokenErrorResponse, "description": "Неверный `client_id` или секрет"},
    },
)
async def issue_partner_token(
    request: Request,
    response: Response,
    service: PartnerTokenServiceDep,
    grant_type: Annotated[str | None, Form(examples=["client_credentials"])] = None,
    scope: Annotated[str | None, Form(examples=["orders.read"])] = None,
    client_id: Annotated[str | None, Form()] = None,
    client_secret: Annotated[str | None, Form()] = None,
) -> TokenResponse:
    client_code, secret = await _client_credentials(request, client_id, client_secret)
    token = await service.issue_token(
        TokenRequest(
            client_code=client_code,
            client_secret=secret,
            grant_type=grant_type,
            scope=scope,
            ip=client_ip(request),
            method=request.method,
            path=request.url.path,
        )
    )
    response.headers.update(NO_STORE_HEADERS)
    return TokenResponse(
        access_token=token.access_token, expires_in=token.expires_in, scope=token.scope
    )


@partner_router.get(
    "/me",
    response_model=PartnerResponse,
    summary="Проверить подключение партнёра",
    description=(
        "Код партнёра и области, которые действуют у токена сейчас. Вызывает партнёр, чтобы "
        "проверить токен. Область не нужна, данных маршрут не отдаёт. Функция БД: "
        "`admin.api_partner_token__read`."
    ),
    responses={401: {"description": "Токен недействителен или истёк"}},
)
async def read_current_partner(partner: AnyPartnerDep) -> PartnerResponse:
    return PartnerResponse(code=partner.code, scopes=list(partner.scopes))
