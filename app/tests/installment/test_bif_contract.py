"""BI Finance: our contract goes to the bank's application once per payload (bif/contract.py)."""

from contextlib import asynccontextmanager
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException

from src.features.installment.bif.client import BIFClientError, BIFToken
from src.features.installment.bif.contract import BIFContractService
from src.features.installment.repo import BIFContractToSend
from tests.installment.bif_fakes import PROVIDER, events, repository

PAYLOAD = {
    "appId": "613",
    "contractNumber": "74893",
    "contractDate": "2026-07-01",
    "packageName": "Otbasy",
}
ACCEPTED = {"code": "SUCCESS", "appId": "613", "message": "Договор принят"}


class Applications:
    """The rule of installment__bif_contracts_to_send over stored state: an application whose
    current payload is neither the accepted one nor the skipped one."""

    def __init__(self, **payloads: dict[str, Any]) -> None:
        self.current = {int(key.removeprefix("app")): value for key, value in payloads.items()}
        self.sent: dict[int, dict[str, Any]] = {}
        self.skipped: dict[int, tuple[dict[str, Any], str]] = {}

    async def to_send(self, *, limit: int) -> list[BIFContractToSend]:
        return [
            BIFContractToSend(application_id=app_id, client_request_id=1000 + app_id, payload=p)
            for app_id, p in sorted(self.current.items())
            if p != self.sent.get(app_id) and p != self.skipped.get(app_id, (None,))[0]
        ][:limit]

    async def mark_sent(self, *, application_id: int, payload: dict[str, Any]) -> None:
        self.sent[application_id] = dict(payload)
        self.skipped.pop(application_id, None)

    async def mark_skipped(
        self, *, application_id: int, payload: dict[str, Any], reason: str
    ) -> None:
        self.skipped[application_id] = (dict(payload), reason)


class Run:
    def __init__(self, *, locked: bool = True) -> None:
        self.take_run_lock = AsyncMock(return_value=locked)
        self.open_steps = 0

    @asynccontextmanager
    async def step(self, seconds: float | None = None):
        self.open_steps += 1
        try:
            yield
        finally:
            self.open_steps -= 1


def _service(
    applications: Applications, *, run: Run | None = None
) -> tuple[BIFContractService, MagicMock]:
    repo = repository()
    repo.list_bif_contracts_to_send = AsyncMock(side_effect=applications.to_send)
    repo.mark_bif_contract_sent = AsyncMock(side_effect=applications.mark_sent)
    repo.mark_bif_contract_skipped = AsyncMock(side_effect=applications.mark_skipped)
    client = MagicMock()
    client.issue_token = AsyncMock(return_value=BIFToken("access-1", "refresh-1", 600))
    client.refresh_token = AsyncMock(return_value=BIFToken("access-2", "refresh-2", 600))
    client.access_token_expires_at = MagicMock(return_value=None)
    client.send_contract = AsyncMock(return_value=ACCEPTED)
    service = BIFContractService(repo, run or Run(), client, "stage")
    return service, client


def _counts(answer) -> tuple[int, int, int, int]:
    return answer.checked, answer.sent, answer.failed, answer.skipped


async def test_contract_is_sent_and_stored():
    applications = Applications(app63=PAYLOAD)
    service, client = _service(applications)

    answer = await service.sync_contracts(limit=20)

    assert _counts(answer) == (1, 1, 0, 0)
    base_url, token, payload = client.send_contract.await_args.args
    assert (base_url, token, payload) == (PROVIDER.base_url, "access-1", PAYLOAD)
    assert applications.sent == {63: PAYLOAD}
    assert events(service.repository) == ["CONTRACT_SENT"]
    logged = service.repository.insert_event_log.await_args.kwargs
    assert logged["installment_id"] == 63 and logged["source"] == "BIF"
    assert logged["payload"]["request"] == PAYLOAD
    assert logged["payload"]["response"] == ACCEPTED


async def test_same_payload_is_not_sent_again_but_a_corrected_one_is():
    applications = Applications(app63=PAYLOAD)
    service, client = _service(applications)
    await service.sync_contracts(limit=20)

    again = await service.sync_contracts(limit=20)
    assert _counts(again) == (0, 0, 0, 0)
    assert client.send_contract.await_count == 1

    applications.current[63] = {**PAYLOAD, "contractNumber": "74894"}
    corrected = await service.sync_contracts(limit=20)
    assert _counts(corrected) == (1, 1, 0, 0)
    assert client.send_contract.await_args.args[2]["contractNumber"] == "74894"


async def test_missing_field_is_not_sent_and_logged_once():
    applications = Applications(app63={**PAYLOAD, "packageName": None})
    service, client = _service(applications)

    first = await service.sync_contracts(limit=20)
    second = await service.sync_contracts(limit=20)

    assert _counts(first) == (1, 0, 0, 1)
    assert _counts(second) == (0, 0, 0, 0)
    client.send_contract.assert_not_awaited()
    assert applications.skipped[63][1] == "DATA_MISSING"
    assert events(service.repository) == ["CONTRACT_DATA_MISSING"]
    logged = service.repository.insert_event_log.await_args.kwargs["payload"]
    assert logged["missing"] == ["packageName"]


async def test_blank_field_counts_as_missing():
    applications = Applications(app63={**PAYLOAD, "contractNumber": "  "})
    service, client = _service(applications)

    answer = await service.sync_contracts(limit=20)

    assert _counts(answer) == (1, 0, 0, 1)
    client.send_contract.assert_not_awaited()


