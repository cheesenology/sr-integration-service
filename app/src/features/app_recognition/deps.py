from typing import Annotated

from asyncpg import Pool
from fastapi import Depends

from src.config import app_recognition_config
from src.database.pool import get_db_pool
from src.shared.composer import ComposerClient

from .journal import RecognitionJournal
from .repo import AppRecognitionStore
from .service import AppRecognitionService


def get_app_recognition_service(
    pool: Annotated[Pool, Depends(get_db_pool)],
) -> AppRecognitionService:
    store = AppRecognitionStore(pool)
    return AppRecognitionService(
        store=store,
        journal=RecognitionJournal(store),
        composer=ComposerClient(app_recognition_config, queue="app"),
        answer_timeout_seconds=app_recognition_config.answer_timeout_seconds,
    )


AppRecognitionServiceDep = Annotated[AppRecognitionService, Depends(get_app_recognition_service)]
