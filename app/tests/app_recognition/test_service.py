"""The real recognition: Composer and the database are replaced, the photos are drawn here."""

import asyncio
import json
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

import cv2
import numpy as np
import pytest
from fastapi import HTTPException

from src.features.app_recognition.flat_check import Flat
from src.features.app_recognition.images import build_act_images, images_text
from src.features.app_recognition.service import AppRecognitionService
from src.shared.composer import ComposerAnswer, ComposerError

FLAT_GUID = UUID("71cf025a-07aa-42c7-8817-9507859c4796")
FLAT = Flat(resident="OIU", entrance="6", floor="3", flat="195")
ON_THE_ACT = "На листе: «OIU 1», подъезд 6, этаж 3, кв. 195"
ACT = {
    "is_act": True,
    "object_text": "OIU 1",
    "object_matches": True,
    "entrance": "6",
    "floor": "3",
    "flat": "195",
    "notes": ["1. Кухня - труба слива лежит на полу", "2. окно не закрывается"],
    "remarks": [
        {"type_code": 200, "text": "Кухня: труба слива лежит на полу"},
        {"type_code": None, "text": "Окно не закрывается"},
    ],
}


def jpeg(image: np.ndarray) -> bytes:
    return cv2.imencode(".jpg", image)[1].tobytes()


def sheet() -> bytes:
    image = np.full((1600, 1200, 3), 230, np.uint8)
    for top in range(200, 1500, 60):
        cv2.putText(image, "text of the act", (100, top), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 5)
    return jpeg(image)


def black() -> bytes:
    return jpeg(np.zeros((1600, 1200, 3), np.uint8))


def answer(**overrides: Any) -> ComposerAnswer:
    text = "```json\n" + json.dumps(ACT | overrides, ensure_ascii=False) + "\n```"
    return ComposerAnswer(text=text, seconds=20, input_tokens=1, output_tokens=1)


@pytest.fixture
def store() -> AsyncMock:
    store = AsyncMock()
    store.flat_get.return_value = FLAT
    return store


@pytest.fixture
def composer() -> AsyncMock:
    composer = AsyncMock()
    composer.read_plan.return_value = answer()
    return composer


@pytest.fixture
def service(store: AsyncMock, composer: AsyncMock) -> AppRecognitionService:
    return AppRecognitionService(store=store, composer=composer, answer_timeout_seconds=5)


async def recognize(service: AppRecognitionService, *photos: bytes) -> dict[str, Any]:
    return (await service.recognize(FLAT_GUID, list(photos) or [sheet()])).model_dump(mode="json")


async def test_flat_and_remarks(
    service: AppRecognitionService, store: AsyncMock, composer: AsyncMock
) -> None:
    assert await recognize(service) == {
        "message": None,
        "remarks": ACT["remarks"],
    }
    store.flat_get.assert_awaited_once_with(FLAT_GUID)
    prompt, images = composer.read_plan.await_args.args
    assert "Должен быть объект «OIU»" in prompt
    assert "195" not in prompt
    assert "{IMAGES}" not in prompt
    assert "{OBJECT}" not in prompt
    assert len(images) == 4


@pytest.mark.parametrize(
    "different",
    [{"flat": "185"}, {"floor": "8"}, {"entrance": "5"}, {"object_matches": False}],
)
async def test_other_flat_is_a_warning_and_remarks_stay(
    service: AppRecognitionService, composer: AsyncMock, different: dict[str, Any]
) -> None:
    composer.read_plan.return_value = answer(**different)
    act = ACT | different
    assert await recognize(service) == {
        "message": (
            "Возможно, это другая квартира. Выбрана: OIU, подъезд 6, этаж 3, кв. 195. "
            f"На листе: «OIU 1», подъезд {act['entrance']}, этаж {act['floor']}, кв. {act['flat']}"
        ),
        "remarks": ACT["remarks"],
    }


@pytest.mark.parametrize("unread", ["entrance", "floor", "flat"])
async def test_unread_number_is_not_guessed(
    service: AppRecognitionService, composer: AsyncMock, unread: str
) -> None:
    composer.read_plan.return_value = answer(**{unread: None})
    message = (await recognize(service))["message"]
    assert message.startswith("Не удалось сверить квартиру с листом, проверьте сами. Выбрана: OIU")


async def test_unread_object_with_the_right_numbers_is_the_same_flat(
    service: AppRecognitionService, composer: AsyncMock
) -> None:
    composer.read_plan.return_value = answer(object_matches=None)
    assert (await recognize(service))["message"] is None


async def test_unknown_guid(service: AppRecognitionService, store: AsyncMock) -> None:
    store.flat_get.return_value = None
    body = await recognize(service)
    assert body["message"] == (
        f"Не удалось сверить квартиру с листом, проверьте сами. {ON_THE_ACT}"
    )
    assert body["remarks"] == ACT["remarks"]


@pytest.mark.parametrize(
    ("in_database", "same"),
    [("100(195)", True), ("195(100)", True), ("195 ЧО", True), ("195а(7)", True), ("1950", False)],
)
async def test_numbers_of_the_database(
    service: AppRecognitionService, store: AsyncMock, in_database: str, same: bool
) -> None:
    store.flat_get.return_value = Flat("OIU", "6", "3", in_database)
    assert ((await recognize(service))["message"] is None) is same


