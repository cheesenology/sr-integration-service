from typing import Annotated

from fastapi import Depends

from src.database.deps import DatabaseConnectionDep

from .repo import KlEventRepository
from .service import KlEventService


def get_kl_event_service(connection: DatabaseConnectionDep) -> KlEventService:
    return KlEventService(repository=KlEventRepository(connection=connection))


KlEventServiceDep = Annotated[KlEventService, Depends(get_kl_event_service)]
