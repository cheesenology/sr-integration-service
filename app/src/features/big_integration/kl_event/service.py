from datetime import datetime
from enum import StrEnum
from typing import TYPE_CHECKING
from uuid import UUID

from fastapi.responses import JSONResponse

from ..error_reasons import Reason
from ..php_contract import BigIntegrationRequestError
from ..responses import big_integration_success_response

if TYPE_CHECKING:
    from .repo import KlEventRepository


class KlEvent(StrEnum):
    CREATED = "KL_CREATED"
    UPDATED = "KL_UPDATED"


class KlEventService:
    def __init__(self, repository: KlEventRepository) -> None:
        self.repository = repository

    async def save_kl_event(self, body: dict[str, object]) -> JSONResponse:
        # A bad notice is 400 (do not retry, see RESPONSE_CODES for BI); a database failure is
        # not caught here: the request rolls back and the BIG handler answers 500 (retry).
        event = _event(body.get("event"))
        placement_guid = _placement_guid(body.get("placementUUID"))
        event_date = _event_date(body.get("event_date"))
        await self.repository.ddu_kl_event(event, placement_guid, event_date, body)
        return big_integration_success_response(None)


def _event(value: object) -> KlEvent:
    try:
        return KlEvent(value)
    except ValueError:
        raise BigIntegrationRequestError(
            f"Неизвестный event: {value}", reason=_invalid_or_missing(value)
        ) from None


def _placement_guid(value: object) -> str:
    try:
        # One spelling in the journal (lower case, with hyphens), whatever form the UUID came in.
        return str(UUID(str(value)))
    except ValueError:
        raise BigIntegrationRequestError(
            f"Неверный placementUUID: {value}", reason=_invalid_or_missing(value)
        ) from None


def _event_date(value: object) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise BigIntegrationRequestError(
            f"Неверный event_date: {value}", reason=Reason.INVALID_FIELD
        ) from None
    if parsed.tzinfo is None:
        raise BigIntegrationRequestError(
            f"event_date без часового пояса: {value}", reason=Reason.INVALID_FIELD
        )
    return parsed


def _invalid_or_missing(value: object) -> Reason:
    return Reason.FIELD_REQUIRED if value is None or value == "" else Reason.INVALID_FIELD
