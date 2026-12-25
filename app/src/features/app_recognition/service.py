import asyncio
from pathlib import Path
from uuid import UUID

from fastapi import HTTPException, status
from loguru import logger

from src.shared.composer import ComposerClient, ComposerError, first_json_object

from .images import UnreadablePhotoError, build_act_images, images_text
from .reading import ActReading, BadReadingError, act_reading, readings_agree
from .repo import AppRecognitionStore, Resident
from .schemas import AppRecognitionResult

PROMPT_PATH = Path(__file__).parent / "prompt.md"
IMAGES_PER_PHOTO = 4

NOT_AN_ACT = "На фото не видно акта приёма-передачи"
DIFFERENT_ACTS = "На фото акты разных квартир. Отправьте каждый акт отдельно"
OTHER_FLAT = "Возможно, это другая квартира"
FLAT_NOT_CHECKED = "Не удалось сверить квартиру с листом, проверьте сами"
NO_REMARKS = "На листе нет замечаний"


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

        # Without a flat to compare with, the database is not needed.
        residents = await self._store.resident_list() if flat_guid else []
        try:
            async with asyncio.timeout(self._answer_timeout_seconds):
                reading = await self._read(images, residents)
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

        messages = []
        flat_check = "skipped"
        if flat_guid:
            act_guid = await self._find_flat(reading, residents)
            flat_check = (
                "not found" if act_guid is None else "same" if act_guid == flat_guid else "other"
            )
            if act_guid != flat_guid:
                messages.append(_flat_warning(reading, found=act_guid is not None))
        if not reading.remarks:
            messages.append(NO_REMARKS)
        logger.info(
            "APP recognition: {count} remarks, flat on the act: {flat}",
            count=len(reading.remarks),
            flat=flat_check,
        )
        return AppRecognitionResult(message=". ".join(messages) or None, remarks=reading.remarks)

    async def _read(self, images: list[bytes], residents: list[Resident]) -> ActReading:
        prompt = self._prompt.replace(
            "{IMAGES}", images_text(len(images) // IMAGES_PER_PHOTO)
        ).replace("{RESIDENTS}", "; ".join(resident.name for resident in residents))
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

    async def _find_flat(self, reading: ActReading, residents: list[Resident]) -> UUID | None:
        resident_ids = {resident.name.casefold(): resident.resident_id for resident in residents}
        resident_id = resident_ids.get((reading.resident or "").casefold())
        if not (resident_id and reading.flat and reading.entrance and reading.floor):
            return None
        return await self._store.flat_find(
            resident_id, reading.flat, reading.entrance, reading.floor
        )


def _flat_warning(reading: ActReading, *, found: bool) -> str:
    # Not found is most often a misread digit on the right act, so it does not blame the act.
    warning = OTHER_FLAT if found else FLAT_NOT_CHECKED
    return (
        f"{warning}. На листе: «{reading.object_text or '—'}», "
        f"подъезд {reading.entrance or '—'}, этаж {reading.floor or '—'}, кв. {reading.flat or '—'}"
    )
