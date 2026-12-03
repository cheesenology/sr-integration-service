"""BI Finance: a new application, the manual refund mark and the expiry of silent applications.

The bank's statuses come to ``webhook.py``. There is no poll and no refund through the bank.
"""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status

from src.exceptions import DuplicateKeyError

from ..common import log_event, normalize_iin, require_deal_main_client_request
from ..constants import ApplicationStatus, InstallmentSource, ProviderCode
from ..repo import InstallmentProvider, InstallmentRepository
from ..schemas import (
    BIFLoanTermsResponse,
    CreateBIFApplicationRequest,
    CreateInstallmentApplicationResponse,
    ExpireResponse,
    InstallmentApplicationResponse,
    ManualRefundRequest,
)
from .client import BIFClient, BIFClientError
from .order import (
    Order,
    bank_error,
    bif_phone,
    build_order_payload,
    config_text,
    deal_repair_address,
    deal_seller,
)
from .terms import (
    BIFProduct,
    LoanTerms,
    catalog_product,
    check_sent_initial_fee,
    loan_terms,
    max_credit,
    require_contract_total,
)
from .token import BIFTokenSource, timeout_seconds
from .working_days import add_working_days

DEFAULT_EXPIRE_WORKING_DAYS = 3
# 502/503/timeout: the ТЗ says repeat with the same order number (orderId). One repeat right away, the next
# one is the manager's click (the same application goes again, see _unanswered_application).
REPEAT_DELAY_SECONDS = 1.0

APPLY_UNKNOWN_DETAIL = (
    "BI Finance не ответил на заявку вовремя. Заявка могла дойти до банка: нажмите «Отправить» "
    "ещё раз — уйдёт та же заявка с тем же номером, дубля не будет."
)


