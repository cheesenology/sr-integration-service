from typing import TYPE_CHECKING

from fastapi.responses import JSONResponse

from ..error_reasons import Route, classify_database_error
from ..errors import BigIntegrationDatabaseError
from ..failed_calls import log_failed_call, safe_fields
from ..responses import big_integration_outcome_response, big_integration_success_response

if TYPE_CHECKING:
    from .repo import RequestEventV3Repository

# The whole body of an event: no personal data in it.
_LOGGED_KEYS = ("client_request_id", "placementUUID", "status", "request_type")


class RequestEventV3Service:
    def __init__(self, repository: RequestEventV3Repository) -> None:
        self.repository = repository

    async def request_event_v3(self, body: dict[str, object]) -> JSONResponse:
        try:
            client_request_id = await self.repository.ddu_request_event_v3(body)
            row = await self.repository.ddu_request_get(client_request_id)
            return big_integration_success_response(row)
        except BigIntegrationDatabaseError as exc:
            outcome = classify_database_error(exc, Route.REQUEST_EVENT)
            log_failed_call(Route.REQUEST_EVENT, outcome, exc, safe_fields(body, _LOGGED_KEYS))
            return big_integration_outcome_response(exc.message, outcome)
