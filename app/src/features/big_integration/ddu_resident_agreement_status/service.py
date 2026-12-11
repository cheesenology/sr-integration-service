from typing import TYPE_CHECKING

from fastapi.responses import JSONResponse

from ..error_reasons import Route, classify_database_error
from ..errors import BigIntegrationDatabaseError
from ..failed_calls import log_failed_call
from ..responses import big_integration_outcome_response, big_integration_success_response

if TYPE_CHECKING:
    from .repo import DduResidentAgreementStatusRepository


class DduResidentAgreementStatusService:
    def __init__(self, repository: DduResidentAgreementStatusRepository) -> None:
        self.repository = repository

    async def ddu_resident_agreement_status(
        self,
        body: dict[str, object],
    ) -> JSONResponse:
        try:
            await self.repository.ddu_resident_agreement_log_insert(body)
            return big_integration_success_response(None)
        except BigIntegrationDatabaseError as exc:
            outcome = classify_database_error(exc, Route.RESIDENT_AGREEMENT)
            log_failed_call(Route.RESIDENT_AGREEMENT, outcome, exc)
            return big_integration_outcome_response(exc.message, outcome)
