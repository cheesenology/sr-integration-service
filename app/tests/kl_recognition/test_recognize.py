"""POST /api/v1/kl_recognition/recognize: auth, request checks and how Composer's answer
becomes the result. BI and Composer are replaced by mocks; the status is always recomputed
from the sums, never taken from the agent."""

import asyncio
import base64
import json
import threading
import time
from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

from src.config import kl_recognition_auth_config
from src.features.kl_recognition.client import KlSheetNotFoundError
from src.features.kl_recognition.composer import ComposerAnswer, ComposerError
from src.features.kl_recognition.deps import get_kl_recognition_service
from src.features.kl_recognition.schemas import KlRecognizeRequest
from src.features.kl_recognition.service import KlRecognitionService
from src.main import app

URL = "/api/v1/kl_recognition/recognize"
FLAT_GUID = "141754c1-b8cb-4f1d-8e4c-bc02a9d6c37d"
PASSWORD = "kl-secret"

ROOMS = [
    {"name": "Кухня", "type": "Кухня", "area": 11.19, "financialArea": 11.19},
    {"name": "Лоджия", "type": "Балкон", "area": 3.08, "financialArea": 1.54},
    {"name": "Гостиная", "type": "Гостиная", "area": 20.85, "financialArea": 20.85},
]
ROOMS_SUM = 33.58


def printed(room: dict[str, Any]) -> str | None:
    """`areaText` as a sheet prints the room's areas: «3.08 (1.54)», «11.19»."""
    area, financial = room.get("area"), room.get("financialArea")
    if area is None:
        return None
    return f"{area}" if financial in (None, area) else f"{area} ({financial})"


def composer_answer(**overrides: Any) -> ComposerAnswer:
    """An answer of the agent; rooms without `areaText` get the one a correct answer has."""
    body = {
        "status": "recognized",
        "rooms": ROOMS,
        "totalArea": ROOMS_SUM,
        "totalRooms": 1,
        "checks": {"sheetTotal": ROOMS_SUM},
        "doubts": [],
    } | overrides
    if isinstance(body.get("rooms"), list):
        body["rooms"] = [
            room
            if not isinstance(room, dict) or "areaText" in room
            else room | {"areaText": printed(room)}
            for room in body["rooms"]
        ]
    text = "Сверил подписи.\n```json\n" + json.dumps(body, ensure_ascii=False) + "\n```"
    return ComposerAnswer(text=text, seconds=17, input_tokens=17000, output_tokens=1500)


@pytest.fixture(autouse=True)
def credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kl_recognition_auth_config, "username", "kl")
    monkeypatch.setattr(kl_recognition_auth_config, "password", PASSWORD)


@pytest.fixture
def sheet_client() -> AsyncMock:
    client = AsyncMock()
    client.download.return_value = b"%PDF-1.7"
    return client


@pytest.fixture
def composer() -> AsyncMock:
    composer = AsyncMock()
    composer.read_plan.return_value = composer_answer()
    return composer


@pytest.fixture
async def client(sheet_client: AsyncMock, composer: AsyncMock) -> AsyncIterator[AsyncClient]:
    service = KlRecognitionService(
        sheet_client=sheet_client,
        composer=composer,
        build_images=lambda _pdf: [b"jpeg"] * 5,
        model="composer-2.5",
        prompt_template="Картинки: {IMAGES}",
        build_page_images=lambda _pdf: [b"page"] * 5,
    )
    app.dependency_overrides[get_kl_recognition_service] = lambda: service
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()


