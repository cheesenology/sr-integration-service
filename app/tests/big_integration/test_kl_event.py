"""POST /api/big_integration/kl-event: BI Group says a flat sheet appeared or changed.

The service checks the fields (a bad notice is 400, not retried); ``rest.ddu__kl_event`` only
writes the journal, and its failure is 500 (BI may retry).
"""

from datetime import datetime, timedelta, timezone

import pytest
from asyncpg.exceptions import UndefinedFunctionError
from httpx import AsyncClient

from tests.big_integration.fakes import FakeConnection, _auth, _error, _ok, _url

URL = _url("kl-event")
FUNCTION = "rest.ddu__kl_event"
GUID = "3638fe51-e660-499d-aa62-461886349684"
BODY = {"event": "KL_UPDATED", "placementUUID": GUID, "event_date": "2026-11-25T14:03:00+05:00"}


async def test_requires_basic_auth(client: AsyncClient, db: FakeConnection) -> None:
    assert (await client.post(URL, json=BODY)).status_code == 401
    assert (await client.post(URL, json=BODY, headers=_auth("wrong"))).status_code == 401
    assert db.calls == []


async def test_writes_the_journal_and_returns_null_data(
    client: AsyncClient, db: FakeConnection
) -> None:
    db.responses = {FUNCTION: [{"ddu__kl_event": 17}]}

    response = await client.post(URL, json=BODY, headers=_auth())

    assert response.status_code == 200
    assert response.json() == _ok(None)
    assert db.calls == [
        (
            FUNCTION,
            (
                "KL_UPDATED",
                GUID,
                datetime(2026, 11, 25, 14, 3, tzinfo=timezone(timedelta(hours=5))),
                '{"event": "KL_UPDATED", "placementUUID": "3638fe51-e660-499d-aa62-461886349684", '
                '"event_date": "2026-11-25T14:03:00+05:00"}',
            ),
        )
    ]


async def test_guid_is_stored_in_one_spelling_and_date_may_be_absent(
    client: AsyncClient, db: FakeConnection
) -> None:
    db.responses = {FUNCTION: [{"ddu__kl_event": 18}]}
    body = {"event": "KL_CREATED", "placementUUID": GUID.upper()}

    response = await client.post(URL, json=body, headers=_auth())

    assert response.status_code == 200
    assert db.calls[0][1][:3] == ("KL_CREATED", GUID, None)


@pytest.mark.parametrize(
    ("field", "value", "message", "reason"),
    [
        ("event", "KL_DELETED", "Неизвестный event: KL_DELETED", "INVALID_FIELD"),
        ("event", None, "Неизвестный event: None", "FIELD_REQUIRED"),
        ("placementUUID", "abc", "Неверный placementUUID: abc", "INVALID_FIELD"),
        ("placementUUID", "", "Неверный placementUUID: ", "FIELD_REQUIRED"),
        ("event_date", "вчера", "Неверный event_date: вчера", "INVALID_FIELD"),
        (
            "event_date",
            "2026-11-25T14:03:00",
            "event_date без часового пояса: 2026-11-25T14:03:00",
            "INVALID_FIELD",
        ),
    ],
)
async def test_bad_notice_is_400_and_not_stored(
    client: AsyncClient,
    db: FakeConnection,
    field: str,
    value: object,
    message: str,
    reason: str,
) -> None:
    response = await client.post(URL, json={**BODY, field: value}, headers=_auth())

    assert response.status_code == 400
    assert response.json() == _error(message, reason)
    assert db.calls == []


async def test_database_failure_is_500(client: AsyncClient, db: FakeConnection) -> None:
    db.responses = {FUNCTION: UndefinedFunctionError("function rest.ddu__kl_event does not exist")}

    response = await client.post(URL, json=BODY, headers=_auth())

    assert response.status_code == 500
    assert response.json()["response"] is False
    assert response.json()["error"]["reason"] == "INTERNAL_ERROR"


async def test_body_must_be_a_json_object(client: AsyncClient, db: FakeConnection) -> None:
    response = await client.post(
        URL,
        content=b"[1, 2]",
        headers={**_auth(), "Content-Type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json() == _error("Invalid JSON", "INVALID_JSON")
    assert db.calls == []
