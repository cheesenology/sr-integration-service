import json
from uuid import UUID

from asyncpg import Connection, Pool

from src.repository.base import BaseRepository
from src.shared.pool_step import pool_step

from .flat_check import Flat


class AppRecognitionRepository(BaseRepository):
    async def flat_get(self, flat_guid: UUID) -> Flat | None:
        rows = await self.call_sp("rest.app_recognition__flat_get", flat_guid, cursor=True)
        if not rows:
            return None
        row = rows[0]
        return Flat(
            resident=str(row["resident_name"]),
            entrance=str(row["entrance"]),
            floor=str(row["floor"]),
            flat=str(row["flat_num"]),
        )

    async def log_insert(self, params: dict[str, object]) -> None:
        payload = json.dumps(_without_zero_characters(params), ensure_ascii=False)
        await self.call_sp("rest.app_recognition__log_insert", payload)


def _without_zero_characters(value: object) -> object:
    """PostgreSQL refuses them in a text, and Composer may answer anything."""
    match value:
        case str():
            return value.replace("\x00", "")
        case dict():
            return {key: _without_zero_characters(item) for key, item in value.items()}
        case list():
            return [_without_zero_characters(item) for item in value]
    return value


class AppRecognitionStore:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def flat_get(self, flat_guid: UUID) -> Flat | None:
        """Gives the connection back at once: Composer then reads the act for half a minute."""

        async def action(connection: Connection) -> Flat | None:
            return await AppRecognitionRepository(connection).flat_get(flat_guid)

        return await pool_step(self._pool, action)

    async def log_insert(self, params: dict[str, object]) -> None:
        async def action(connection: Connection) -> None:
            await AppRecognitionRepository(connection).log_insert(params)

        await pool_step(self._pool, action)
