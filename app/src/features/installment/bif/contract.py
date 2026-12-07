"""BI Finance: our contract with the client goes to the bank's application once the deal's contract
is concluded. A cron run every 10 minutes (``cron__installment_bif_contracts`` in the database).

Which applications and what goes are decided by ``installment__bif_contracts_to_send``: a payload
goes once. What the bank accepted, refused (400/404) or what lacks a field is stored, and the same
payload is not taken again; changed data makes a new payload, and it goes by itself. A gateway
failure (5xx, timeout, 429) stores nothing: the next run repeats it, and a repeat for the same
appId only overwrites what the bank holds.

The run keeps one connection without a transaction: each database step commits on its own, and no
transaction stays open while the bank answers.
"""

from enum import StrEnum
from typing import Any

from fastapi import status
from loguru import logger

from src.shared.cron_run import CronRepository, run_stop_requested

from ..common import log_event
from ..constants import BIFContractEvent, BIFContractSkipReason, InstallmentSource
from ..repo import BIFContractToSend, InstallmentProvider, InstallmentRepository
from ..schemas import BIFContractSyncResponse
from .client import BIFClient, BIFClientError
from .provider import require_bif_provider
from .token import BIFTokenSource, timeout_seconds

RUN_LOCK_NAME = "installment:bif-contracts"
# The bank's final answers for this payload: a repeat would get the same one.
_REFUSED_STATUSES = frozenset({status.HTTP_400_BAD_REQUEST, status.HTTP_404_NOT_FOUND})


class _Outcome(StrEnum):
    SENT = "sent"
    FAILED = "failed"
    # Failed too; the rest of the run would only get more 429.
    RATE_LIMITED = "rate_limited"
    SKIPPED = "skipped"


class BIFContractService:
    def __init__(
        self,
        repository: InstallmentRepository,
        run: CronRepository,
        client: BIFClient,
        app_env: str,
    ) -> None:
        self.repository = repository
        self.run = run
        self.client = client
        self.app_env = app_env
        self.tokens = BIFTokenSource(repository, client, app_env)

    async def sync_contracts(self, *, limit: int) -> BIFContractSyncResponse:
        counts = dict.fromkeys(_Outcome, 0)
        # Without the lock a slow run and the next one would send the same contracts twice.
        if not await self.run.take_run_lock(RUN_LOCK_NAME):
            logger.warning("BIF contracts run skipped: the previous run is not finished")
            return _response(0, counts)
        async with self.run.step():
            contracts = await self.repository.list_bif_contracts_to_send(limit=limit)
        if not contracts:
            return _response(0, counts)
        # Only when there is something to send: a switched-off provider is not an error every run.
        async with self.run.step():
            provider = await require_bif_provider(self.repository, self.app_env)

        checked = 0
        for contract in contracts:
            if run_stop_requested():
                logger.warning("BIF contracts run stopped: the service is stopping")
                break
            checked += 1
            outcome = await self._sync_contract(provider, contract)
            counts[outcome] += 1
            if outcome is _Outcome.RATE_LIMITED:
                logger.warning("BIF contracts run stopped: the gateway answered 429")
                break
        return _response(checked, counts)

    async def _sync_contract(
        self, provider: InstallmentProvider, contract: BIFContractToSend
    ) -> _Outcome:
        missing = [
            key
            for key, value in contract.payload.items()
            if not isinstance(value, str) or not value.strip()
        ]
        if missing:
            await self._log(BIFContractEvent.DATA_MISSING, contract, missing=missing)
            await self._mark_skipped(contract, BIFContractSkipReason.DATA_MISSING)
            return _Outcome.SKIPPED

        try:
            answer = await self._send(provider, contract.payload)
        except BIFClientError as exc:
            refused = exc.status_code in _REFUSED_STATUSES
            await self._log(
                BIFContractEvent.SEND_FAILED,
                contract,
                status=exc.status_code,
                error=exc.message,
                response=exc.body,
                repeat=not refused,
            )
            if refused:
                await self._mark_skipped(contract, BIFContractSkipReason.REJECTED)
                return _Outcome.FAILED
            logger.warning(
                "BIF contract not sent, repeat next run | application_id={id} status={status}",
                id=contract.application_id,
                status=exc.status_code,
            )
            if exc.status_code == status.HTTP_429_TOO_MANY_REQUESTS:
                return _Outcome.RATE_LIMITED
            return _Outcome.FAILED

        await self._log(BIFContractEvent.SENT, contract, response=answer)
        async with self.run.step():
            await self.repository.mark_bif_contract_sent(
                application_id=contract.application_id, payload=contract.payload
            )
        return _Outcome.SENT

    async def _send(self, provider: InstallmentProvider, payload: dict[str, Any]) -> dict[str, Any]:
        """401: the cached token is renewed once, as for an order. A failed login is not this
        contract's failure: it ends the run (HTTPException)."""
        rejected_token: str | None = None
        while True:
            async with self.run.step():
                token = await self.tokens.access_token(provider, rejected=rejected_token)
            try:
                answer = await self.client.send_contract(
                    provider.base_url, token, payload, timeout_seconds=timeout_seconds(provider)
                )
            except BIFClientError as exc:
                if exc.status_code == status.HTTP_401_UNAUTHORIZED and rejected_token is None:
                    rejected_token = token
                    continue
                raise
            code = answer.get("code")
            if code is not None and code != "SUCCESS":
                # Not the answer the bank described: not taken as accepted, repeated next run.
                raise BIFClientError(
                    status.HTTP_502_BAD_GATEWAY,
                    f"BI Finance ответил code={code}",
                    body=answer,
                    maybe_sent=True,
                )
            return answer

    async def _mark_skipped(
        self, contract: BIFContractToSend, reason: BIFContractSkipReason
    ) -> None:
        async with self.run.step():
            await self.repository.mark_bif_contract_skipped(
                application_id=contract.application_id, payload=contract.payload, reason=reason
            )

    async def _log(
        self, event: BIFContractEvent, contract: BIFContractToSend, **details: Any
    ) -> None:
        # The payload holds no personal data: the bank's appId, contract number, date and package.
        await log_event(
            self.repository,
            event,
            installment_id=contract.application_id,
            source=InstallmentSource.BIF,
            payload={
                "client_request_id": contract.client_request_id,
                "request": contract.payload,
                **details,
            },
        )


def _response(checked: int, counts: dict[_Outcome, int]) -> BIFContractSyncResponse:
    return BIFContractSyncResponse(
        checked=checked,
        sent=counts[_Outcome.SENT],
        failed=counts[_Outcome.FAILED] + counts[_Outcome.RATE_LIMITED],
        skipped=counts[_Outcome.SKIPPED],
    )