class BIFService:
    def __init__(
        self,
        repository: InstallmentRepository,
        client: BIFClient,
        app_env: str,
        *,
        repeat_delay_seconds: float = REPEAT_DELAY_SECONDS,
    ) -> None:
        self.repository = repository
        self.client = client
        self.app_env = app_env
        self.tokens = BIFTokenSource(repository, client, app_env)
        self.repeat_delay_seconds = repeat_delay_seconds

    # --- new application ------------------------------------------------------------

    async def create_application(
        self, request: CreateBIFApplicationRequest
    ) -> CreateInstallmentApplicationResponse:
        provider = await self._require_provider()
        await self._require_webhook_credentials()
        await require_deal_main_client_request(self.repository, request.client_request_id)
        iin = normalize_iin(request.iin)
        if iin is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="ИИН — 12 цифр.",
            )
        phone = bif_phone(request.mobile_phone)
        if phone is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Телефон — мобильный номер Казахстана: +77XXXXXXXXX.",
            )
        # Placeholders of the seed are «not configured» before anything is stored.
        product = await self._product(config_text(provider, "product_code"))
        config_text(provider, "dealer_id")
        deal = await self.repository.get_deal_for_apply(request.client_request_id)
        seller = deal_seller(deal)
        repair_address = deal_repair_address(deal)
        terms = loan_terms(deal.contract_total if deal else None, request.principal, product)
        check_sent_initial_fee(request.initial_fee, terms)

        repeated = await self._unanswered_application(request, terms)
        order = repeated or await self._insert_application(provider, request, terms, iin, phone)
        payload = build_order_payload(
            provider, order, seller=seller, iin=iin, phone=phone, repair_address=repair_address
        )
        await log_event(
            self.repository,
            "BIF_APPLY_REPEAT" if repeated else "APPLICATION_INIT",
            installment_id=order.application_id,
            source=InstallmentSource.INSTALLMENT,
            payload={
                "client_request_id": request.client_request_id,
                "created_by": request.created_by,
            },
        )
        await log_event(
            self.repository,
            "BIF_APPLY_REQUEST",
            installment_id=order.application_id,
            source=InstallmentSource.BIF,
            payload=payload,
        )

        answer = await self._send_order(provider, order, payload, repeated=repeated is not None)
        app_id = answer.get("appId")
        if isinstance(app_id, int):
            app_id = str(app_id)
        if not isinstance(app_id, str) or not app_id.strip():
            await self._mark_unknown(order, error="BI Finance не вернул appId.", answer=answer)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=APPLY_UNKNOWN_DETAIL
            )

        app_id = app_id.strip()
        # Committed: the bank already has the application under this appId.
        try:
            await self.repository.committed(
                lambda repo: repo.update_application_after_apply(
                    application_id=order.application_id,
                    uuid=app_id,
                    redirect_url=None,
                    status=ApplicationStatus.IN_PROGRESS,
                    reference_id=order.reference_id,
                )
            )
        except DuplicateKeyError as exc:
            raise await self._app_id_taken(order, app_id, answer) from exc
        await log_event(
            self.repository,
            "CREATED",
            installment_id=order.application_id,
            source=InstallmentSource.BIF,
            payload={"response": answer, "status": ApplicationStatus.IN_PROGRESS},
        )
        return CreateInstallmentApplicationResponse(
            id=order.application_id,
            uuid=app_id.strip(),
            reference_id=order.reference_id,
            status=ApplicationStatus.IN_PROGRESS,
            redirect_url=None,
            redirect_qr=None,
            provider_code=ProviderCode.BIF,
            contract_total=terms.contract_total,
            credit_amount=Decimal(terms.credit_amount),
            initial_fee=terms.initial_fee,
            top_up=terms.initial_fee,
            period=terms.period,
        )

    async def get_loan_terms(self, client_request_id: int) -> BIFLoanTermsResponse:
        """What the CRM form shows before sending: the contract total and the loan bounds."""
        provider = await self._require_provider()
        product = await self._product(config_text(provider, "product_code"))
        deal = await self.repository.get_deal_for_apply(client_request_id)
        if deal is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Сделка client_request_id={client_request_id} не найдена.",
            )
        contract_total = require_contract_total(deal.contract_total)
        return BIFLoanTermsResponse(
            client_request_id=client_request_id,
            contract_total=contract_total,
            credit_limit=product.principal_max,
            min_credit=product.principal_min,
            max_credit=max_credit(contract_total, product),
            term_months=product.period,
        )

    async def _product(self, product_code: str) -> BIFProduct:
        rows = await self.repository.list_provider_products(ProviderCode.BIF, current_only=True)
        return catalog_product(rows, product_code)

    async def _unanswered_application(
        self, request: CreateBIFApplicationRequest, terms: LoanTerms
    ) -> Order | None:
        """An application of this deal the bank did not answer (APPLY_UNKNOWN) goes again with its
        orderId: the bank does not create a second one for it (ТЗ, раздел 5)."""
        applications = await self.repository.get_applications_by_client_request(
            request.client_request_id
        )
        for application in applications:
            if (
                application.provider_code != ProviderCode.BIF
                or application.status != ApplicationStatus.APPLY_UNKNOWN
            ):
                continue
            same_terms = (
                application.principal == Decimal(terms.credit_amount)
                and application.period == terms.period
                and (application.initial_fee or Decimal(0)) == terms.initial_fee
                and application.payment_day == request.payment_day
            )
            borrower = await self.repository.get_application_borrower(application.id)
            same_borrower = borrower is not None and (
                borrower.iin == normalize_iin(request.iin)
                and borrower.mobile_phone == bif_phone(request.mobile_phone)
                and borrower.bank_id == request.bank_id
            )
            if not same_borrower:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"По сделке есть заявка BI Finance № {application.id} без ответа банка "
                        "на другого заёмщика (ИИН, телефон или банк). Дождитесь итога: заявка "
                        "закроется сама, если банк не ответит до срока."
                    ),
                )
            if not same_terms:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=(
                        f"По сделке есть заявка BI Finance № {application.id} без ответа банка. "
                        "Повторно её можно отправить только на тех же условиях "
                        f"({application.principal:.0f} ₸, {application.period} мес., "
                        f"взнос {application.initial_fee or 0:.0f} ₸, "
                        f"день платежа {application.payment_day})."
                    ),
                )
            return Order(
                application_id=application.id,
                reference_id=application.reference_id or f"SR-{application.id}",
                principal=terms.credit_amount,
                period=terms.period,
                initial_fee=terms.initial_fee,
                payment_day=request.payment_day,
                object_cost=terms.contract_total,
            )
        return None

    async def _insert_application(
        self,
        provider: InstallmentProvider,
        request: CreateBIFApplicationRequest,
        terms: LoanTerms,
        iin: str,
        phone: str,
    ) -> Order:
        days = provider.config.get("expire_working_days", DEFAULT_EXPIRE_WORKING_DAYS)
        expires_at = add_working_days(datetime.now(UTC), int(days))
        # Committed before the bank call: the orderId the bank gets must stay ours even if
        # this request fails later.
        application_id = await self.repository.committed(
            lambda repo: repo.insert_application(
                client_request_id=request.client_request_id,
                provider_id=provider.id,
                product_id=config_text(provider, "product_code"),
                bank_id=request.bank_id,
                loan_type="credit",
                principal=Decimal(terms.credit_amount),
                period=terms.period,
                created_by=request.created_by,
                iin=iin,
                mobile_phone=phone,
                status=ApplicationStatus.NEW,
                initial_fee=terms.initial_fee,
                payment_day=request.payment_day,
                expires_at=expires_at,
            )
        )
        return Order(
            application_id=application_id,
            reference_id=f"SR-{application_id}",
            principal=terms.credit_amount,
            period=terms.period,
            initial_fee=terms.initial_fee,
            payment_day=request.payment_day,
            object_cost=terms.contract_total,
        )

    async def _send_order(
        self,
        provider: InstallmentProvider,
        order: Order,
        payload: dict[str, Any],
        *,
        repeated: bool,
    ) -> dict[str, Any]:
        """``repeated`` — the bank may already hold this orderId (a repeat or a lost answer)."""
        attempts = 1 + int(provider.config.get("repeat_attempts", 1))
        rejected_token: str | None = None
        attempt = 0
        while True:
            attempt += 1
            token: str | None = None
            try:
                token = await self.tokens.access_token(provider, rejected=rejected_token)
                return await self.client.create_order(
                    provider.base_url, token, payload, timeout_seconds=timeout_seconds(provider)
                )
            except HTTPException as exc:
                # Login failed: this attempt never reached the order endpoint. If an earlier one
                # may have, the application stays unanswered and can go again.
                if repeated:
                    await self._mark_unknown(order, error=str(exc.detail))
                else:
                    await self._mark_failed(order, error=str(exc.detail))
                raise
            except BIFClientError as exc:
                if exc.status_code == status.HTTP_401_UNAUTHORIZED and rejected_token is None:
                    rejected_token = token
                    attempt -= 1
                    continue
                if (
                    repeated
                    and exc.status_code == status.HTTP_409_CONFLICT
                    and isinstance(exc.body, dict)
                    and exc.body.get("appId")
                ):
                    # A repeat of an orderId the bank already took, answered with its appId.
                    # On a first send 409 means another active application of the client.
                    return exc.body
                if exc.maybe_sent:
                    # From here on the bank may hold this orderId.
                    repeated = True
                if exc.maybe_sent and attempt < attempts:
                    await log_event(
                        self.repository,
                        "BIF_APPLY_REPEAT",
                        installment_id=order.application_id,
                        source=InstallmentSource.BIF,
                        payload={"status": exc.status_code, "error": exc.message},
                    )
                    await asyncio.sleep(self.repeat_delay_seconds)
                    continue
                raise await self._order_refused(order, exc, repeated=repeated) from exc

    async def _order_refused(
        self, order: Order, exc: BIFClientError, *, repeated: bool
    ) -> HTTPException:
        """What the manager sees. BI Finance's ``message`` goes to ``detail`` as is."""
        if exc.maybe_sent:
            await self._mark_unknown(order, error=exc.message, answer=exc.body)
            return HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail=APPLY_UNKNOWN_DETAIL
            )
        if exc.status_code == status.HTTP_409_CONFLICT and repeated:
            # The bank already has this orderId but did not tell its appId: the application
            # stays APPLY_UNKNOWN until the bank's statuses can be matched (PLAN.md, вопрос 4).
            await self._mark_unknown(order, error=exc.message, answer=exc.body)
            return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=exc.message)
        await self._mark_failed(order, error=exc.message, answer=exc.body)
        return bank_error(exc)

    async def _app_id_taken(
        self, order: Order, app_id: str, answer: dict[str, Any]
    ) -> HTTPException:
        """The bank answered with an appId another of our applications already holds. Its statuses
        go to that application, so this one can never be tracked: APPLY_FAILED (frees the deal),
        and both ids go to the log for a look with BI Finance."""
        holder = await self.repository.find_application_by_uuid(ProviderCode.BIF, app_id)
        holder_id = holder.id if holder is not None else None
        await log_event(
            self.repository,
            "BIF_APP_ID_TAKEN",
            installment_id=order.application_id,
            source=InstallmentSource.BIF,
            payload={"app_id": app_id, "holder_application_id": holder_id, "response": answer},
        )
        await self.repository.committed(lambda repo: repo.mark_apply_failed(order.application_id))
        return HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=(
                f"BI Finance вернул номер заявки {app_id}, который уже принадлежит нашей заявке "
                f"№ {holder_id}. Заявка № {order.application_id} не отправлена в работу; "
                "передайте оба номера в поддержку."
            ),
        )

    async def _mark_failed(self, order: Order, *, error: str, answer: Any = None) -> None:
        await log_event(
            self.repository,
            "BIF_APPLY_FAILED",
            installment_id=order.application_id,
            source=InstallmentSource.BIF,
            payload={"error": error, "response": answer},
        )
        await self.repository.committed(lambda repo: repo.mark_apply_failed(order.application_id))

    async def _mark_unknown(self, order: Order, *, error: str, answer: Any = None) -> None:
        await log_event(
            self.repository,
            "BIF_APPLY_UNKNOWN",
            installment_id=order.application_id,
            source=InstallmentSource.BIF,
            payload={"error": error, "response": answer},
        )
        await self.repository.committed(lambda repo: repo.mark_apply_unknown(order.application_id))

    # --- manual refund and expiry ---------------------------------------------------

    async def mark_manual_refund(
        self, application_id: int, request: ManualRefundRequest
    ) -> InstallmentApplicationResponse:
        application = await self._require_application(application_id)
        if application.provider_code != ProviderCode.BIF:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Ручная отметка возврата — только BI Finance; возврат Freedom идёт через банк.",
            )
        await self.repository.refund_manual(
            application_id=application_id,
            amount=request.amount,
            comment=request.comment,
            created_by=request.created_by,
            refunded_at=request.refunded_at,
        )
        return await self._require_application(application_id)

    async def expire_applications(self, *, limit: int) -> ExpireResponse:
        result = await self.repository.expire_applications(limit=limit)
        return ExpireResponse.model_validate(result)

    # --- shared checks --------------------------------------------------------------

    async def _require_application(self, application_id: int) -> InstallmentApplicationResponse:
        application = await self.repository.get_application_by_id(application_id)
        if application is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Application id={application_id} was not found.",
            )
        return application

    async def _require_provider(self) -> InstallmentProvider:
        provider = await self.repository.get_provider_by_code(ProviderCode.BIF)
        if provider is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Провайдер BI Finance не настроен или выключен.",
            )
        # The client secret and the borrower's IIN travel to this address.
        if self.app_env == "prod" and not provider.base_url.startswith("https://"):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="BI Finance: на бою адрес шлюза — только https.",
            )
        return provider

    async def _require_webhook_credentials(self) -> None:
        # Without our hook login the bank cannot report statuses: do not send applications.
        if await self.repository.get_provider_webhook_credentials(code=ProviderCode.BIF) is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Не настроен вход BI Finance на наш метод статусов (webhook_username/password).",
            )
