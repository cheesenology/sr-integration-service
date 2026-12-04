"""A line in the application log for every BIG call that did not succeed.

A 4xx is not repeated by BI, so this line is the only trace of a refused event. It carries the
route, status, reason, SQLSTATE and only the listed keys of the body: identifiers and statuses,
never names, phones, IIN or e-mail. The text of a 5xx is left out: a database error can quote data.
"""

from collections.abc import Iterable, Mapping

from loguru import logger

from src.php_compat.pdo_errors import php_error_state

from .error_reasons import ErrorOutcome, Route

_MAX_VALUE_LENGTH = 64


def log_failed_call(
    route: Route,
    outcome: ErrorOutcome,
    exc: BaseException,
    fields: Mapping[str, object] | None = None,
) -> None:
    logger.log(
        "INFO" if outcome.is_refusal else "ERROR",
        "BIG {route}: {status_code} {reason}, state {state}, fields {fields}",
        route=route,
        status_code=outcome.status_code,
        reason=outcome.reason,
        state=php_error_state(exc),
        fields=dict(fields or {}),
    )


def safe_fields(body: Mapping[str, object], keys: Iterable[str]) -> dict[str, str | None]:
    """The listed keys of a request body, shortened; a missing key is ``None``."""
    return {
        key: None if body.get(key) is None else str(body.get(key))[:_MAX_VALUE_LENGTH]
        for key in keys
    }