@pytest.mark.parametrize("status_code", [400, 404])
async def test_bank_refusal_is_remembered_until_the_data_changes(status_code):
    applications = Applications(app63=PAYLOAD)
    service, client = _service(applications)
    body = {"message": "Заявка не найдена"}
    client.send_contract = AsyncMock(
        side_effect=BIFClientError(status_code, "Заявка не найдена", body=body)
    )

    first = await service.sync_contracts(limit=20)
    second = await service.sync_contracts(limit=20)

    assert _counts(first) == (1, 0, 1, 0)
    assert _counts(second) == (0, 0, 0, 0)
    assert client.send_contract.await_count == 1
    assert applications.skipped[63] == (PAYLOAD, "REJECTED")
    assert applications.sent == {}
    logged = service.repository.insert_event_log.await_args.kwargs
    assert logged["event_type"] == "CONTRACT_SEND_FAILED"
    assert logged["payload"]["status"] == status_code
    assert logged["payload"]["response"] == body
    assert logged["payload"]["repeat"] is False

    client.send_contract = AsyncMock(return_value=ACCEPTED)
    applications.current[63] = {**PAYLOAD, "contractDate": "2026-07-02"}
    after_fix = await service.sync_contracts(limit=20)
    assert _counts(after_fix) == (1, 1, 0, 0)
    assert 63 not in applications.skipped


@pytest.mark.parametrize(
    "error",
    [
        BIFClientError(502, "Bad Gateway", body="<html>", maybe_sent=True),
        BIFClientError(504, "BI Finance не ответил: ReadTimeout", maybe_sent=True),
        BIFClientError(503, "BI Finance недоступен: refused"),
    ],
)
async def test_gateway_failure_stores_nothing_and_repeats_next_run(error):
    applications = Applications(app63=PAYLOAD)
    service, client = _service(applications)
    client.send_contract = AsyncMock(side_effect=error)

    failed = await service.sync_contracts(limit=20)

    assert _counts(failed) == (1, 0, 1, 0)
    assert applications.sent == {} and applications.skipped == {}
    assert service.repository.insert_event_log.await_args.kwargs["payload"]["repeat"] is True

    client.send_contract = AsyncMock(return_value=ACCEPTED)
    repeated = await service.sync_contracts(limit=20)
    assert _counts(repeated) == (1, 1, 0, 0)


async def test_unexpected_answer_code_is_not_taken_as_accepted():
    applications = Applications(app63=PAYLOAD)
    service, client = _service(applications)
    client.send_contract = AsyncMock(return_value={"code": "PENDING", "appId": "613"})

    answer = await service.sync_contracts(limit=20)

    assert _counts(answer) == (1, 0, 1, 0)
    assert applications.sent == {} and applications.skipped == {}


async def test_rate_limit_ends_the_run():
    applications = Applications(app63=PAYLOAD, app64={**PAYLOAD, "appId": "614"})
    service, client = _service(applications)
    client.send_contract = AsyncMock(side_effect=BIFClientError(429, "Too Many Requests"))

    answer = await service.sync_contracts(limit=20)

    assert _counts(answer) == (1, 0, 1, 0)
    assert client.send_contract.await_count == 1
    assert applications.skipped == {}


async def test_401_renews_the_token_once():
    applications = Applications(app63=PAYLOAD)
    service, client = _service(applications)
    client.issue_token = AsyncMock(
        side_effect=[BIFToken("access-1", None, 600), BIFToken("access-2", None, 600)]
    )
    client.send_contract = AsyncMock(side_effect=[BIFClientError(401, "Unauthorized"), ACCEPTED])

    answer = await service.sync_contracts(limit=20)

    assert _counts(answer) == (1, 1, 0, 0)
    tokens = [call.args[1] for call in client.send_contract.await_args_list]
    assert tokens == ["access-1", "access-2"]
    assert applications.sent == {63: PAYLOAD}


async def test_second_401_is_a_failure_for_the_next_run():
    applications = Applications(app63=PAYLOAD)
    service, client = _service(applications)
    client.send_contract = AsyncMock(side_effect=BIFClientError(401, "Unauthorized"))

    answer = await service.sync_contracts(limit=20)

    assert _counts(answer) == (1, 0, 1, 0)
    assert client.send_contract.await_count == 2
    assert applications.skipped == {}


async def test_failed_login_ends_the_run():
    applications = Applications(app63=PAYLOAD)
    service, client = _service(applications)
    service.repository.get_active_credentials = AsyncMock(return_value=None)

    with pytest.raises(HTTPException) as exc:
        await service.sync_contracts(limit=20)

    assert exc.value.status_code == 503
    client.send_contract.assert_not_awaited()
    assert applications.sent == {} and applications.skipped == {}


async def test_nothing_to_send_does_not_need_the_provider():
    service, _ = _service(Applications())
    service.repository.get_provider_by_code = AsyncMock(return_value=None)

    answer = await service.sync_contracts(limit=20)

    assert _counts(answer) == (0, 0, 0, 0)
    service.repository.get_provider_by_code.assert_not_awaited()


async def test_busy_run_does_nothing():
    applications = Applications(app63=PAYLOAD)
    service, client = _service(applications, run=Run(locked=False))

    answer = await service.sync_contracts(limit=20)

    assert _counts(answer) == (0, 0, 0, 0)
    service.repository.list_bif_contracts_to_send.assert_not_awaited()
    client.send_contract.assert_not_awaited()


async def test_no_transaction_is_open_while_the_bank_answers():
    applications = Applications(app63=PAYLOAD)
    run = Run()
    service, client = _service(applications, run=run)
    seen: list[int] = []

    async def _send(*args: Any, **kwargs: Any) -> dict[str, Any]:
        seen.append(run.open_steps)
        return ACCEPTED

    client.send_contract = AsyncMock(side_effect=_send)

    await service.sync_contracts(limit=20)

    assert seen == [0]
