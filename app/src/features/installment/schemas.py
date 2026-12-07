from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, ConfigDict, Field, field_validator, model_validator

from src.schema import BaseSchema

from .openapi_examples import (
    APPLICATION_RESPONSE,
    BIF_CREATE_APPLICATION_REQUEST,
    BIF_LOAN_TERMS_RESPONSE,
    BIF_WEBHOOK_APPROVED,
    BIF_WEBHOOK_ISSUED,
    CREATE_APPLICATION_REQUEST,
    CREATE_APPLICATION_RESPONSE,
    FF_PRODUCTS_RESPONSE,
    MANUAL_REFUND_REQUEST,
    OA_STATS_RESPONSE,
    PROVIDER_PRODUCTS_LIST_RESPONSE,
    SYNC_PRODUCTS_RESPONSE,
    WEBHOOK_ACK_RESPONSE,
    WEBHOOK_APPROVED,
    WEBHOOK_ISSUED,
    WEBHOOK_REJECTED,
)


class FFPrincipalLimits(BaseSchema):
    min: Decimal
    max: Decimal


class FFRepaymentCondition(BaseSchema):
    periods: list[int]
    principal_limits: FFPrincipalLimits

    @model_validator(mode="before")
    @classmethod
    def _flat_limits(cls, data: Any) -> Any:
        # The bank's docs show both {"principal_limits": {"min", "max"}} and
        # {"min", "max"} right in the condition; we always answer with the first.
        if (
            isinstance(data, dict)
            and "principal_limits" not in data
            and "min" in data
            and "max" in data
        ):
            data = {**data, "principal_limits": {"min": data["min"], "max": data["max"]}}
        return data


class FFProduct(BaseSchema):
    product_id: str
    repayment_method: str
    repayment: list[FFRepaymentCondition]

    @model_validator(mode="after")
    def _normalize_method(self) -> FFProduct:
        # The bank's examples spell installment as INSTALMENT; CRM and the
        # catalog use INSTALLMENT.
        method = self.repayment_method.strip().upper()
        self.repayment_method = "INSTALLMENT" if method == "INSTALMENT" else method
        return self


class SyncProductsResponse(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [SYNC_PRODUCTS_RESPONSE]},
    )

    inserted: int
    closed: int
    unchanged: int
    relinked: int = Field(
        default=0, description="Сколько банков перенесено на новую строку продукта"
    )
    orphaned_bank_ids: list[int] = Field(
        default_factory=list,
        description="Банки, чей продукт банк убрал: в рассрочке их не будет, пока не перепривязать",
    )
    ids: list[int]
    banks_created: int = Field(default=0, description="Новых онлайн-банков (программа × срок)")
    banks_updated: int = Field(
        default=0, description="Онлайн-банков с обновлённым названием или лимитом"
    )
    banks_deactivated: int = Field(
        default=0, description="Онлайн-банков выключено: банк убрал программу"
    )
    created_bank_ids: list[int] = Field(default_factory=list)


class ProviderProductResponse(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
    )

    id: int
    provider_code: str
    provider_product_id: str
    period: int
    principal_min: Decimal
    principal_max: Decimal
    repayment_method: str
    tier_index: int
    content_hash: str | None = None
    valid_from: datetime
    valid_to: datetime | None = None
    created_at: datetime


class ProviderProductListResponse(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [PROVIDER_PRODUCTS_LIST_RESPONSE]},
    )

    items: list[ProviderProductResponse]
    total: int


class FFProductsResponse(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [FF_PRODUCTS_RESPONSE]},
    )

    partner_id: str
    name: str
    products: list[FFProduct]


class InstallmentApplicationListResponse(BaseSchema):
    items: list[InstallmentApplicationResponse]
    total: int


class CreateInstallmentApplicationRequest(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [CREATE_APPLICATION_REQUEST]},
    )

    client_request_id: int = Field(
        description="ID ремонта в SR (client_request_tab). ИИН/телефон — отдельно.",
        examples=[2916069],
    )
    provider_code: Literal["FF"] = Field(description="Провайдер рассрочки", examples=["FF"])
    iin: str = Field(
        description="ИИН заёмщика (12 цифр). Может отличаться от владельца заявки на ремонт.",
        examples=["891026301046"],
    )
    mobile_phone: str = Field(
        description="Телефон заёмщика в формате +7...",
        examples=["+77066078118"],
    )
    product_id: str = Field(
        description="product_id из GET /ff/products",
        examples=["SR_MOCK_FACT_12"],
    )
    bank_id: int = Field(
        description="ID online bank_tab, разрешённого для client_request (credit program)",
        examples=[42],
    )
    repayment_method: str = Field(
        description="repayment_method из продукта FF: ANNUITY | EQUAL_INSTALMENTS | INSTALLMENT",
        examples=["INSTALLMENT"],
    )
    loan_type: Literal["installment", "credit"] = Field(
        default="installment",
        description="installment — рассрочка 0%, credit — кредит",
        examples=["installment"],
    )
    principal: Decimal = Field(description="Сумма займа", examples=[1500000])
    period: int = Field(description="Срок, месяцев", examples=[12])
    created_by: int = Field(description="ID пользователя (hunter)", examples=[42])


