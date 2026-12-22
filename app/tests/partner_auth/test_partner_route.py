import pytest
from asyncpg import PostgresError
from httpx import AsyncClient

from src.main import app
from src.partner_auth import partner_auth
from tests.partner_auth.conftest import PartnerDatabase, basic, get_token


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_partner_gets_the_answer_and_a_line_in_the_journal(
    client: AsyncClient, db: PartnerDatabase
) -> None:
    token = await get_token(client)
    db.log.clear()

    response = await client.get("/test/orders?x=1", headers=bearer(token))

    assert (response.status_code, response.json()) == (200, {"partner": "partner_a"})
    [line] = db.log
    assert (line["event"], line["client_id"], line["token_id"]) == ("call", 7, 100)
    assert (line["path"], line["scope"], line["status_code"]) == (
        "/test/orders",
        "orders.read",
        200,
    )
    assert db.most_out == 1


@pytest.mark.parametrize(
    "headers",
    [
        {},
        basic(),
        bearer(""),
        bearer("srx_token-of-nexora"),
        bearer("srp_" + "a" * 43),
    ],
)
async def test_no_live_token(
    client: AsyncClient, db: PartnerDatabase, headers: dict[str, str]
) -> None:
    response = await client.get("/test/orders", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer error="invalid_token"'
    assert db.log == []


async def test_token_in_the_address_is_not_taken(client: AsyncClient) -> None:
    token = await get_token(client)
    response = await client.get(f"/test/orders?access_token={token}")
    assert response.status_code == 401


async def test_token_without_the_scope_of_the_route(
    client: AsyncClient, db: PartnerDatabase
) -> None:
    token = await get_token(client, scope="orders.create")
    db.log.clear()
    response = await client.get("/test/orders", headers=bearer(token))
    assert response.status_code == 403
    assert 'error="insufficient_scope"' in response.headers["www-authenticate"]
    assert [line["status_code"] for line in db.log] == [403]


async def test_scope_taken_away_works_at_once(client: AsyncClient, db: PartnerDatabase) -> None:
    token = await get_token(client)
    db.account["scopes"] = ["orders.create"]
    assert (await client.get("/test/orders", headers=bearer(token))).status_code == 403


async def test_partner_switched_off_works_at_once(client: AsyncClient, db: PartnerDatabase) -> None:
    token = await get_token(client)
    db.account["is_active"] = False
    assert (await client.get("/test/orders", headers=bearer(token))).status_code == 401


async def test_token_from_another_address(client: AsyncClient, db: PartnerDatabase) -> None:
    token = await get_token(client)
    db.account["allowed_ips"] = ["10.9.9.0/24"]
    assert (await client.get("/test/orders", headers=bearer(token))).status_code == 401
    db.account["allowed_ips"] = ["127.0.0.1/32"]
    assert (await client.get("/test/orders", headers=bearer(token))).status_code == 200


async def test_failed_route_is_in_the_journal(client: AsyncClient, db: PartnerDatabase) -> None:
    token = await get_token(client)
    db.log.clear()
    assert (await client.get("/test/broken", headers=bearer(token))).status_code == 500
    assert [line["status_code"] for line in db.log] == [500]


async def test_failed_journal_does_not_break_the_call(
    client: AsyncClient, db: PartnerDatabase
) -> None:
    token = await get_token(client)
    db.log_error = PostgresError("journal is down")
    assert (await client.get("/test/orders", headers=bearer(token))).status_code == 200


async def test_partner_checks_its_token(client: AsyncClient, db: PartnerDatabase) -> None:
    token = await get_token(client, scope="orders.create")
    db.log.clear()
    response = await client.get("/api/v1/partner/me", headers=bearer(token))
    assert (response.status_code, response.json()) == (
        200,
        {"code": "partner_a", "scopes": ["orders.create"]},
    )
    assert [(line["path"], line["scope"]) for line in db.log] == [("/api/v1/partner/me", None)]
    assert (await client.get("/api/v1/partner/me")).status_code == 401


@pytest.mark.parametrize("scope", ["", "orders", "Orders.read", "orders.read ", "orders..read"])
def test_wrong_name_of_a_scope_stops_the_start(scope: str) -> None:
    with pytest.raises(ValueError, match="Invalid partner scope"):
        partner_auth(scope)


def test_token_route_is_in_the_document() -> None:
    operation = app.openapi()["paths"]["/oauth/token"]["post"]
    assert operation["tags"] == ["Partner OAuth2"]
    assert {"200", "400", "401"} <= set(operation["responses"])
