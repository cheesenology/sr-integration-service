import json

from fastapi import Request, status
from fastapi.responses import JSONResponse

from .error_reasons import Reason
from .responses import big_integration_error_response


async def read_json_object(request: Request) -> dict[str, object] | JSONResponse:
    try:
        body = await request.json()
    except json.JSONDecodeError, UnicodeDecodeError:
        return _invalid_json()

    if not isinstance(body, dict):
        return _invalid_json()

    return body


def _invalid_json() -> JSONResponse:
    return big_integration_error_response(
        "Invalid JSON",
        status_code=status.HTTP_400_BAD_REQUEST,
        reason=Reason.INVALID_JSON,
    )
