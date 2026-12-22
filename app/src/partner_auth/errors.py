from enum import StrEnum

from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import JSONResponse

NO_STORE_HEADERS = {"Cache-Control": "no-store", "Pragma": "no-cache"}


class OAuthErrorCode(StrEnum):
    """RFC 6749, section 5.2."""

    INVALID_REQUEST = "invalid_request"
    INVALID_CLIENT = "invalid_client"
    INVALID_SCOPE = "invalid_scope"
    UNSUPPORTED_GRANT_TYPE = "unsupported_grant_type"


class OAuthTokenError(Exception):
    """A refusal of ``/oauth/token``. ``reason`` goes to our log only, the partner sees the code."""

    def __init__(self, code: OAuthErrorCode, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason

    @property
    def status_code(self) -> int:
        if self.code is OAuthErrorCode.INVALID_CLIENT:
            return status.HTTP_401_UNAUTHORIZED
        return status.HTTP_400_BAD_REQUEST


def invalid_token() -> HTTPException:
    """RFC 6750, section 3.1. One answer for every reason: the caller learns nothing more."""
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Токен недействителен или истёк",
        headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
    )


def insufficient_scope(scope: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=f"Нет доступа: нужна область {scope}",
        headers={"WWW-Authenticate": f'Bearer error="insufficient_scope", scope="{scope}"'},
    )


def register_partner_auth_handlers(app: FastAPI) -> None:
    @app.exception_handler(OAuthTokenError)
    async def oauth_token_error_handler(_request: Request, exc: OAuthTokenError) -> JSONResponse:
        headers = dict(NO_STORE_HEADERS)
        if exc.status_code == status.HTTP_401_UNAUTHORIZED:
            headers["WWW-Authenticate"] = 'Basic realm="oauth"'
        return JSONResponse({"error": exc.code}, status_code=exc.status_code, headers=headers)