def auth(password: str | None = None) -> dict[str, str]:
    token = base64.b64encode(f"kl:{password or PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


async def recognize(client: AsyncClient, body: dict[str, Any] | None = None) -> dict[str, Any]:
    response = await client.post(
        URL, json=body or {"flat_guid": FLAT_GUID, "bi_area": ROOMS_SUM}, headers=auth()
    )
    assert response.status_code == 200, response.text
    return response.json()


async def test_requires_basic_auth(client: AsyncClient) -> None:
    assert (await client.post(URL, json={"flat_guid": FLAT_GUID})).status_code == 401
    wrong = await client.post(URL, json={"flat_guid": FLAT_GUID}, headers=auth("wrong"))
    assert wrong.status_code == 401


async def test_not_configured_credentials_mean_503(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(kl_recognition_auth_config, "password", "")
    response = await client.post(URL, json={"flat_guid": FLAT_GUID}, headers=auth())
    assert response.status_code == 503


@pytest.mark.parametrize("body", [{}, {"flat_guid": FLAT_GUID, "pdf_url": "https://a.kz/kl.pdf"}])
async def test_needs_exactly_one_source(client: AsyncClient, body: dict[str, Any]) -> None:
    assert (await client.post(URL, json=body, headers=auth())).status_code == 422


async def test_recognized_when_sum_matches_sheet_and_bi(
    client: AsyncClient, composer: AsyncMock
) -> None:
    result = await recognize(client)

    assert result["status"] == "recognized"
    assert result["rooms"][1] == {
        "name": "Лоджия",
        "area": 3.08,
        "financial_area": 1.54,
        "area_text": "3.08 (1.54)",
        "room_type": "Балкон",
        "room_id": 20,
        "system_name": "Балкон",
        "merged_from": [],
        "neighbors": {"left": [], "right": [], "up": [], "down": []},
    }
    assert result["problems"] == []
    assert result["checks"] == {
        "rooms_sum": ROOMS_SUM,
        "sheet_total": ROOMS_SUM,
        "sheet_ok": True,
        "bi_area": ROOMS_SUM,
        "bi_ok": True,
    }
    assert result["total_rooms"] == 1
    assert result["meta"]["seconds"] == 17
    prompt, images = composer.read_plan.await_args.args
    # the developer's area is never shown to the agent: it would fit numbers to it
    assert prompt.startswith("Картинки: к сообщению приложены")
    assert str(ROOMS_SUM) not in prompt
    assert "вырезанный со стр. 2" in prompt
    assert len(images) == 5


async def test_not_recognized_when_sum_differs_from_bi(client: AsyncClient) -> None:
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": 35.0})
    assert result["status"] == "not_recognized"
    assert result["checks"]["bi_ok"] is False
    # half-read rooms are not handed over: the planirovka is entered by hand
    assert result["rooms"]  # прочитанное отдаём: оператор сверяет его с листом


async def test_agent_verdict_is_not_trusted(client: AsyncClient, composer: AsyncMock) -> None:
    # The agent claims "auto" with a sheet total its own rooms do not add up to.
    composer.read_plan.return_value = composer_answer(checks={"sheetTotal": 40.0})
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert result["checks"]["sheet_ok"] is False


async def test_unnamed_room_is_not_recognized(client: AsyncClient, composer: AsyncMock) -> None:
    rooms = [*ROOMS[:2], {"name": "Не определено", "area": 20.85, "financialArea": 20.85}]
    composer.read_plan.return_value = composer_answer(rooms=rooms)
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert "без названия" in result["reason"]


async def test_room_of_unknown_type_is_not_recognized(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # The sums match, but «Сауна» has no room in the system.
    rooms = [*ROOMS[:2], {"name": "Сауна", "type": "Другое", "area": 20.85, "financialArea": 20.85}]
    composer.read_plan.return_value = composer_answer(rooms=rooms)
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert "не определён тип или полная площадь помещения: Сауна" in result["reason"]
    assert result["rooms"]  # прочитанное отдаём: оператор сверяет его с листом


async def test_free_layout_is_not_recognised(client: AsyncClient, composer: AsyncMock) -> None:
    answer = {"freeLayout": True, "freeLayoutReason": "спальня за пунктиром", "rooms": []}
    composer.read_plan.return_value = ComposerAnswer(
        text=json.dumps(answer, ensure_ascii=False), seconds=9, input_tokens=17000, output_tokens=60
    )
    result = await recognize(client)
    assert result["status"] == "free_layout"
    assert result["reason"] == "свободная планировка: спальня за пунктиром"
    assert result["rooms"] == []


async def test_storage_behind_a_dashed_line_is_merged_without_changing_the_sum(
    client: AsyncClient, composer: AsyncMock
) -> None:
    pantry = {
        "name": "Кладовая",
        "type": "Кладовая",
        "area": 3.16,
        "financialArea": 3.16,
        "openTo": {"name": "Кухня", "area": 11.19},
    }
    composer.read_plan.return_value = composer_answer(
        rooms=[*ROOMS, pantry], checks={"sheetTotal": ROOMS_SUM + 3.16}
    )
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": ROOMS_SUM + 3.16})
    assert result["status"] == "recognized"
    kitchen = result["rooms"][0]
    assert (kitchen["area"], kitchen["system_name"]) == (14.35, "Кухня")
    assert [part["name"] for part in kitchen["merged_from"]] == ["Кухня", "Кладовая"]
    assert len(result["rooms"]) == 3


WARDROBE_ROOMS = [
    *ROOMS,
    {"name": "Спальня", "type": "Спальня", "area": 14.21, "financialArea": 14.21},
    {"name": "Гард.", "type": "Гардеробная", "area": 2.11, "financialArea": 2.11, "openTo": None},
]
WARDROBE_SUM = round(ROOMS_SUM + 14.21 + 2.11, 2)


def recheck_answer(open_to: dict | None) -> ComposerAnswer:
    body = {"storages": [{"name": "Гард.", "area": 2.11, "openTo": open_to}]}
    return ComposerAnswer(
        text=json.dumps(body, ensure_ascii=False), seconds=8, input_tokens=17500, output_tokens=90
    )


async def test_wardrobe_missed_in_the_first_answer_is_asked_again_and_merged(
    client: AsyncClient, composer: AsyncMock
) -> None:
    composer.read_plan.side_effect = [
        composer_answer(rooms=WARDROBE_ROOMS, checks={"sheetTotal": WARDROBE_SUM}),
        recheck_answer({"name": "Спальня", "area": 14.21}),
    ]
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": WARDROBE_SUM})

    assert composer.read_plan.await_count == 2
    second_prompt = composer.read_plan.await_args_list[1].args[0]
    assert "- Гард. 2.11" in second_prompt
    assert result["status"] == "recognized"
    bedroom = next(r for r in result["rooms"] if r["room_type"] == "Спальня")
    assert bedroom["area"] == 16.32
    assert [p["name"] for p in bedroom["merged_from"]] == ["Спальня", "Гард."]
    assert result["meta"]["seconds"] == 17 + 8


async def test_wardrobe_stays_separate_when_the_second_look_finds_a_wall(
    client: AsyncClient, composer: AsyncMock
) -> None:
    composer.read_plan.side_effect = [
        composer_answer(rooms=WARDROBE_ROOMS, checks={"sheetTotal": WARDROBE_SUM}),
        recheck_answer(None),
    ]
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": WARDROBE_SUM})
    assert result["status"] == "recognized"
    assert any(r["system_name"] == "Гардеробная" and r["area"] == 2.11 for r in result["rooms"])


async def test_no_second_look_when_every_wardrobe_is_tied_to_a_room(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        *WARDROBE_ROOMS[:-1],
        {**WARDROBE_ROOMS[-1], "openTo": {"name": "Спальня", "area": 14.21}},
    ]
    composer.read_plan.return_value = composer_answer(
        rooms=rooms, checks={"sheetTotal": WARDROBE_SUM}
    )
    await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": WARDROBE_SUM})
    assert composer.read_plan.await_count == 1


async def test_whole_page_is_read_when_the_cut_plan_misses_rooms(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # The cut held only part of the plan: its rooms are far below the sheet total.
    composer.read_plan.side_effect = [
        composer_answer(rooms=ROOMS[:1], checks={"sheetTotal": ROOMS_SUM}),
        composer_answer(),
    ]
    result = await recognize(client)

    assert result["status"] == "recognized"
    first, second = (call.args for call in composer.read_plan.await_args_list)
    assert first[1] == [b"jpeg"] * 5 and "вырезанный со стр. 2" in first[0]
    assert second[1] == [b"page"] * 5 and "стр. 2 квартирного листа целиком" in second[0]
    assert result["meta"]["seconds"] == 17 * 2


async def test_whole_page_is_read_when_no_plan_is_found_on_the_cut(
    client: AsyncClient, composer: AsyncMock
) -> None:
    composer.read_plan.side_effect = [
        composer_answer(rooms=[], reason="нет плана на стр. 2", checks={}, totalArea=None),
        composer_answer(),
    ]
    result = await recognize(client)
    assert result["status"] == "recognized"
    assert composer.read_plan.await_count == 2


async def test_small_misprint_on_the_sheet_does_not_trigger_the_whole_page(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # 0.10 off the sheet total is a misprint on the sheet, not a bad cut.
    composer.read_plan.return_value = composer_answer(checks={"sheetTotal": ROOMS_SUM + 0.1})
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert composer.read_plan.await_count == 1


async def test_whole_page_failure_keeps_both_reasons(
    client: AsyncClient, composer: AsyncMock
) -> None:
    composer.read_plan.return_value = composer_answer(
        rooms=ROOMS[:1], checks={"sheetTotal": ROOMS_SUM}
    )
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert "по вырезке плана: сумма комнат" in result["reason"]
    assert composer.read_plan.await_count == 2


async def test_terrace_is_a_room_terrace_in_the_sum(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # Darmen 2: a terrace 5,19 (1,56) and a loggia 2,84 (1,42). The terrace is a room of the
    # sheet «Терраса» (myspace keeps it out of the planirovka), the loggia is a «Балкон».
    terrace = {"name": "Терраса", "type": "Балкон", "area": 5.19, "financialArea": 1.56}
    total = round(ROOMS_SUM + 1.56, 2)
    composer.read_plan.return_value = composer_answer(
        rooms=[*ROOMS, terrace], checks={"sheetTotal": total}
    )
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": total})

    assert result["status"] == "recognized"
    assert result["checks"]["rooms_sum"] == total
    assert [r["name"] for r in result["rooms"]] == ["Кухня", "Лоджия", "Гостиная", "Терраса"]
    assert next(r for r in result["rooms"] if r["name"] == "Лоджия")["system_name"] == "Балкон"
    terrace_room = result["rooms"][-1]
    assert (terrace_room["room_id"], terrace_room["system_name"]) == (58, "Терраса")
    assert (terrace_room["area"], terrace_room["financial_area"]) == (5.19, 1.56)
    assert "terraces" not in result


async def test_terrace_stays_on_an_unrecognised_sheet(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # Family Nest E, кв. 1: a room read 0,05 off fails the sum; the terrace 7,09 (2,13) still
    # comes back with the rooms — without it they look 2,13 short of 1С.
    terrace = {"name": "Терраса", "type": "Балкон", "area": 7.09, "financialArea": 2.13}
    total = round(ROOMS_SUM + 2.13 - 0.05, 2)
    composer.read_plan.return_value = composer_answer(
        rooms=[*ROOMS, terrace], checks={"sheetTotal": total}
    )
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": total})

    assert result["status"] == "not_recognized"
    terrace_room = result["rooms"][-1]
    assert (terrace_room["name"], terrace_room["room_id"]) == ("Терраса", 58)
    assert terrace_room["financial_area"] == 2.13


async def test_balcony_with_one_printed_area_gets_the_full_area(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # Sanat: only the reduced area 0,99 is printed; operators enter 0,99 / 0,3 = 3,30.
    balcony = {"name": "Балкон", "type": "Балкон", "area": 0.99, "financialArea": 0.99}
    total = round(ROOMS[0]["area"] + ROOMS[2]["area"] + 0.99, 2)
    composer.read_plan.return_value = composer_answer(
        rooms=[ROOMS[0], ROOMS[2], balcony], checks={"sheetTotal": total}
    )
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": total})
    assert result["status"] == "recognized"
    room = next(r for r in result["rooms"] if r["name"] == "Балкон")
    assert (room["area"], room["financial_area"]) == (3.3, 0.99)


async def test_loggia_with_one_printed_area_is_not_recognized(
    client: AsyncClient, composer: AsyncMock
) -> None:
    loggia = {"name": "Лоджия", "type": "Балкон", "area": 1.54, "financialArea": 1.54}
    composer.read_plan.return_value = composer_answer(rooms=[ROOMS[0], loggia, ROOMS[2]])
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert "Лоджия" in result["reason"]


@pytest.mark.parametrize(("total", "status"), [(46.58, "recognized"), (46.57, "not_recognized")])
async def test_sum_at_the_tolerance_is_recognized(
    client: AsyncClient, composer: AsyncMock, total: float, status: str
) -> None:
    # Bayterak, кв. 54 и 60: 46,61 против 46,58 в дробных числах чуть больше 0,03
    living = {"name": "Гостиная", "type": "Гостиная", "area": 33.88, "financialArea": 33.88}
    rooms = [*ROOMS[:2], living]
    composer.read_plan.return_value = composer_answer(rooms=rooms, checks={"sheetTotal": total})
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": total})
    assert result["status"] == status


async def test_type_outside_the_list_is_reported(client: AsyncClient, composer: AsyncMock) -> None:
    rooms = [*ROOMS[:2], {"name": "Гостиная", "type": "Зал", "area": 20.85, "financialArea": 20.85}]
    composer.read_plan.return_value = composer_answer(rooms=rooms)
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert "тип «Зал» у «Гостиная» не из списка" in result["doubts"]


async def test_room_layout_comes_with_system_rooms(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        ROOMS[0]
        | {
            "neighbors": {
                "left": [{"name": "Гостиная", "area": 20.85}],
                "down": [{"name": "Лоджия", "area": 3.08}],
            },
        },
        ROOMS[1],
        ROOMS[2] | {"neighbors": {"right": [{"name": "Кухня", "area": 11.19}]}},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms)
    response = await client.post(
        URL, json={"flat_guid": FLAT_GUID, "bi_area": ROOMS_SUM}, headers=auth()
    )
    data = response.json()
    assert data["status"] == "recognized"
    kitchen = next(room for room in data["rooms"] if room["name"] == "Кухня")
    assert kitchen["neighbors"]["left"] == [{"name": "Гостиная", "area": 20.85, "room_id": 1}]
    assert kitchen["neighbors"]["down"] == [{"name": "Лоджия", "area": 3.08, "room_id": 20}]
    assert kitchen["neighbors"]["up"] == []
    loggia = next(room for room in data["rooms"] if room["name"] == "Лоджия")
    assert loggia["neighbors"] == {"left": [], "right": [], "up": [], "down": []}


async def test_neighbours_follow_merged_rooms(client: AsyncClient, composer: AsyncMock) -> None:
    storage = {
        "name": "Кладовая",
        "type": "Кладовая",
        "area": 3.16,
        "financialArea": 3.16,
        "openTo": {"name": "Кухня", "area": 11.19},
        "neighbors": {
            "up": [{"name": "Гостиная", "area": 20.85}],
            "left": [{"name": "Кухня", "area": 11.19}],
        },
    }
    rooms = [
        ROOMS[0] | {"neighbors": {"right": [{"name": "Кладовая", "area": 3.16}]}},
        ROOMS[1] | {"neighbors": {"up": [{"name": "Кладовая", "area": 3.16}]}},
        ROOMS[2],
        storage,
    ]
    total = round(ROOMS_SUM + 3.16, 2)
    composer.read_plan.return_value = composer_answer(
        rooms=rooms, totalArea=total, checks={"sheetTotal": total}
    )
    response = await client.post(
        URL, json={"flat_guid": FLAT_GUID, "bi_area": total}, headers=auth()
    )
    data = response.json()
    assert data["status"] == "recognized"
    kitchen = next(room for room in data["rooms"] if room["name"] == "Кухня")
    # the storeroom became part of the kitchen: no reference to itself, its neighbours stay
    assert kitchen["neighbors"]["right"] == []
    assert kitchen["neighbors"]["left"] == []
    assert kitchen["neighbors"]["up"] == [{"name": "Гостиная", "area": 20.85, "room_id": 1}]
    loggia = next(room for room in data["rooms"] if room["name"] == "Лоджия")
    assert loggia["neighbors"]["up"] == [{"name": "Кухня", "area": 14.35, "room_id": 2}]


@pytest.mark.parametrize(
    "layout",
    [
        {"neighbors": "слева кухня"},
        {"neighbors": {"left": "Кухня", "up": [{"name": "Кладовка"}, "Спальня"]}},
        {"neighbors": {"left": [{"name": "Несуществующая", "area": 99.99}]}},
    ],
)
async def test_bad_layout_does_not_fail_the_sheet(
    client: AsyncClient, composer: AsyncMock, layout: dict[str, Any]
) -> None:
    composer.read_plan.return_value = composer_answer(rooms=[ROOMS[0] | layout, *ROOMS[1:]])
    response = await client.post(
        URL, json={"flat_guid": FLAT_GUID, "bi_area": ROOMS_SUM}, headers=auth()
    )
    data = response.json()
    assert data["status"] == "recognized"
    kitchen = next(room for room in data["rooms"] if room["name"] == "Кухня")
    assert kitchen["neighbors"] == {"left": [], "right": [], "up": [], "down": []}


async def test_not_recognized_when_bi_has_no_kl(
    client: AsyncClient, sheet_client: AsyncMock, composer: AsyncMock
) -> None:
    sheet_client.download.side_effect = KlSheetNotFoundError("BI не отдал КЛ (HTTP 500)")
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert result["reason"] == "BI не отдал КЛ (HTTP 500)"
    assert result["rooms"] == []
    composer.read_plan.assert_not_awaited()


async def test_not_recognized_when_composer_fails(client: AsyncClient, composer: AsyncMock) -> None:
    composer.read_plan.side_effect = ComposerError("Composer не уложился в 300 с")
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert result["reason"] == "Composer не уложился в 300 с"


async def test_not_recognized_when_answer_has_no_json(
    client: AsyncClient, composer: AsyncMock
) -> None:
    composer.read_plan.return_value = ComposerAnswer(
        text="План не виден", seconds=5, input_tokens=None, output_tokens=None
    )
    result = await recognize(client)
    assert result["status"] == "not_recognized"
    assert result["reason"] == "ответ агента без JSON"


async def test_plan_images_are_built_two_at_a_time(composer: AsyncMock) -> None:
    # A burst of requests used to crop every page at once and run out of memory.
    running = peak = 0
    lock = threading.Lock()

    def slow_build(_pdf: bytes) -> list[bytes]:
        nonlocal running, peak
        with lock:
            running += 1
            peak = max(peak, running)
        time.sleep(0.05)
        with lock:
            running -= 1
        return [b"jpeg"] * 5

    sheet_client = AsyncMock()
    sheet_client.download.return_value = b"%PDF-1.7"
    service = KlRecognitionService(
        sheet_client=sheet_client,
        composer=composer,
        build_images=slow_build,
        model="composer-2.5",
        prompt_template="{BI_AREA}",
    )
    request = KlRecognizeRequest(flat_guid=FLAT_GUID, bi_area=ROOMS_SUM)
    results = await asyncio.gather(*(service.recognize(request) for _ in range(10)))

    assert all(result.status == "recognized" for result in results)
    assert peak == 2


def kitchen_rooms(kitchen: dict[str, Any], *others: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"type": "Кухня", "financialArea": kitchen["area"], **kitchen}, *others]


LIVING = {"name": "Гостиная", "type": "Гостиная", "area": 15.26, "financialArea": 15.26}


async def recognize_rooms(
    client: AsyncClient, composer: AsyncMock, rooms: list[dict[str, Any]]
) -> dict[str, Any]:
    total = round(sum(room["financialArea"] for room in rooms), 2)
    composer.read_plan.return_value = composer_answer(rooms=rooms, checks={"sheetTotal": total})
    return await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": total})


async def test_kitchen_niche_is_a_studio_with_areas_kept_apart(
    client: AsyncClient, composer: AsyncMock
) -> None:
    niche = {"name": "Кухня-ниша", "area": 7.93}
    result = await recognize_rooms(client, composer, kitchen_rooms(niche, LIVING))
    assert result["is_kitchen_studio"] is True
    assert [room["area"] for room in result["rooms"]] == [7.93, 15.26]


async def test_plain_kitchen_seen_as_open_is_a_doubt_not_a_studio(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # кв. 237: на листе сплошная стена, а модель отметила кухню открытой
    open_to = {"name": "Гостиная", "area": 15.26}
    kitchen = {"name": "Кухня", "area": 6.29}
    opened = await recognize_rooms(
        client, composer, kitchen_rooms({**kitchen, "openTo": open_to}, LIVING)
    )
    assert opened["status"] == "recognized"
    assert opened["is_kitchen_studio"] is False
    assert any("открыта в гостиную" in doubt for doubt in opened["doubts"])
    walled = await recognize_rooms(
        client, composer, kitchen_rooms({**kitchen, "openTo": None}, LIVING)
    )
    assert walled["is_kitchen_studio"] is False
    assert not any("открыта в гостиную" in doubt for doubt in walled["doubts"])


async def test_labelled_niche_does_not_need_a_doubt(
    client: AsyncClient, composer: AsyncMock
) -> None:
    open_to = {"name": "Гостиная", "area": 15.26}
    niche = {"name": "Кухня-ниша", "area": 6.59, "openTo": open_to}
    result = await recognize_rooms(client, composer, kitchen_rooms(niche, LIVING))
    assert result["is_kitchen_studio"] is True
    assert not any("открыта в гостиную" in doubt for doubt in result["doubts"])


async def test_wardrobe_niche_does_not_make_a_studio(
    client: AsyncClient, composer: AsyncMock
) -> None:
    niche = {
        "name": "Ниша для шкафов",
        "type": "Гардеробная",
        "area": 1.73,
        "financialArea": 1.73,
    }
    rooms = kitchen_rooms({"name": "Кухня", "area": 10.65}, LIVING, niche)
    assert (await recognize_rooms(client, composer, rooms))["is_kitchen_studio"] is False


@pytest.mark.parametrize("name", ["Кухня", "Кухня-ниша"])
async def test_kitchen_without_living_room_is_noted_and_not_a_studio(
    client: AsyncClient, composer: AsyncMock, name: str
) -> None:
    # The flag would let such a plan through the check in myspace, so it must stay off.
    result = await recognize_rooms(client, composer, kitchen_rooms({"name": name, "area": 18.7}))
    assert result["is_kitchen_studio"] is False
    assert any("гостиной на листе нет" in doubt for doubt in result["doubts"])


# Случаи SHABYT 1 (бой, 04.11.2026): лист и ответ модели как на самом деле.
def shabyt_room(name: str, area: float, kind: str | None = None) -> dict[str, Any]:
    return {"name": name, "type": kind or name, "area": area, "financialArea": area}


SHABYT_291 = [
    shabyt_room("Гостиная", 15.39, "Гостinая"),
    shabyt_room("Кухня-ниша", 6.59, "Кухня"),
    shabyt_room("Прихожая", 8.66),
    shabyt_room("Ванная", 4.41),
    shabyt_room("Спальня", 14.49),
    {"name": "Лоджия", "type": "Балкон", "area": 3.02, "financialArea": 1.51},
]


@pytest.mark.parametrize("name", ["Гостиная", "Гостinая"])
async def test_living_room_with_latin_letters_in_the_type_is_recognized(
    client: AsyncClient, composer: AsyncMock, name: str
) -> None:
    # кв. 291: тип «Гостinая» не понят — «гостиной нет» и совет делить кухню
    rooms = [{**SHABYT_291[0], "name": name}, *SHABYT_291[1:]]
    composer.read_plan.return_value = composer_answer(rooms=rooms, checks={"sheetTotal": 51.05})
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": 51.05})
    assert result["status"] == "recognized"
    assert result["is_kitchen_studio"] is True
    assert {r["room_type"] for r in result["rooms"]} >= {"Гостиная", "Кухня"}
    assert not any("гостиной на листе нет" in d or "не из списка" in d for d in result["doubts"])


async def test_sheet_without_a_niche_label_keeps_what_was_read(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # кв. 11: на листе нет «Кухня-ниша 6», сумма меньше ровно на 6,00
    rooms = [
        shabyt_room("Гостиная", 12.85),
        shabyt_room("Спальня", 12.47),
        shabyt_room("Спальня", 19.04),
        shabyt_room("Прихожая", 12.39),
        shabyt_room("Ванная", 4.7),
        {"name": "Лоджия", "type": "Балкон", "area": 2.88, "financialArea": 1.44},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms, checks={"sheetTotal": 68.89})
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": 68.89})
    assert result["status"] == "not_recognized"
    assert result["checks"]["rooms_sum"] == 62.89
    assert "Гостиная" in {r["room_type"] for r in result["rooms"]}


async def test_niche_with_a_label_is_two_rooms_and_a_studio(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # кв. 16: тот же план, что у кв. 11, но подпись есть
    rooms = [
        shabyt_room("Гостиная", 12.85),
        shabyt_room("Кухня-ниша", 6.0, "Кухня"),
        shabyt_room("Спальня", 12.47),
        shabyt_room("Спальня", 19.04),
        shabyt_room("Прихожая", 12.39),
        shabyt_room("Ванная", 4.7),
        {"name": "Лоджия", "type": "Балкон", "area": 2.88, "financialArea": 1.44},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms, checks={"sheetTotal": 68.89})
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": 68.89})
    assert result["status"] == "recognized"
    assert result["is_kitchen_studio"] is True
    assert len([r for r in result["rooms"] if r["room_type"] in ("Гостиная", "Кухня")]) == 2


async def test_kitchen_without_living_room_note_does_not_insist_on_splitting(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # кв. 115: «Спальня 21,16» с диваном, кухня со стенами — делить нечего
    rooms = [
        shabyt_room("Спальня", 21.16),
        shabyt_room("Кухня", 15.83),
        shabyt_room("Ванная", 4.22),
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms, checks={"sheetTotal": 41.21})
    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": 41.21})
    doubt = next(d for d in result["doubts"] if "гостиной на листе нет" in d)
    assert "какая комната" in doubt


# --- An area must be printed: a number fitted to the total is not a result (SHABYT 1, кв. 140) ---

LOGGIA_WITHOUT_AREAS = [
    {"name": "Кухня", "type": 3, "areaText": "11,19", "area": 11.19, "financialArea": 11.19},
    {"name": "Гостиная", "type": 1, "areaText": "20,85", "area": 20.85, "financialArea": 20.85},
]


async def test_room_without_a_printed_area_is_kept_empty_and_not_recognized(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        *LOGGIA_WITHOUT_AREAS,
        {"name": "Лоджия", "type": 12, "areaText": None, "area": None, "financialArea": None},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms, sheetTotal=ROOMS_SUM)

    result = await recognize(client)

    assert result["status"] == "not_recognized"
    loggia = next(room for room in result["rooms"] if room["name"] == "Лоджия")
    assert loggia["area"] is None and loggia["financial_area"] is None
    assert result["problems"] == [
        {
            "code": "area_not_printed",
            "room": "Лоджия",
            "area": None,
            "text": "у «Лоджия» на листе не найдена площадь: введите её по листу",
        }
    ]
    assert result["reason"].startswith("у «Лоджия» на листе не найдена площадь")


async def test_area_fitted_to_the_total_without_a_quote_is_a_problem(
    client: AsyncClient, composer: AsyncMock
) -> None:
    # The sums match, but the loggia's numbers are not on the sheet: the agent computed them.
    rooms = [
        *LOGGIA_WITHOUT_AREAS,
        {"name": "Лоджия", "type": 12, "areaText": None, "area": 3.08, "financialArea": 1.54},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms)

    result = await recognize(client)

    assert result["status"] == "not_recognized"
    assert result["checks"]["sheet_ok"] is True and result["checks"]["bi_ok"] is True
    [problem] = result["problems"]
    assert problem["code"] == "area_without_quote"
    assert "похоже на подгонку" in problem["text"]


async def test_area_that_differs_from_its_quote_is_a_problem(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        *LOGGIA_WITHOUT_AREAS,
        {"name": "Лоджия", "type": 12, "areaText": "3,01", "area": 3.08, "financialArea": 1.54},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms)

    result = await recognize(client)

    assert result["status"] == "not_recognized"
    [problem] = result["problems"]
    assert problem["code"] == "area_not_in_quote"
    assert "напечатано «3,01»" in problem["text"]


@pytest.mark.parametrize(
    "quote", ["3,08 (1,54)", "3.08 м2 / 1.54 м²", "3,08х0,5=1,54", "3.08m2 (1.54 M2)"]
)
async def test_quotes_are_read_in_the_ways_sheets_print_them(
    client: AsyncClient, composer: AsyncMock, quote: str
) -> None:
    rooms = [
        *LOGGIA_WITHOUT_AREAS,
        {"name": "Лоджия", "type": 12, "areaText": quote, "area": 3.08, "financialArea": 1.54},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms)

    result = await recognize(client)

    assert result["status"] == "recognized", result["problems"]


async def test_room_type_comes_as_its_number_and_names_lose_latin_letters(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        {"name": "Кухня", "type": "3", "area": 11.19, "financialArea": 11.19},
        {"name": "Лоджия", "type": 12, "area": 3.08, "financialArea": 1.54},
        {"name": "Мастер spальня", "type": 2, "area": 20.85, "financialArea": 20.85},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms)

    result = await recognize(client)

    assert result["status"] == "recognized"
    assert [room["system_name"] for room in result["rooms"]] == ["Кухня", "Балкон", "Спальня"]
    assert result["rooms"][2]["name"] == "Мастер спальня"


async def test_whole_page_is_not_read_when_the_gap_is_a_room_without_an_area(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        *LOGGIA_WITHOUT_AREAS,
        {"name": "Лоджия", "type": 12, "areaText": None, "area": None, "financialArea": None},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms, sheetTotal=40.0)

    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": 40.0})

    assert result["status"] == "not_recognized"
    assert composer.read_plan.await_count == 1


def test_m2_in_a_quote_is_not_a_number() -> None:
    from src.features.kl_recognition.result import quote_numbers

    assert quote_numbers("15.35m2") == [15.35]
    assert quote_numbers("15,35 м²") == [15.35]


async def test_terrace_without_an_area_is_never_a_room(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        *ROOMS,
        {"name": "Терраса", "type": 12, "areaText": None, "area": None, "financialArea": None},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms)

    result = await recognize(client)

    assert result["status"] == "recognized"
    assert all(room["name"] != "Терраса" for room in result["rooms"])
    assert result["problems"] == []
    assert "у «Терраса» на листе нет площади" in result["doubts"]


async def test_unlabelled_zone_without_an_area_is_dropped_when_the_sum_matches(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        *ROOMS,
        {
            "name": "Не определено",
            "type": 13,
            "areaText": None,
            "area": None,
            "financialArea": None,
        },
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms)

    result = await recognize(client)

    assert result["status"] == "recognized"
    assert result["problems"] == []
    assert all(room["name"] != "Не определено" for room in result["rooms"])


async def test_unlabelled_zone_without_an_area_stays_when_the_sum_is_short(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        *ROOMS,
        {
            "name": "Не определено",
            "type": 13,
            "areaText": None,
            "area": None,
            "financialArea": None,
        },
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms, sheetTotal=40.0)

    result = await recognize(client, {"flat_guid": FLAT_GUID, "bi_area": 40.0})

    assert result["status"] == "not_recognized"
    assert [problem["code"] for problem in result["problems"]] == ["area_not_printed"]


@pytest.mark.parametrize(("name", "kind"), [("Стир. Суш.", 11), ("Гард.", 9), ("Стир. маш.", 13)])
async def test_labelled_zone_without_an_area_is_dropped_when_the_sum_matches(
    client: AsyncClient, composer: AsyncMock, name: str, kind: int
) -> None:
    rooms = [
        *ROOMS,
        {"name": name, "type": kind, "areaText": None, "area": None, "financialArea": None},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms)

    result = await recognize(client)

    assert result["status"] == "recognized"
    assert result["problems"] == []
    assert any(name in doubt for doubt in result["doubts"])


async def test_loggia_without_an_area_stays_a_problem_even_when_the_sum_matches(
    client: AsyncClient, composer: AsyncMock
) -> None:
    rooms = [
        *ROOMS,
        {"name": "Лоджия", "type": 12, "areaText": None, "area": None, "financialArea": None},
    ]
    composer.read_plan.return_value = composer_answer(rooms=rooms)

    result = await recognize(client)

    assert result["status"] == "not_recognized"
    assert [problem["room"] for problem in result["problems"]] == ["Лоджия"]
