from typing import Any

from fastapi import status
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from .error_reasons import ErrorOutcome, Reason


def big_integration_success_response(data: Any) -> JSONResponse:
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "data": jsonable_encoder(data),
            "response": True,
            "error": {"message": ""},
        },
    )


def big_integration_error_response(
    message: str,
    *,
    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR,
    reason: Reason | None = None,
) -> JSONResponse:
    error: dict[str, str] = {"message": message}
    if reason is not None:
        error["reason"] = reason
    return JSONResponse(
        status_code=status_code,
        content={
            "data": None,
            "response": False,
            "error": error,
        },
    )


def big_integration_outcome_response(message: str, outcome: ErrorOutcome) -> JSONResponse:
    return big_integration_error_response(
        message,
        status_code=outcome.status_code,
        reason=outcome.reason,
    )
