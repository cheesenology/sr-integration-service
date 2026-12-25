"""Journal of recognitions for our own analysis: a row of `public.app_recognition_log_tab` and the
photos in our storage. It never fails or holds a recognition: a lost row is only a line in the log."""

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from uuid import UUID

from loguru import logger

from src.config import file_store_config, minio_config
from src.storage.minio_client import put_object
from src.storage.modes import logical_path_to_object_key

from .flat_check import FlatCheck
from .reading import ActReading
from .repo import AppRecognitionStore
from .schemas import AppRecognitionResult

PNG_START = b"\x89PNG"
# The person waits for the answer: the photos get a part of the limit, so that a hung storage does
# not cost the row.
PHOTOS_SECONDS = 6
WRITE_SECONDS = 10


class RecognitionStatus(StrEnum):
    RECOGNIZED = "RECOGNIZED"
    NO_REMARKS = "NO_REMARKS"
    NOT_AN_ACT = "NOT_AN_ACT"
    DIFFERENT_ACTS = "DIFFERENT_ACTS"
    ERROR = "ERROR"


@dataclass
class JournalEntry:
    """Filled along the recognition, so that a failed one shows how far it went."""

    flat_guid: UUID | None
    started: float = field(default_factory=time.monotonic)
    status: RecognitionStatus = RecognitionStatus.ERROR
    error_text: str | None = None
    flat_check: FlatCheck | None = None
    reading: ActReading | None = None
    result: AppRecognitionResult | None = None
    readings: list[dict[str, object]] = field(default_factory=list)

    def params(self, photos_cnt: int) -> dict[str, object]:
        reading, result = self.reading, self.result
        return {
            "duration_ms": round((time.monotonic() - self.started) * 1000),
            "status": self.status,
            "error_text": self.error_text,
            "flat_guid": str(self.flat_guid) if self.flat_guid else None,
            "flat_check": self.flat_check,
            "object_text": reading.object_text if reading else None,
            "entrance": reading.entrance if reading else None,
            "floor": reading.floor if reading else None,
            "flat_num": reading.flat if reading else None,
            "message": result.message if result else None,
            "remarks": result.model_dump(mode="json")["remarks"] if result else [],
            "readings": self.readings,
            "photos_cnt": photos_cnt,
            "photos": [],
        }


class RecognitionJournal:
    def __init__(self, store: AppRecognitionStore) -> None:
        self._store = store

    async def write(self, entry: JournalEntry, photos: list[bytes]) -> None:
        try:
            async with asyncio.timeout(WRITE_SECONDS):
                # Counted before the photos are stored: it is the time of the recognition.
                params = entry.params(len(photos))
                params["photos"] = [url for url in await self._store_photos(photos) if url]
                await self._store.log_insert(params)
        except Exception as exc:
            # The kind only: a database error quotes the row, and the row has the texts of the act.
            logger.error("APP journal: not written: {kind}", kind=type(exc).__name__)

    async def _store_photos(self, photos: list[bytes]) -> list[str | None]:
        if not minio_config.is_configured:
            logger.warning("APP journal: MINIO_* is not configured, photos are not kept")
            return []
        name = uuid.uuid4()
        return await asyncio.gather(
            *(_store_photo(f"{name}_{number}", photo) for number, photo in enumerate(photos, 1))
        )


async def _store_photo(name: str, photo: bytes) -> str | None:
    extension, content_type = (
        ("png", "image/png") if photo.startswith(PNG_START) else ("jpg", "image/jpeg")
    )
    path = f"/documents/{date.today():%Y.%m.%d}/app_recognition/{name}.{extension}"
    try:
        async with asyncio.timeout(PHOTOS_SECONDS):
            await put_object(
                key=logical_path_to_object_key(path), body=photo, content_type=content_type
            )
    except Exception as exc:
        logger.error("APP journal: photo not kept: {kind}", kind=type(exc).__name__)
        return None
    return file_store_config.file_url(path)
