from dataclasses import dataclass
from uuid import UUID

from asyncpg import Connection, Pool

from src.repository.base import BaseRepository, scalar_from_sp_rows
from src.shared.pool_step import pool_step


@dataclass(frozen=True)
class Resident:
    resident_id: int
    name: str


class AppRecognitionRepository(BaseRepository):
    async def resident_list(self) -> list[Resident]:
        rows = await self.call_sp("rest.app_recognition__resident_list", cursor=True)
        return [Resident(int(str(row["resident_id"])), str(row["resident_name"])) for row in rows]

    async def flat_find(
        self, resident_id: int, flat_num: str, entrance: str, floor: str
    ) -> UUID | None:
        rows = await self.call_sp(
            "rest.app_recognition__flat_find", resident_id, flat_num, entrance, floor, cursor=True
        )
        guid = scalar_from_sp_rows(rows)
        return UUID(str(guid)) if guid else None


class AppRecognitionStore:
    """Each call takes its own connection: Composer reads the act for half a minute between them."""

    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    async def resident_list(self) -> list[Resident]:
        async def action(connection: Connection) -> list[Resident]:
            return await AppRecognitionRepository(connection).resident_list()

        return await pool_step(self._pool, action)

    async def flat_find(
        self, resident_id: int, flat_num: str, entrance: str, floor: str
    ) -> UUID | None:
        async def action(connection: Connection) -> UUID | None:
            return await AppRecognitionRepository(connection).flat_find(
                resident_id, flat_num, entrance, floor
            )

        return await pool_step(self._pool, action)
