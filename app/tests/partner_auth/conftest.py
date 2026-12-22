"""Fixtures of the partner OAuth2 tests: a database in memory and an app with two partner routes."""

import base64
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Annotated, Any

import pytest
from fastapi import Depends
from httpx import ASGITransport, AsyncClient

from src.database.pool import get_db_pool
from src.main import app
from src.partner_auth import Partner, partner_auth
from src.partner_auth.credentials import sha256_hex
from tests.big_integration.fakes import FakeConnection

SECRET = "partner-secret"
LOG_FIELDS = (
    "event client_id employee_id token_id method path scope status_code ip duration_ms error"
)


class _Transaction:
    async def __aenter__(self) -> None:
        return None

    async def __aexit__(self, *_: object) -> None:
        return None


class PartnerConnection(FakeConnection):
    def transaction(self) -> _Transaction:
        return _Transaction()


@dataclass
class PartnerDatabase:
    """What the three functions of hub/sql/partner-api-auth answer, and the pool that calls them."""

    account: dict[str, Any] = field(
        default_factory=lambda: {
            "client_id": 7,
            "code": "partner_a",
            "secret_hash": sha256_hex(SECRET),
            "is_active": True,
            "allowed_ips": [],
            "scopes": ["orders.create", "orders.read"],
        }
    )
    tokens: dict[str, list[str]] = field(default_factory=dict)
    log: list[dict[str, Any]] = field(default_factory=list)
    out: int = 0
    most_out: int = 0
    issue_error: Exception | None = None
    log_error: Exception | None = None

    def __post_init__(self) -> None:
        self.connection = PartnerConnection(
            {
                "admin.api_partner__read_by_code": self._account,
                "admin.api_partner_token__issue": self._issue,
                "admin.api_partner_token__read": self._token,
                "admin.api_call_log__insert": self._log,
            }
        )

    def _account(self, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        return [self.account] if args == (self.account["code"],) else []

    def _issue(self, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        if self.issue_error:
            raise self.issue_error
        self.tokens[args[0]] = args[2]
        return [{"api_partner_token__issue": 100}]

    def _token(self, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        if args[0] not in self.tokens or not self.account["is_active"]:
            return []
        scopes = [scope for scope in self.tokens[args[0]] if scope in self.account["scopes"]]
        return [{**self.account, "token_id": 100, "scopes": scopes}]

    def _log(self, args: tuple[Any, ...]) -> list[dict[str, Any]]:
        if self.log_error:
            raise self.log_error
        self.log.append(dict(zip(LOG_FIELDS.split(), args, strict=True)))
        return [{"api_call_log__insert": 1}]

    def acquire(self) -> PartnerDatabase:
        return self

    async def __aenter__(self) -> PartnerConnection:
        self.out += 1
        self.most_out = max(self.most_out, self.out)
        return self.connection

    async def __aexit__(self, *_: object) -> None:
        self.out -= 1


@pytest.fixture
def db() -> PartnerDatabase:
    return PartnerDatabase()


@pytest.fixture
async def client(db: PartnerDatabase) -> AsyncIterator[AsyncClient]:
    async def _pool() -> PartnerDatabase:
        return db

    async def orders(
        partner: Annotated[Partner, Depends(partner_auth("orders.read"))],
    ) -> dict[str, str]:
        return {"partner": partner.code}

    async def broken(
        partner: Annotated[Partner, Depends(partner_auth("orders.read"))],
    ) -> None:
        raise RuntimeError(partner.code)

    routes = list(app.router.routes)
    app.add_api_route("/test/orders", orders)
    app.add_api_route("/test/broken", broken)
    app.dependency_overrides[get_db_pool] = _pool
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as http:
        yield http
    app.dependency_overrides.clear()
    app.router.routes[:] = routes


def basic(code: str = "partner_a", secret: str = SECRET) -> dict[str, str]:
    return {"Authorization": "Basic " + base64.b64encode(f"{code}:{secret}".encode()).decode()}


async def get_token(client: AsyncClient, scope: str | None = None) -> str:
    data = {"grant_type": "client_credentials"} | ({"scope": scope} if scope else {})
    response = await client.post("/oauth/token", data=data, headers=basic())
    assert response.status_code == 200, response.text
    return response.json()["access_token"]