class CreateBIFApplicationRequest(BaseSchema):
    """BI Finance: заявка на беззалоговый кредит. Номер у банка (orderId) — SR-<id заявки>.

    CRM присылает только сумму займа: срок (12 мес. из каталога) и взнос (сумма договора − займ)
    считает integrations-sr."""

    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [BIF_CREATE_APPLICATION_REQUEST]},
    )

    client_request_id: int = Field(description="ID ремонта в SR (client_request_tab)")
    provider_code: Literal["BIF"] = Field(description="Провайдер рассрочки")
    bank_id: int = Field(description="Онлайн-банк BI Finance из GET /allowed-banks")
    iin: str = Field(description="ИИН заёмщика, 12 цифр")
    mobile_phone: str = Field(
        description="Телефон заёмщика: +77…, 77… или 87…; в BI Finance уходит 77XXXXXXXXX"
    )
    principal: int = Field(
        gt=0,
        description=(
            "Сумма займа, которую выбрал клиент, целое число тенге: ≤ суммы договора и ≤ лимита "
            "BI Finance (GET /bif/loan-terms, max_credit)"
        ),
    )
    period: int | None = Field(
        default=None,
        description="Не нужен: срок BI Finance — из каталога (12 мес.); присланный не учитывается",
    )
    initial_fee: Decimal | None = Field(
        default=None,
        ge=0,
        description=(
            "Не нужен: взнос = сумма договора − займ. Если прислан и не совпадает с расчётом — 400"
        ),
    )
    payment_day: int | None = Field(
        default=None,
        description=("Не нужен: день платежа назначает BI Finance; присланный не учитывается"),
    )
    created_by: int = Field(description="employee_id менеджера")


# Plain assignment, not ``type``: FastAPI reads the discriminator from the Annotated body type.
CreateApplicationRequest = Annotated[
    CreateInstallmentApplicationRequest | CreateBIFApplicationRequest,
    Field(discriminator="provider_code"),
]


class CreateInstallmentApplicationResponse(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [CREATE_APPLICATION_RESPONSE]},
    )

    id: int
    uuid: str
    reference_id: str
    status: str
    redirect_url: str | None = None
    redirect_qr: str | None = Field(
        default=None,
        description="QR-код redirect_url как data:image/svg+xml — рисуется у нас, ссылка не уходит наружу",
    )
    provider_code: str
    contract_total: Decimal | None = Field(default=None, description="BIF: сумма договора сделки")
    credit_amount: Decimal | None = Field(default=None, description="BIF: запрошенный займ")
    initial_fee: Decimal | None = Field(
        default=None, description="BIF: взнос = contract_total − credit_amount"
    )
    top_up: Decimal | None = Field(
        default=None, description="BIF: доплата клиента; при подаче равна initial_fee"
    )
    period: int | None = Field(default=None, description="BIF: срок, мес. (всегда из каталога)")


class InstallmentApplicationResponse(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [APPLICATION_RESPONSE]},
    )

    id: int
    client_request_id: int
    provider_code: str
    uuid: str | None = None
    reference_id: str | None = None
    product_id: str | None = None
    loan_type: str | None = None
    principal: Decimal | None = None
    period: int | None = None
    status: str
    approved_params: dict[str, Any] | None = None
    redirect_url: str | None = None
    created_by: int | None = None
    bank_id: int | None = None
    bank_name: str | None = None
    installment_product_id: int | None = None
    client_request_credit_detail_id: int | None = None
    credit_contract: str | None = None
    issued_at: datetime | None = None
    loan_amount: Decimal | None = Field(
        default=None, description="Сумма займа: одобренная банком, иначе запрошенная"
    )
    refund_type: str | None = Field(default=None, description="REFUND | PARTIAL_REFUND")
    refund_status: str | None = Field(
        default=None, description="REQUESTED — ждём банк; SUCCESS | DECLINE — ответ банка"
    )
    refund_amount: Decimal | None = Field(
        default=None, description="Сколько всего успешно возвращено в банк"
    )
    refund_requested_amount: Decimal | None = None
    refund_requested_by: int | None = None
    refund_requested_at: datetime | None = None
    refund_completed_at: datetime | None = None
    refund_mode: str | None = Field(
        default=None,
        description="BANK — возврат через банк (FF); MANUAL — отметка сотрудника (BIF)",
    )
    refund_comment: str | None = Field(default=None, description="MANUAL: комментарий сотрудника")
    initial_fee: Decimal | None = Field(default=None, description="BIF: первоначальный взнос")
    payment_day: int | None = Field(default=None, description="BIF: день платежа (старые заявки)")
    expires_at: datetime | None = Field(
        default=None, description="BIF: без итога банка к этому моменту заявка станет EXPIRED"
    )
    status_comment: str | None = Field(
        default=None, description="BIF: comment из последнего статуса банка (причина отказа и т.п.)"
    )
    iin: str | None = Field(
        default=None, description="ИИН заёмщика: введённый при подаче, иначе ИИН клиента сделки"
    )
    contract_total: Decimal | None = Field(
        default=None, description="BIF: сумма договора сделки на момент подачи"
    )
    credit_amount: Decimal | None = Field(
        default=None, description="Запрошенный займ (= principal)"
    )
    approved_amount: Decimal | None = Field(
        default=None, description="Одобренная банком сумма (BIF: approvedConditions.amount)"
    )
    top_up: Decimal | None = Field(
        default=None,
        description=(
            "BIF: доплата клиента = contract_total − (approved_amount, иначе credit_amount). "
            "Банк одобрил меньше — доплата растёт, новая заявка не нужна"
        ),
    )
    created_at: datetime
    updated_at: datetime


