import json
from datetime import datetime

from src.repository import BaseRepository

from ..errors import to_big_integration_database_error

_DDU_MODULE_CODE = "DDU"


class KlEventRepository(BaseRepository):
    async def ddu_kl_event(
        self,
        event: str,
        placement_guid: str,
        event_date: datetime | None,
        payload: dict[str, object],
    ) -> None:
        try:
            await self.call_sp(
                "rest.ddu__kl_event",
                event,
                placement_guid,
                event_date,
                json.dumps(payload),
                module_code=_DDU_MODULE_CODE,
            )
        except Exception as exc:
            raise to_big_integration_database_error(exc) from exc
