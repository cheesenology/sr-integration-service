"""What goes to BI Finance: the order body, the seller, the phone, and the bank's errors."""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from fastapi import HTTPException, status

from ..repo import DealForApply, InstallmentProvider
from .client import BIFClientError


@dataclass(slots=True, frozen=True)
class Order:
    """What goes to the bank: from the request, or from the stored application on a repeat."""

    application_id: int
    reference_id: str
    principal: int
    period: int
    initial_fee: Decimal
    object_cost: Decimal


def deal_seller(deal: DealForApply | None) -> dict[str, str]:
    """Who BI Finance pays: the deal company's legal entity from initiator_company_tab and the
    BIK of that account's bank (bank_account_tab by the account number)."""
    values = {
        "bin": str((deal.seller_bin if deal else None) or "").strip(),
        "name": str((deal.seller_name if deal else None) or "").strip(),
        "iban": str((deal.seller_iban if deal else None) or "").strip(),
        "bik": str((deal.seller_bik if deal else None) or "").strip(),
    }
    if not all(values.values()) or not re.fullmatch(r"\d{12}", values["bin"]):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "BI Finance: у ТОО сделки не заполнены БИН, название, счёт или БИК банка "
                "(initiator_company_tab; БИК — bank_account_tab по этому счёту), "
                f"company_id={deal.company_id if deal else None}."
            ),
        )
    return values


def deal_repair_address(deal: DealForApply | None) -> str:
    """The flat under repair: the deal's ЖК address and flat number (installment__client_request_get_for_apply)."""
    address = str((deal.repair_address if deal else None) or "").strip()
    if not address:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "У сделки нет адреса объекта ремонта: укажите ЖК (с адресом) и номер квартиры."
            ),
        )
    return address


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
    repair_address: str,
) -> dict[str, Any]:
    """Body of POST /api/callbacks/mortgage/orders: the bank's sample of 03.12.2026 (the ТЗ is
    out of date — it names the number partnerId and has no BIK, object cost or address)."""
    return {
        "orderId": order.reference_id,
        "orderData": {
            "dealerId": config_text(provider, "dealer_id"),
            "sellerBin": seller["bin"],
            "sellerCompany": seller["name"],
            # The gateway validates sellerBic (400 sellerRequisitesComplete); the sample of 03.12 said sellerBik.
            "sellerBic": seller["bik"],
            "sellerIban": seller["iban"],
            "productCode": config_text(provider, "product_code"),
            "additionalInformation": "",
            "person": {"iin": iin, "mobilePhone": phone},
            "loanInfo": {
                "objectCost": _amount(order.object_cost),
                "creditAmount": order.principal,
                "initialFee": _amount(order.initial_fee),
                "creditTerm": order.period,
                # "1" — equal principal shares (differentiated); the bank asked for it always (09.12.2026).
                "repaymentType": str(provider.config.get("repayment_type", "1")),
            },
            # No Kazakh address in our data (08_bif_order_seller_bik_address.sql).
            "repairAddress": {"addressKaz": "", "addressRu": repair_address},
            "isDeferredPrincipal": bool(provider.config.get("is_deferred_principal", False)),
            "schemeDefPayment": str(provider.config.get("scheme_def_payment", "0")),
        },
    }


def _amount(value: Decimal) -> int | float:
    return int(value) if value == value.to_integral() else float(value)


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
