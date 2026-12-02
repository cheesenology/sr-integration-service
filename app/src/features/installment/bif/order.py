"""What goes to BI Finance: the order body, the seller, the phone, and the bank's errors."""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status

from ..repo import DealForApply, InstallmentProvider
from .client import BIFClientError

# ТЗ: repaymentType — всегда "0" (рассрочка 0 %).
BIF_REPAYMENT_TYPE = "0"


@dataclass(slots=True, frozen=True)
class Order:
    """What goes to the bank: from the request, or from the stored application on a repeat."""

    application_id: int
    reference_id: str
    principal: int
    period: int
    initial_fee: Decimal
    payment_day: int


def deal_seller(deal: DealForApply | None) -> dict[str, str]:
    """Who BI Finance pays: the deal company's legal entity from initiator_company_tab."""
    values = {
        "bin": str((deal.seller_bin if deal else None) or "").strip(),
        "name": str((deal.seller_name if deal else None) or "").strip(),
        "iban": str((deal.seller_iban if deal else None) or "").strip(),
    }
    if not all(values.values()) or not re.fullmatch(r"\d{12}", values["bin"]):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "BI Finance: у ТОО сделки не заполнены БИН, название или счёт "
                f"(initiator_company_tab, company_id={deal.company_id if deal else None})."
            ),
        )
    return values


def bif_phone(raw_phone: str) -> str | None:
    """77XXXXXXXXX — the only format BI Finance takes; 8701… and +7 are converted."""
    digits = "".join(symbol for symbol in raw_phone if symbol.isdigit())
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    if len(digits) == 10 and digits.startswith("7"):
        digits = "7" + digits
    if len(digits) != 11 or not digits.startswith("77"):
        return None
    return digits


def build_order_payload(
    provider: InstallmentProvider,
    order: Order,
    *,
    seller: dict[str, str],
    iin: str,
    phone: str,
) -> dict[str, Any]:
    """Body of POST /api/callbacks/mortgage/orders (ТЗ, раздел 3)."""
    initial_fee: int | float = (
        int(order.initial_fee)
        if order.initial_fee == order.initial_fee.to_integral()
        else float(order.initial_fee)
    )
    return {
        "partnerId": order.reference_id,
        # The TEST gateway rejects the order without orderId; the ТЗ only names partnerId.
        "orderId": order.reference_id,
        "orderData": {
            "productCode": config_text(provider, "product_code"),
            "dealerId": config_text(provider, "dealer_id"),
            "sellerBin": seller["bin"],
            "sellerCompany": seller["name"],
            "sellerIban": seller["iban"],
            "person": {"iin": iin, "mobilePhone": phone},
            "loanInfo": {
                "creditAmount": order.principal,
                "creditTerm": order.period,
                "initialFee": initial_fee,
                "paymentDate": str(order.payment_day),
                "repaymentType": BIF_REPAYMENT_TYPE,
            },
            "schemeDefPayment": str(provider.config.get("scheme_def_payment", "0")),
            "isDeferredPrincipal": bool(provider.config.get("is_deferred_principal", False)),
        },
    }


def bank_error(exc: BIFClientError) -> HTTPException:
    message = exc.message or "BI Finance отклонил заявку."
    match exc.status_code:
        case status.HTTP_400_BAD_REQUEST:
            return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=message)
        case status.HTTP_409_CONFLICT:
            return HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"У клиента уже есть активная заявка в BI Finance. {message}".strip(),
            )
        case status.HTTP_403_FORBIDDEN:
            return HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"BI Finance: у нашей учётки нет права создавать заявки. {message}".strip(),
            )
        case status.HTTP_429_TOO_MANY_REQUESTS:
            return HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="BI Finance: слишком частые запросы, повторите через минуту.",
            )
        case _:
            return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=message)


def configured(value: object) -> bool:
    """Not a seed placeholder: REPLACE_ME or a BIN of zeros (03_providers_and_banks.sql)."""
    if not isinstance(value, str) or not value.strip():
        return False
    text = value.strip()
    return "REPLACE_ME" not in text.upper() and set(text) != {"0"}


def config_text(provider: InstallmentProvider, key: str) -> str:
    value = provider.config.get(key)
    if configured(value):
        return str(value).strip()
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"BI Finance: не задан config.{key} провайдера.",
    )