class BIFLoanTermsResponse(BaseSchema):
    """Что показать в форме BI Finance до подачи: взнос = contract_total − выбранный займ."""

    model_config = ConfigDict(json_schema_extra={"examples": [BIF_LOAN_TERMS_RESPONSE]})

    client_request_id: int
    contract_total: Decimal = Field(description="Сумма договора сделки (с мебелью и техникой)")
    credit_limit: Decimal = Field(description="Лимит займа BI Finance (каталог, principal_max)")
    min_credit: Decimal = Field(description="Минимальный займ (каталог, principal_min)")
    max_credit: Decimal = Field(description="Максимальный займ = min(credit_limit, contract_total)")
    term_months: int = Field(description="Срок займа, мес. (BI Finance — только 12)")


class ApplyInstallmentApplicationRequest(BaseSchema):
    created_by: int = Field(description="ID пользователя (hunter)", examples=[42])


class ApplyInstallmentApplicationResponse(BaseSchema):
    application_id: int
    client_request_credit_detail_id: int


class AllowedBankResponse(BaseSchema):
    bank_id: int
    provider_product_id: str | None = None
    installment_product_id: int | None = None
    period: int | None = None
    principal_min: Decimal | None = None
    principal_max: Decimal | None = None
    repayment_method: str | None = None
    bank_code: str
    bank_name: str
    credit_program_id: int | None = Field(
        default=None, description="Кредитная программа ЖК; у BI Finance нет (банк для любой сделки)"
    )
    provider_code: str | None = Field(default=None, description="FF | BIF")


class AllowedBankListResponse(BaseSchema):
    items: list[AllowedBankResponse]
    total: int


class FFWebhookPayload(BaseSchema):
    model_config = ConfigDict(
        extra="allow",
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={
            "examples": [WEBHOOK_APPROVED, WEBHOOK_REJECTED, WEBHOOK_ISSUED],
        },
    )

    status: str | None = Field(
        default=None,
        description="REJECTED | APPROVED | ALTERNATIVE | ISSUED (нет у хука о возврате)",
        examples=["APPROVED"],
    )
    uuid: str | None = Field(default=None, examples=["fc58a802-ce40-4c8b-9cff-9f11930e1702"])
    reference_id: str | None = Field(default=None, description="Наш id заявки", examples=["1"])
    lead_id: str | None = None
    approved_params: dict[str, Any] | None = None
    loan_type: str | None = Field(default=None, examples=["installment"])
    product: str | None = Field(default=None, examples=["SR_MOCK_FACT_12"])
    redirect_url: str | None = None
    alternative_reason: str | None = Field(default=None, examples=[""])


class CreateInstallmentRefundRequest(BaseSchema):
    refund_type: Literal["REFUND", "PARTIAL_REFUND"] = Field(
        default="REFUND",
        description="REFUND — весь остаток займа (расторжение); PARTIAL_REFUND — часть",
    )
    refund_amount: Decimal | None = Field(
        default=None,
        description="Сумма частичного возврата. Для REFUND не нужна — берётся остаток займа",
    )
    requested_by: int = Field(description="employee_id, кто запускает возврат", examples=[42])


class InstallmentRefundResponse(BaseSchema):
    id: int
    uuid: str
    refund_type: str
    refund_amount: Decimal
    refund_status: str = Field(
        description="REQUESTED — банк принял запрос; итог придёт хуком или сверкой"
    )
    loan_amount: Decimal
    refunded_before: Decimal
    bank_message: str | None = None


