"""Contract of BIG routes moved from PHP ``IntegrationController``: the same bytes as PHP.

Errors here are exceptions, so the request transaction rolls back (see "Данные и транзакции"
in CLAUDE.md); the handlers turn them into the response PHP gave.
"""

from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from loguru import logger

from src.config import big_integration_auth_config
from src.php_compat.basic_auth import php_basic_credentials
from src.php_compat.json_codec import php_json_encode, php_json_encode_pretty
from src.php_compat.pdo_errors import php_error_state
from src.php_compat.responses import PHP_HTML_CONTENT_TYPE, PHP_WWW_AUTHENTICATE
from src.security import verify_basic_credentials
from src.security.shown_login import shown_basic

from .error_reasons import PARTNER_ERROR_CODES, Reason, Route, classify_database_error
from .errors import BigIntegrationDatabaseError

_CONTENT_TYPE = "application/json"
_CACHE_HEADERS = {"Cache-Control": "no-cache, must-revalidate, max-age=0"}
_METHOD_NOT_ALLOWED = "Неподдерживаемый метод"


_OTHER_ERROR_CODE = "P400"

# The route of a PHP-style address: the segment after ``big_integration``. ``php_route`` also takes
# ``/<route>/<key>/<value>``, so the rest of the path does not matter.
_ROUTES_BY_SEGMENT = {
    "remont-preset-list-v2": Route.REMONT_PRESET,
    "remont-preset": Route.REMONT_PRESET,
    "request-info": Route.LOOKUP,
    "request-status-info": Route.LOOKUP,
    "ddu-request-info": Route.LOOKUP,
    "ddu-flat-info": Route.LOOKUP,
}


class BigIntegrationRequestError(Exception):
    def __init__(
        self,
        message: str,
        *,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        reason: Reason | None = None,
    ) -> None:
        self.message = message
        self.status_code = status_code
        self.reason = reason
        super().__init__(message)

    def to_response(self) -> Response:
        return php_error_response(self.message, status_code=self.status_code, reason=self.reason)


class PhpResponseJsonError(BigIntegrationRequestError):
    """PHP ``response_json`` on an error: ``error.code`` equal to the status, pretty JSON.

    PHP gave 400 for every error; a failure on our side is a 5xx now, with the same body.
    """

    def __init__(
        self,
        message: str,
        *,
        data: object | None = None,
        status_code: int = status.HTTP_400_BAD_REQUEST,
        reason: Reason | None = None,
    ) -> None:
        super().__init__(message, status_code=status_code, reason=reason)
        # An empty object when not passed: PHP filled ``data`` with ``new stdClass()`` beforehand.
        self.data = {} if data is None else data

    def to_response(self) -> Response:
        error: dict[str, object] = {"code": self.status_code, "message": self.message}
        if self.reason is not None:
            error["reason"] = self.reason
        envelope = {"data": self.data, "response": False, "error": error}
        return php_response(php_json_encode_pretty(envelope), status_code=self.status_code)


def php_bi_error_code(message: str) -> str:
    """``_getBiErrorCode``: the code a function raised at the start of its text, or P400."""
    code = message[:4]
    return code if code in PARTNER_ERROR_CODES else _OTHER_ERROR_CODE


class BigIntegrationUnauthorizedError(Exception):
    pass


def php_response(content: bytes, *, status_code: int = status.HTTP_200_OK) -> Response:
    return Response(
        content=content,
        status_code=status_code,
        media_type=_CONTENT_TYPE,
        headers=_CACHE_HEADERS,
    )


def php_success_response(data: object) -> Response:
    envelope = {"data": data, "response": True, "error": {"message": ""}}
    return php_response(php_json_encode(envelope))


def php_response_json_success(data: object) -> Response:
    """PHP ``response_json`` on a success."""
    envelope = {"data": data, "response": True, "error": {"code": 0, "message": ""}}
    return php_response(php_json_encode_pretty(envelope))


def php_error_response(
    message: str,
    *,
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
    reason: Reason | None = None,
) -> Response:
    error: dict[str, object] = {"message": message}
    if reason is not None:
        error["reason"] = reason
    envelope = {"data": None, "response": False, "error": error}
    return php_response(php_json_encode(envelope), status_code=status_code)


def php_route_of(path: str) -> Route:
    segments = path.strip("/").split("/")
    if "big_integration" in segments:
        index = segments.index("big_integration") + 1
        if index < len(segments):
            return _ROUTES_BY_SEGMENT.get(segments[index], Route.OTHER)
    return Route.OTHER


def register_big_integration_handlers(app: FastAPI) -> None:
    async def request_error(request: Request, exc: BigIntegrationRequestError) -> Response:
        logger.log(
            "INFO" if exc.status_code < status.HTTP_500_INTERNAL_SERVER_ERROR else "ERROR",
            "BIG route {path}: {status_code} {reason}",
            path=request.url.path,
            status_code=exc.status_code,
            reason=exc.reason,
        )
        return exc.to_response()

    async def database_error(request: Request, exc: BigIntegrationDatabaseError) -> Response:
        outcome = classify_database_error(exc, php_route_of(request.url.path))
        logger.log(
            "INFO" if outcome.is_refusal else "ERROR",
            "BIG route {path}: database error, state {state}, reason {reason}",
            path=request.url.path,
            state=php_error_state(exc),
            reason=outcome.reason,
        )
        return php_error_response(
            exc.message,
            status_code=outcome.status_code,
            reason=outcome.reason,
        )

    async def unauthorized(_: Request, __: BigIntegrationUnauthorizedError) -> Response:
        # PHP sends no body here, and text/html is its default content type.
        return Response(
            status_code=status.HTTP_401_UNAUTHORIZED,
            media_type=PHP_HTML_CONTENT_TYPE,
            headers={**_CACHE_HEADERS, "WWW-Authenticate": PHP_WWW_AUTHENTICATE},
        )

    app.add_exception_handler(BigIntegrationRequestError, request_error)
    app.add_exception_handler(BigIntegrationDatabaseError, database_error)
    app.add_exception_handler(BigIntegrationUnauthorizedError, unauthorized)


_SHOWN_LOGIN = shown_basic(
    "BiGroupBasic",
    "Basic как в PHP: учётка `INTEGRATION_HS_BI_*`. Нет заголовка, он неверный или схема написана "
    "не как `Basic` с большой буквы: 401 с пустым телом.",
)


async def _require_php_basic_auth(request: Request, _: Annotated[None, _SHOWN_LOGIN]) -> None:
    credentials = await php_basic_credentials(request)
    if credentials is None:
        raise BigIntegrationUnauthorizedError
    try:
        verify_basic_credentials(
            big_integration_auth_config,
            credentials,
            api_name="Big integration",
        )
    except HTTPException as exc:
        if exc.status_code != status.HTTP_401_UNAUTHORIZED:
            raise
        raise BigIntegrationUnauthorizedError from exc


PhpBasicAuthDep = Annotated[None, Depends(_require_php_basic_auth)]


async def method_not_allowed(_: PhpBasicAuthDep) -> Response:
    return php_error_response(_METHOD_NOT_ALLOWED, status_code=status.HTTP_405_METHOD_NOT_ALLOWED)


async def response_json_method_not_allowed(_: PhpBasicAuthDep) -> Response:
    """PHP ``response_json`` routes do not answer 405: a method other than POST is a 400 error."""
    raise PhpResponseJsonError(_METHOD_NOT_ALLOWED)
