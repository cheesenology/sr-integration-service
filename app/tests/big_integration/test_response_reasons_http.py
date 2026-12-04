"""Status, ``reason`` and the log line, end to end, for each kind of BIG response.

``test_error_reasons.py`` checks the classification itself; these check that every route answers
with it and keeps its envelope, and that a refused event leaves a trace without personal data.
"""

from collections.abc import Iterator

import pytest
from asyncpg.exceptions import InvalidTextRepresentationError, RaiseError, UniqueViolationError
from httpx import AsyncClient
from loguru import logger

from tests.big_integration.fakes import FLAT, FakeConnection, _auth, _error, _url


@pytest.fixture
def log_lines() -> Iterator[list[str]]:
    lines: list[str] = []
    sink = logger.add(lines.append, format="{level} {message}", level="DEBUG")
    yield lines
    logger.remove(sink)


async def test_refused_event_is_400_and_logged_with_its_fields(
    client: AsyncClient, db: FakeConnection, log_lines: list[str]
) -> None:
    db.responses = {
        "rest.ddu__request_event_v3": RaiseError("{Данная заявка в статусе отказано [ДДУ]}")
    }
    body = {
        "client_request_id": 3550188,
        "placementUUID": FLAT,
        "status": "PAYMENT_DONE",
        "request_type": "IPOTEKA",
    }

    response = await client.post(_url("request-event-v3"), json=body, headers=_auth())

    assert response.status_code == 400
    assert response.json() == _error("Данная заявка в статусе отказано [ДДУ]", "REQUEST_CANCELLED")
    logged = "".join(log_lines)
    assert "INFO BIG request-event-v3: 400 REQUEST_CANCELLED, state P0001" in logged
    assert "'client_request_id': '3550188'" in logged
    assert "'status': 'PAYMENT_DONE'" in logged


async def test_failed_event_is_500_and_logged_as_an_error(
    client: AsyncClient, db: FakeConnection, log_lines: list[str]
) -> None:
    db.responses = {
        "rest.ddu__request_event_v3": RaiseError("{Система не смогла определить склад}")
    }

    response = await client.post(_url("request-event-v3"), json={}, headers=_auth())

    assert response.status_code == 500
    assert response.json()["error"]["reason"] == "INTERNAL_ERROR"
    assert "ERROR BIG request-event-v3: 500 INTERNAL_ERROR" in "".join(log_lines)


async def test_create_racing_on_a_flat_is_retried_and_keeps_personal_data_out_of_the_log(
    client: AsyncClient, db: FakeConnection, log_lines: list[str]
) -> None:
    error = UniqueViolationError(
        'duplicate key value violates unique constraint "crm_deal_tab_idx1"'
    )
    error.constraint_name = "crm_deal_tab_idx1"
    db.responses = {"rest.ddu__create_request_v2": error}
    body = {
        "placementUUID": FLAT,
        "status": "CLIENT_INFO",
        "full_name": "Иванов Иван",
        "phone_number": "77001234567",
        "iin": "900101300123",
        "email": "client@example.com",
    }

    response = await client.post(_url("request-create-v3"), json=body, headers=_auth())

    # A repeat of a create that raced the first one: BI must repeat again and get the number.
    assert response.status_code == 500
    assert response.json()["error"]["reason"] == "INTERNAL_ERROR"
    logged = "".join(log_lines)
    assert "500 INTERNAL_ERROR, state 23505" in logged
    for personal in ("Иванов", "77001234567", "900101300123", "client@example.com"):
        assert personal not in logged


