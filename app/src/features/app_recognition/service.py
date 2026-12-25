import asyncio
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, status
from loguru import logger

from src.shared.composer import ComposerClient, ComposerError, first_json_object

from .flat_check import Flat, flat_warning
from .images import UnreadablePhotoError, build_act_images, images_text
from .reading import ActReading, BadReadingError, act_reading, readings_agree
from .repo import AppRecognitionStore
from .schemas import AppRecognitionResult

PROMPT_PATH = Path(__file__).parent / "prompt.md"
IMAGES_PER_PHOTO = 4

NOT_AN_ACT = "На фото не видно акта приёма-передачи"
DIFFERENT_ACTS = "На фото акты разных квартир. Отправьте каждый акт отдельно"
NO_REMARKS = "На листе нет замечаний"

# Composer is told only the name of the object: given the numbers, it could repeat them.
OBJECT_QUESTION = """Должен быть объект «{resident}». В `object_matches` ответь, он ли написан на листе:
- true — он, в том числе сокращённо или русскими буквами; первую очередь пишут и с цифрой 1, и без неё («OIU 1» — это OIU);
- false — другой объект или другая очередь («OIU 1» — это не «OIU - 2»);
- null — название не разобрать.
В `object_text` пиши то, что на листе, а не то, что должно быть."""
NO_OBJECT_QUESTION = "`object_matches` — null."


class AppRecognitionService:
    """The texts of an act are personal data of a client: they never go to the log."""

    def __init__(
        self, *, store: AppRecognitionStore, composer: ComposerClient, answer_timeout_seconds: float
    ) -> None:
        self._store = store
        self._composer = composer
        self._answer_timeout_seconds = answer_timeout_seconds
        self._prompt = PROMPT_PATH.read_text(encoding="utf-8")

    async def recognize(self, flat_guid: UUID | None, photos: list[bytes]) -> AppRecognitionResult:
        try:
            images = await asyncio.to_thread(build_act_images, photos)
        except UnreadablePhotoError as exc:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST, "Файл повреждён, фото не открывается"
            ) from exc
        if not images:
            return AppRecognitionResult(message=NOT_AN_ACT, remarks=[])

        flat = await self._store.flat_get(flat_guid) if flat_guid else None
        try:
            async with asyncio.timeout(self._answer_timeout_seconds):
                reading = await self._read(images, flat)
        except (TimeoutError, BadReadingError) as exc:
            logger.warning(
                "APP recognition failed: {kind} {reason}", kind=type(exc).__name__, reason=exc
            )
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Не удалось распознать акт, попробуйте ещё раз",
            ) from exc
        if not reading.is_act:
            return AppRecognitionResult(message=NOT_AN_ACT, remarks=[])

        # One photo cannot hold two acts, though Composer once said so.
        if reading.different_acts and len(images) > IMAGES_PER_PHOTO:
            # Remarks of one flat must not end up on another.
            return AppRecognitionResult(message=DIFFERENT_ACTS, remarks=[])

        warning = flat_warning(flat, reading) if flat_guid else None
        messages = [warning] if warning else []
        if not reading.remarks:
            messages.append(NO_REMARKS)
        logger.info(
            "APP recognition: {count} remarks, flat {check}",
            count=len(reading.remarks),
            check="not given" if not flat_guid else "differs" if warning else "is the same",
        )
        return AppRecognitionResult(message=". ".join(messages) or None, remarks=reading.remarks)

    async def _read(self, images: list[bytes], flat: Flat | None) -> ActReading:
        prompt = self._prompt.replace(
            "{IMAGES}", images_text(len(images) // IMAGES_PER_PHOTO)
        ).replace(
            "{OBJECT}",
            OBJECT_QUESTION.format(resident=flat.resident) if flat else NO_OBJECT_QUESTION,
        )
        first, second = await asyncio.gather(
            self._read_once(prompt, images), self._read_once(prompt, images)
        )
        if first and readings_agree(first, second):
            return first
        logger.warning("APP recognition: two readings differ, reading again")
        third = await self._read_once(prompt, images)
        if third and (readings_agree(first, third) or readings_agree(second, third)):
            return third
        raise BadReadingError("прочтения не сошлись")

    async def _read_once(self, prompt: str, images: list[bytes]) -> ActReading | None:
        try:
            answer = await self._composer.read_plan(prompt, images)
            return act_reading(first_json_object(answer.text))
        except (ComposerError, BadReadingError) as exc:
            logger.warning(
                "APP reading failed: {kind} {reason}", kind=type(exc).__name__, reason=exc
            )
            return None
