from typing import TYPE_CHECKING

from fastapi.responses import JSONResponse

from ..error_reasons import Route, classify_database_error
from ..errors import BigIntegrationDatabaseError
from ..failed_calls import log_failed_call, safe_fields
from ..responses import big_integration_outcome_response, big_integration_success_response

if TYPE_CHECKING:
    from .repo import RequestCreateV3Repository

# Identifiers and the choice only: the body also has the client's name, phone, IIN and e-mail.
_LOGGED_KEYS = (
    "placementUUID",
    "status",
    "type",
    "preset_id",
    "application_id",
    "order_id",
    "deal_id",
)


class RequestCreateV3Service:
    def __init__(self, repository: RequestCreateV3Repository) -> None:
        self.repository = repository

    async def request_create_v3(self, body: dict[str, object]) -> JSONResponse:
        try:
            client_request_id = await self.repository.ddu_create_request_v2(body)
            row = await self.repository.ddu_request_get(client_request_id)
            return big_integration_success_response(row)
        except BigIntegrationDatabaseError as exc:
            outcome = classify_database_error(exc, Route.REQUEST_CREATE)
            log_failed_call(Route.REQUEST_CREATE, outcome, exc, safe_fields(body, _LOGGED_KEYS))
            return big_integration_outcome_response(exc.message, outcome)