async def test_body_with_broken_encoding_is_invalid_json(client: AsyncClient) -> None:
    response = await client.post(
        _url("request-event-v3"),
        content=b'{"status": "\xff"}',
        headers={**_auth(), "Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == _error("Invalid JSON", "INVALID_JSON")


async def test_kit_list_refusal_asked_by_the_caller_is_400(
    client: AsyncClient, db: FakeConnection
) -> None:
    """With ``is_raise`` the function refuses instead of an empty list: the PHP handler path."""
    db.responses = {"rest.ddu__preset_list_v2": RaiseError("{Нет привязанной планировки}")}

    response = await client.post(
        _url("remont-preset-list-v2"),
        json={"placementUUID": FLAT, "is_raise": True},
        headers=_auth(),
    )

    assert response.status_code == 400
    assert response.json() == _error("Нет привязанной планировки", "NO_PLANIROVKA")


async def test_lookup_of_a_cancelled_request_is_400(
    client: AsyncClient, db: FakeConnection
) -> None:
    db.responses = {
        "rest.ddu_request_info_by_client_request": RaiseError("{Заявка в статусе отказано}")
    }

    response = await client.get(
        _url("ddu-request-info"), params={"client_request_id": "7"}, headers=_auth()
    )

    assert response.status_code == 400
    assert response.json() == _error("Заявка в статусе отказано", "REQUEST_CANCELLED")


async def test_get_constructives_with_an_id_that_is_not_a_number_is_400(
    client: AsyncClient, db: FakeConnection
) -> None:
    db.responses = {
        "rest.bi_get_client_request_material_json": InvalidTextRepresentationError(
            'invalid input syntax for type integer: "x"'
        )
    }

    response = await client.post(
        _url("get-constructives"), json={"application_id": "x"}, headers=_auth()
    )

    assert response.status_code == 400
    payload = response.json()
    assert payload["data"] == "P400"
    assert payload["error"]["code"] == 400
    assert payload["error"]["reason"] == "INVALID_FIELD"


async def test_form_during_maintenance_is_503_with_the_same_envelope(
    client: AsyncClient, db: FakeConnection
) -> None:
    db.responses = {"crm.request_from_bigcrm": RaiseError("{Ведутся технические работы}")}

    response = await client.post(_url("big-crm-form"), content=b"{}", headers=_auth())

    assert response.status_code == 503
    assert response.json() == {
        "data": "P400",
        "response": False,
        "error": {
            "code": 503,
            "message": "Ведутся технические работы",
            "reason": "SERVICE_DISABLED",
        },
    }


async def test_success_body_has_no_reason(client: AsyncClient, db: FakeConnection) -> None:
    db.responses = {"rest.ddu_flat_info_multiple": [{"flat_guid": FLAT}]}

    response = await client.post(
        _url("ddu-flat-info-multiple"), json={"flat_guids": [FLAT]}, headers=_auth()
    )

    assert response.status_code == 200
    assert response.json()["error"] == {"message": ""}


async def test_wrapped_phone_refusal_on_create_keeps_the_number_out_of_the_log(
    client: AsyncClient, db: FakeConnection, log_lines: list[str]
) -> None:
    text = "77001234567 {Попытка использовать некорректный номер телефона 77001234567}"
    db.responses = {"rest.ddu__create_request_v2": RaiseError(text)}

    response = await client.post(_url("request-create-v3"), json={}, headers=_auth())

    assert response.status_code == 400
    assert response.json()["error"]["reason"] == "INVALID_FIELD"
    assert "77001234567" not in "".join(log_lines)


async def test_lookup_with_the_id_in_the_path_is_classified_by_its_route(
    client: AsyncClient, db: FakeConnection
) -> None:
    db.responses = {
        "rest.ddu_request_info_by_client_request": RaiseError("{Заявка в статусе отказано}")
    }

    response = await client.get(_url("ddu-request-info") + "/client_request_id/7", headers=_auth())

    assert response.status_code == 400
    assert response.json()["error"]["reason"] == "REQUEST_CANCELLED"


async def test_form_failure_is_logged_at_error(
    client: AsyncClient, db: FakeConnection, log_lines: list[str]
) -> None:
    db.responses = {"crm.request_from_bigapp": RaiseError("{Не удалось записать лид}")}

    response = await client.post(_url("bigapp-form"), content=b"{}", headers=_auth())

    assert response.status_code == 500
    assert "ERROR bigapp-form: refused, state P0001, reason INTERNAL_ERROR" in "".join(log_lines)
