from typing import TYPE_CHECKING

from fastapi import status
from fastapi.responses import JSONResponse

from ..error_reasons import Reason, Route, classify_database_error
from ..errors import BigIntegrationDatabaseError
from ..failed_calls import log_failed_call
from ..responses import (
    big_integration_error_response,
    big_integration_outcome_response,
    big_integration_success_response,
)

if TYPE_CHECKING:
    from .repo import DduFlatInfoMultipleRepository


class DduFlatInfoMultipleService:
    def __init__(self, repository: DduFlatInfoMultipleRepository) -> None:
        self.repository = repository

    async def ddu_flat_info_multiple(self, body: dict[str, object]) -> JSONResponse:
        flat_guids = body.get("flat_guids")
        if not isinstance(flat_guids, list) or not flat_guids:
            return big_integration_error_response(
                'Поле "flat_guids" не заполнено',
                status_code=status.HTTP_400_BAD_REQUEST,
                reason=Reason.FIELD_REQUIRED,
            )

        normalized_flat_guids = [str(flat_guid) for flat_guid in flat_guids]

        try:
            rows = await self.repository.ddu_flat_info_multiple(normalized_flat_guids)
            return big_integration_success_response(rows)
        except BigIntegrationDatabaseError as exc:
            outcome = classify_database_error(exc, Route.OTHER)
            log_failed_call(Route.OTHER, outcome, exc)
            return big_integration_outcome_response(exc.message, outcome)