class InstallmentRefundWebhookPayload(BaseSchema):
    model_config = ConfigDict(extra="allow")

    uuid: str | None = None
    partner_id: str | None = None
    refund_type: str | None = None
    refund_amount: Decimal | None = None
    covlir_status: str | None = Field(default=None, description="SUCCESS | DECLINE")


class ReconcileResponse(BaseSchema):
    checked: int = Field(description="Сколько заявок взято на сверку")
    polled: int = Field(description="Сколько статусов запрошено у банка")
    changed: int = Field(description="У скольких заявок изменился статус")
    applied: int = Field(description="Сколько выданных заявок записано в сделку")
    expired: int = Field(description="Сколько заявок без ответа банка закрыто как неотправленные")
    refunds: int = Field(default=0, description="По скольким возвратам получен итог из банка")
    errors: int = Field(description="Сколько заявок не удалось сверить")


class WebhookAckResponse(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [WEBHOOK_ACK_RESPONSE]},
    )

    ok: bool = Field(examples=[True])
    status: bool = Field(default=True, examples=[True])


class ManualRefundRequest(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [MANUAL_REFUND_REQUEST]},
    )

    amount: Decimal = Field(gt=0, description="Сумма возврата, ₸")
    comment: str = Field(
        min_length=1, max_length=1000, description="Заявление клиента, платёжка и т.п."
    )
    created_by: int = Field(description="employee_id, кто отмечает возврат")
    refunded_at: date | None = Field(
        default=None, description="Дата возврата (по умолчанию сегодня), не в будущем"
    )


class ExpireResponse(BaseSchema):
    expired: int = Field(description="Сколько заявок закрыто как EXPIRED")
    ids: list[int]


class BIFContractSyncResponse(BaseSchema):
    checked: int = Field(description="Сколько заявок с новыми данными договора взято")
    sent: int = Field(description="Сколько договоров BI Finance принял")
    failed: int = Field(
        description="Сколько не отправлено: отказ банка 400/404 (не повторяется до изменения "
        "данных) или сбой банка (повтор в следующий запуск)"
    )
    skipped: int = Field(description="Сколько не отправлено из-за пустого поля договора")


class BIFWebhookPayload(BaseSchema):
    """Тело статуса BI Finance (ТЗ, раздел 4). Ключи — как присылает банк."""

    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={"examples": [BIF_WEBHOOK_APPROVED, BIF_WEBHOOK_ISSUED]},
    )

    app_id: str = Field(alias="appId", min_length=1, max_length=64)

    @field_validator("app_id", mode="before")
    @classmethod
    def _numeric_app_id(cls, value: Any) -> Any:
        # The ТЗ says string, but a number is the same appId.
        if isinstance(value, int) and not isinstance(value, bool):
            return str(value)
        if isinstance(value, str):
            return value.strip()
        return value

    # Literal, not BIFStatus: the schema is inlined into the route (no $defs to resolve).
    status: Literal["APPROVED", "ISSUED", "REJECTED", "CANCELLED"]
    approved_conditions: dict[str, Any] | None = Field(default=None, alias="approvedConditions")
    comment: str | None = None


class BIFWebhookNotFound(BaseSchema):
    code: Literal["APP_NOT_FOUND"] = "APP_NOT_FOUND"


class InstallmentOAApplication(InstallmentApplicationResponse):
    client_fio: str | None = None
    city_name: str | None = None
    company_name: str | None = None


class InstallmentOAApplicationListResponse(BaseSchema):
    items: list[InstallmentOAApplication]
    total: int = Field(description="Сколько заявок под фильтром без limit/offset")
    limit: int
    offset: int


def _two_places(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"))


# Sums of the stats always with two decimals, as the other money fields ("900000.00").
type Money = Annotated[Decimal, AfterValidator(_two_places)]


class InstallmentStatusStats(BaseSchema):
    status: str
    count: int
    amount: Money


class InstallmentStatsBlock(BaseSchema):
    total_count: int
    total_amount: Money = Field(description="Сумма займов: одобренная банком, иначе запрошенная")
    by_status: list[InstallmentStatusStats]
    issued_count: int = Field(description="Выданы (ISSUED и потом возвращённые REVERSED)")
    issued_amount: Money
    conversion: float = Field(description="Выдано / создано, доля 0–1")
    refunded_count: int
    refunded_amount: Money


class InstallmentProviderStats(InstallmentStatsBlock):
    provider_code: str


class InstallmentStatsResponse(BaseSchema):
    model_config = ConfigDict(
        from_attributes=True,
        validate_by_alias=True,
        validate_by_name=True,
        json_schema_extra={"examples": [OA_STATS_RESPONSE]},
    )

    providers: list[InstallmentProviderStats]
    total: InstallmentStatsBlock
