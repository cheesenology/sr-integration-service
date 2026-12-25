from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, UploadFile

from src.routers.config import api_prefix_config

from .auth import AppRecognitionBasicAuthDep
from .photos import MAX_PHOTO_MB, MAX_PHOTOS, check_photos
from .schemas import AppRecognitionResult
from .stub import StubCase, stub_answer

router = APIRouter(prefix=api_prefix_config.v1.app_recognition, tags=["APP Recognition (Buildest)"])


@router.post(
    "/recognize",
    response_model=AppRecognitionResult,
    summary="Распознать замечания с фото бумажного АПП",
    description=(
        "**Сейчас заглушка: фото не читается, ответ готовый, выбирается параметром `stub`.** "
        "Формат запроса и ответа рабочий.\n\n"
        "Принимает GUID квартиры и фото её акта приёма-передачи, возвращает замечания с листа: "
        "вид работ и текст. Если на листе, похоже, другая квартира, предупреждает в `message`, "
        "замечания отдаются всё равно. Ничего не сохраняет и заявок не создаёт. "
        "Вызывает сервер Buildest."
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
    },
)
async def recognize_app(
    _: AppRecognitionBasicAuthDep,
    flat_guid: Annotated[
        UUID, Form(description="GUID квартиры в BI. С ней сверяется квартира, написанная на листе.")
    ],
    photos: Annotated[
        list[UploadFile],
        File(
            description=(
                f"Фото одного акта, JPEG или PNG: до {MAX_PHOTOS} штук, до {MAX_PHOTO_MB} МБ каждое."
            )
        ),
    ],
    stub: Annotated[
        StubCase, Query(description="Какой готовый ответ вернуть. Только у заглушки.")
    ] = StubCase.RECOGNIZED,
) -> AppRecognitionResult:
    await check_photos(photos)
    return stub_answer(stub)
