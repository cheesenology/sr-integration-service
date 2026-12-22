import pytest
from asyncpg import RaiseError
from httpx import AsyncClient

from src.partner_auth.credentials import sha256_hex
from tests.partner_auth.conftest import SECRET, PartnerDatabase, basic

GRANT = {"grant_type": "client_credentials"}


async def test_token_for_all_scopes_of_the_partner(
    client: AsyncClient, db: PartnerDatabase
) -> None:
    response = await client.post("/oauth/token", data=GRANT, headers=basic())

    body = response.json()
    token = body.pop("access_token")
    assert response.status_code == 200
    assert body == {
        "token_type": "Bearer",
        "expires_in": 900,
        "scope": "orders.create orders.read",
    }
    assert response.headers["cache-control"] == "no-store"
    assert token.startswith("srp_")
    assert list(db.tokens) == [sha256_hex(token)]
    assert token not in str(db.connection.calls)
    assert [(line["event"], line["client_id"], line["token_id"]) for line in db.log] == [
        ("token_issue", 7, 100)
    ]


async def test_token_for_one_scope_with_credentials_in_the_body(client: AsyncClient) -> None:
    data = {**GRANT, "scope": "orders.read", "client_id": "partner_a", "client_secret": SECRET}
    response = await client.post("/oauth/token", data=data)
    assert (response.status_code, response.json()["scope"]) == (200, "orders.read")


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Basic not-base64!"},
        basic(secret="wrong"),
        basic(secret=""),
        basic(secret="секрет"),
        basic(code="unknown"),
        basic(code="bad\x00code"),
    ],
)
async def test_wrong_credentials_get_one_answer(
    client: AsyncClient, db: PartnerDatabase, headers: dict[str, str]
) -> None:
    response = await client.post("/oauth/token", data=GRANT, headers=headers)
    assert (response.status_code, response.json()) == (401, {"error": "invalid_client"})
    assert response.headers["www-authenticate"].startswith("Basic")
    assert response.headers["cache-control"] == "no-store"
    assert db.tokens == {}


@pytest.mark.parametrize(
    "change",
    [{"is_active": False}, {"secret_hash": None}, {"allowed_ips": ["10.9.9.9/32"]}],
)
async def test_partner_that_may_not_come_in(
    client: AsyncClient, db: PartnerDatabase, change: dict
) -> None:
    db.account.update(change)
    response = await client.post("/oauth/token", data=GRANT, headers=basic())
    assert (response.status_code, response.json()) == (401, {"error": "invalid_client"})
    assert [(line["event"], line["status_code"]) for line in db.log] == [("token_deny", 401)]
    assert SECRET not in str(db.log)


@pytest.mark.parametrize(
    ("data", "error"),
    [
        ({}, "invalid_request"),
        ({"grant_type": "password"}, "unsupported_grant_type"),
        ({**GRANT, "scope": "orders.delete"}, "invalid_scope"),
        ({**GRANT, "scope": "orders.read orders.delete"}, "invalid_scope"),
        ({**GRANT, "client_id": "partner_a", "client_secret": SECRET}, "invalid_request"),
    ],
)
async def test_wrong_request(
    client: AsyncClient, db: PartnerDatabase, data: dict[str, str], error: str
) -> None:
    response = await client.post("/oauth/token", data=data, headers=basic())
    assert (response.status_code, response.json()) == (400, {"error": error})
    assert db.tokens == {}


async def test_partner_without_scopes(client: AsyncClient, db: PartnerDatabase) -> None:
    db.account["scopes"] = []
    response = await client.post("/oauth/token", data=GRANT, headers=basic())
    assert (response.status_code, response.json()) == (400, {"error": "invalid_scope"})


async def test_refusal_of_the_database_is_not_a_token(
    client: AsyncClient, db: PartnerDatabase
) -> None:
    db.issue_error = RaiseError("{Партнёр не найден или выключен}")
    response = await client.post("/oauth/token", data=GRANT, headers=basic())
    assert (response.status_code, response.json()) == (401, {"error": "invalid_client"})
    assert [line["event"] for line in db.log] == ["token_deny"]


async def test_token_request_never_holds_two_connections(
    client: AsyncClient, db: PartnerDatabase
) -> None:
    await client.post("/oauth/token", data=GRANT, headers=basic())
    await client.post("/oauth/token", data=GRANT, headers=basic(secret="wrong"))
    assert (db.most_out, db.out) == (1, 0)
