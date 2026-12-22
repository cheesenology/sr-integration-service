"""The journal of partner calls, ``admin.api_call_log_tab``."""

import time
from dataclasses import dataclass

from asyncpg import Pool
from loguru import logger
from starlette.requests import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .models import CallEvent, CallLogEntry, Partner
from .repo import PartnerAuthRepository

_STATE_KEY = "partner_call"


@dataclass(frozen=True, slots=True)
class PartnerCall:
    partner: Partner
    scope: str | None
    pool: Pool


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def remember_call(request: Request, call: PartnerCall) -> None:
    """From here on the answer of this request goes to the journal, whatever its code is."""
    setattr(request.state, _STATE_KEY, call)


async def save_call_log(pool: Pool, entry: CallLogEntry) -> None:
    """On its own connection, so a refusal is kept too. A failed write must not break the call."""
    try:
        async with pool.acquire() as connection, connection.transaction():
            await PartnerAuthRepository(connection).write_call_log(entry)
    except Exception as exc:
        logger.opt(exception=exc).error(
            "Partner call log failed: event={event}, client_id={client_id}",
            event=entry.event.value,
            client_id=entry.client_id,
        )


class PartnerCallLogMiddleware:
    """Writes a line for each request that ``partner_auth`` has recognised. Others pass untouched."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        started = time.monotonic()
        status_code = 500  # stays when the route fails before any answer

        async def remember_status(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, remember_status)
        finally:
            call: PartnerCall | None = state.get(_STATE_KEY)
            if call is not None:
                request = Request(scope)
                await save_call_log(
                    call.pool,
                    CallLogEntry(
                        event=CallEvent.CALL,
                        client_id=call.partner.client_id,
                        token_id=call.partner.token_id,
                        method=request.method,
                        path=request.url.path,
                        scope=call.scope,
                        status_code=status_code,
                        ip=client_ip(request),
                        duration_ms=int((time.monotonic() - started) * 1000),
                    ),
                )
