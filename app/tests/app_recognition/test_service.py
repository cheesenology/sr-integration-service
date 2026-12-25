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

from src.config import minio_config
from src.features.app_recognition import journal
from src.features.app_recognition.flat_check import Flat
from src.features.app_recognition.images import build_act_images, images_text
from src.features.app_recognition.journal import RecognitionJournal
from src.features.app_recognition.repo import AppRecognitionRepository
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
    return new_service(store, composer, answer_timeout_seconds=5)


def new_service(
    store: AsyncMock, composer: AsyncMock, *, answer_timeout_seconds: float
) -> AppRecognitionService:
    return AppRecognitionService(
        store=store,
        composer=composer,
        journal=RecognitionJournal(store),
        answer_timeout_seconds=answer_timeout_seconds,
    )


@pytest.fixture(autouse=True)
def storage(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    put_object = AsyncMock()
    monkeypatch.setattr(journal, "put_object", put_object)
    monkeypatch.setattr(minio_config, "endpoint", "https://s3.test")
    monkeypatch.setattr(minio_config, "access_key", "key")
    monkeypatch.setattr(minio_config, "secret_key", "secret")
    return put_object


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
    service = new_service(store, composer, answer_timeout_seconds=0.01)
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


def journal_row(store: AsyncMock) -> dict[str, Any]:
    store.log_insert.assert_awaited_once()
    return store.log_insert.await_args.args[0]


async def test_journal_row(
    service: AppRecognitionService, store: AsyncMock, composer: AsyncMock, storage: AsyncMock
) -> None:
    composer.read_plan.return_value = answer(flat="185")
    body = await recognize(service)
    row = journal_row(store)
    assert row["status"] == "RECOGNIZED"
    assert row["flat_guid"] == str(FLAT_GUID)
    assert row["flat_check"] == "OTHER"
    assert (row["entrance"], row["floor"], row["flat_num"]) == ("6", "3", "185")
    assert (row["message"], row["remarks"]) == (body["message"], body["remarks"])
    assert [reading["seconds"] for reading in row["readings"]] == [20, 20]
    assert row["photos_cnt"] == 1
    assert "/documents/" in row["photos"][0]
    assert row["photos"][0].endswith("_1.jpg")
    assert storage.await_args.kwargs["key"].startswith("documents/")


async def test_journal_row_of_a_failure(
    service: AppRecognitionService, store: AsyncMock, composer: AsyncMock
) -> None:
    composer.read_plan.side_effect = ComposerError("no key")
    with pytest.raises(HTTPException):
        await recognize(service)
    row = journal_row(store)
    assert row["status"] == "ERROR"
    assert row["error_text"] == "BadReadingError: прочтения не сошлись"
    assert row["readings"] == [{"error": "ComposerError: no key"}] * 3


async def test_recognition_survives_the_journal(
    service: AppRecognitionService, store: AsyncMock, storage: AsyncMock
) -> None:
    storage.side_effect = OSError("storage is down")
    assert (await recognize(service))["remarks"] == ACT["remarks"]
    assert (journal_row(store)["photos_cnt"], journal_row(store)["photos"]) == (1, [])

    store.log_insert.side_effect = RuntimeError("no table")
    assert (await recognize(service))["remarks"] == ACT["remarks"]


async def test_hung_storage_does_not_cost_the_row(
    service: AppRecognitionService,
    store: AsyncMock,
    storage: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def hang(**_: Any) -> None:
        await asyncio.sleep(5)

    storage.side_effect = hang
    monkeypatch.setattr(journal, "PHOTOS_SECONDS", 0.01)
    await recognize(service)
    assert journal_row(store)["photos"] == []


async def test_zero_characters_do_not_reach_postgresql(monkeypatch: pytest.MonkeyPatch) -> None:
    call_sp = AsyncMock()
    monkeypatch.setattr(AppRecognitionRepository, "call_sp", call_sp)
    # The answer of Composer is JSON itself: its escaped zero stays, only a real one goes.
    raw = json.dumps({"text": "a\x00b"})
    await AppRecognitionRepository(AsyncMock()).log_insert(
        {"message": "a\x00b", "readings": [{"text": raw, "seconds": 20}]}
    )
    assert json.loads(call_sp.await_args.args[1]) == {
        "message": "ab",
        "readings": [{"text": raw, "seconds": 20}],
    }
