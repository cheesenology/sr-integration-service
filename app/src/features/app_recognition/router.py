from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile

from src.config import app_recognition_config
from src.routers.config import api_prefix_config

from .auth import AppRecognitionBasicAuthDep
from .deps import AppRecognitionServiceDep
from .photos import MAX_PHOTO_MB, MAX_PHOTOS, read_photos
from .schemas import AppRecognitionResult
from .stub import StubCase, stub_answer

router = APIRouter(prefix=api_prefix_config.v1.app_recognition, tags=["APP Recognition (Buildest)"])


@router.post(
    "/recognize",
    response_model=AppRecognitionResult,
    summary="Распознать замечания с фото бумажного АПП",
    description=(
        "Принимает фото акта приёма-передачи, возвращает замечания с листа: вид работ и текст. "
        "Если прислан `flat_guid`, а на листе, похоже, другая квартира, предупреждает в `message`, "
        "замечания отдаются всё равно. Ничего не сохраняет и заявок не создаёт. "
        "Вызывает сервер Buildest.\n\n"
        "Читает Composer через Cursor SDK, ответ за 20–60 с. Квартиру с листа ищет "
        "`rest.app_recognition__flat_find` по ЖК, номеру, подъезду и этажу с листа.\n\n"
        "Пока `APP_RECOGNITION_LIVE` не включён, работает заглушка: фото не читается, готовый ответ "
        "выбирается параметром `stub`."
    ),
    responses={
        200: {
            "description": "Результат распознавания",
            "content": {
                "application/json": {
                    "examples": {
                        case.value: {"value": stub_answer(case).model_dump(mode="json")}
                        for case in StubCase
                    }
                }
            },
        },
        400: {
            "description": "Не JPEG и не PNG, фото слишком большое или их слишком много",
            "content": {
                "application/json": {"example": {"detail": "Нужно фото в JPEG или PNG: act.heic"}}
            },
        },
        503: {
            "description": "Распознавание не ответило, запрос можно повторить",
            "content": {
                "application/json": {
                    "example": {"detail": "Не удалось распознать акт, попробуйте ещё раз"}
                }
            },
        },
    },
)
async def recognize_app(
    _: AppRecognitionBasicAuthDep,
    service: AppRecognitionServiceDep,
    photos: Annotated[
        list[UploadFile],
        File(
            description=(
                f"Фото одного акта, JPEG или PNG: до {MAX_PHOTOS} штук, до {MAX_PHOTO_MB} МБ каждое."
            )
        ),
    ],
    flat_guid: Annotated[
        UUID | None,
        Form(
            description=(
                "GUID квартиры в BI, необязательный. С ней сверяется квартира, написанная на "
                "листе; без него сверки нет."
            )
        ),
    ] = None,
    stub: Annotated[
        StubCase, Query(description="Какой готовый ответ вернуть. Только у заглушки.")
    ] = StubCase.RECOGNIZED,
) -> AppRecognitionResult:
    contents = await read_photos(photos)
    if not app_recognition_config.live:
        return stub_answer(stub)
    return await service.recognize(flat_guid, contents)