async def test_without_flat_guid_the_flat_is_not_checked(
    service: AppRecognitionService, store: AsyncMock
) -> None:
    result = (await service.recognize(None, [sheet()])).model_dump(mode="json")
    assert result == {"message": None, "remarks": ACT["remarks"]}
    store.flat_get.assert_not_awaited()


async def test_no_remarks(service: AppRecognitionService, composer: AsyncMock) -> None:
    composer.read_plan.return_value = answer(notes=["Все замечания устранены"], remarks=[])
    assert await recognize(service) == {
        "message": "На листе нет замечаний",
        "remarks": [],
    }
    assert composer.read_plan.await_count == 2


async def test_acts_of_different_flats(service: AppRecognitionService, composer: AsyncMock) -> None:
    composer.read_plan.return_value = answer(different_acts=True)
    assert await recognize(service, sheet(), sheet()) == {
        "message": "На фото акты разных квартир. Отправьте каждый акт отдельно",
        "remarks": [],
    }


async def test_blank_picture_does_not_reach_composer(
    service: AppRecognitionService, composer: AsyncMock
) -> None:
    body = await recognize(service, black())
    assert body["message"] == "На фото не видно акта приёма-передачи"
    composer.read_plan.assert_not_awaited()


async def test_other_photo(service: AppRecognitionService, composer: AsyncMock) -> None:
    composer.read_plan.return_value = answer(is_act=False, notes=[], remarks=[])
    body = await recognize(service)
    assert body == {
        "message": "На фото не видно акта приёма-передачи",
        "remarks": [],
    }


MADE_UP = answer(
    notes=["1) в/д откос верхний зазор", "2) затирка на полу", "3) плинтуса по всей кв. зазоры"],
    remarks=[{"type_code": 600, "text": "По всей квартире: плинтуса, зазоры"}],
)


@pytest.mark.parametrize(
    "bad",
    [
        ComposerAnswer(text='{"is_act": true, "rem', seconds=1, input_tokens=1, output_tokens=1),
        ComposerError("timeout"),
        answer(notes=[]),
        answer(notes=[], remarks=[]),
        answer(is_act=False, notes=[], remarks=[]),
        MADE_UP,
    ],
)
async def test_two_readings_have_to_agree(
    service: AppRecognitionService, composer: AsyncMock, bad: ComposerAnswer | ComposerError
) -> None:
    for readings in ([bad, answer(), answer()], [answer(), bad, answer()]):
        composer.read_plan.side_effect = readings
        assert (await recognize(service))["remarks"] == ACT["remarks"]


async def test_readings_that_never_agree_are_503(
    service: AppRecognitionService, composer: AsyncMock
) -> None:
    composer.read_plan.side_effect = [MADE_UP, answer(), answer(notes=[], remarks=[])]
    with pytest.raises(HTTPException) as failure:
        await recognize(service)
    assert failure.value.status_code == 503


async def test_small_differences_do_not_need_a_third_reading(
    service: AppRecognitionService, composer: AsyncMock
) -> None:
    other = answer(notes=["1) кухня труба слив лежит на полу", "2) окно не закрываеться"])
    composer.read_plan.side_effect = [answer(), other]
    assert (await recognize(service))["message"] is None


async def test_one_photo_is_never_different_acts(
    service: AppRecognitionService, composer: AsyncMock
) -> None:
    composer.read_plan.return_value = answer(different_acts=True)
    assert (await recognize(service))["remarks"] == ACT["remarks"]


async def test_composer_failure_is_503(service: AppRecognitionService, composer: AsyncMock) -> None:
    composer.read_plan.side_effect = ComposerError("no key")
    with pytest.raises(HTTPException) as failure:
        await recognize(service)
    assert failure.value.status_code == 503


async def test_answer_has_a_time_limit(store: AsyncMock, composer: AsyncMock) -> None:
    async def slow(*_: Any) -> ComposerAnswer:
        await asyncio.sleep(5)
        return answer()

    composer.read_plan.side_effect = slow
    service = AppRecognitionService(store=store, composer=composer, answer_timeout_seconds=0.01)
    with pytest.raises(HTTPException) as failure:
        await recognize(service)
    assert failure.value.status_code == 503


async def test_unknown_type_is_left_to_a_person(
    service: AppRecognitionService, composer: AsyncMock
) -> None:
    composer.read_plan.return_value = answer(
        remarks=[
            {"type_code": 950, "text": "a"},
            {"type_code": "300", "text": "b"},
            {"type_code": 100, "text": " "},
        ]
    )
    remarks = (await recognize(service))["remarks"]
    assert [remark["type_code"] for remark in remarks] == [None, 300]


async def test_broken_file_is_refused(service: AppRecognitionService) -> None:
    with pytest.raises(HTTPException) as failure:
        await recognize(service, b"\xff\xd8\xff\xe0broken")
    assert failure.value.status_code == 400


def test_images_of_two_photos() -> None:
    images = build_act_images([sheet(), black(), sheet()])
    assert len(images) == 8
    assert "Это 2 фото" in images_text(2)
