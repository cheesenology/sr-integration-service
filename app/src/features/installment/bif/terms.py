"""BI Finance loan terms: the loan the client chose against the deal's contract total.

The client picks the loan; the initial fee is the rest of the contract (contract total − loan).
The limit and the only term come from the BIF row of the provider catalog. If the bank approves
less, nothing is sent again: the client tops up contract total − approved amount (the view
``installment_application_view.top_up``).
"""

from dataclasses import dataclass
from decimal import Decimal

from fastapi import HTTPException, status


@dataclass(slots=True, frozen=True)
class BIFProduct:
    """Current BIF row of ``installment_provider_product_tab``."""

    period: int
    principal_min: Decimal
    principal_max: Decimal


@dataclass(slots=True, frozen=True)
class LoanTerms:
    contract_total: Decimal
    credit_amount: int
    initial_fee: Decimal
    period: int


def catalog_product(rows: list[dict], product_code: str) -> BIFProduct:
    """The catalog row of the configured product (the DB checks the same row on insert)."""
    for row in rows:
        if str(row.get("provider_product_id") or "").strip() == product_code:
            return BIFProduct(
                period=int(row["period"]),
                principal_min=Decimal(str(row["principal_min"])),
                principal_max=Decimal(str(row["principal_max"])),
            )
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=f"BI Finance: в каталоге продуктов нет действующей строки «{product_code}».",
    )


def require_contract_total(contract_total: Decimal | None) -> Decimal:
    if contract_total is None or contract_total <= 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                "Сумма договора по сделке не найдена или равна 0: взнос BI Finance считается "
                "от неё. Проверьте цены в сделке."
            ),
        )
    return contract_total


def max_credit(contract_total: Decimal, product: BIFProduct) -> Decimal:
    return min(contract_total, product.principal_max)


def loan_terms(
    contract_total: Decimal | None, credit_amount: int, product: BIFProduct
) -> LoanTerms:
    total = require_contract_total(contract_total)
    if credit_amount > total:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(f"Сумма займа {_tenge(credit_amount)} больше суммы договора {_tenge(total)}."),
        )
    if credit_amount > product.principal_max:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Сумма займа {_tenge(credit_amount)} больше лимита BI Finance "
                f"{_tenge(product.principal_max)}."
            ),
        )
    if credit_amount < product.principal_min:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Сумма займа {_tenge(credit_amount)} меньше минимума BI Finance "
                f"{_tenge(product.principal_min)}."
            ),
        )
    return LoanTerms(
        contract_total=total,
        credit_amount=credit_amount,
        initial_fee=total - credit_amount,
        period=product.period,
    )


def check_sent_initial_fee(sent: Decimal | None, terms: LoanTerms) -> None:
    """CRM may still send the fee it showed: a different one means the contract changed since."""
    if sent is not None and sent != terms.initial_fee:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Первоначальный взнос {_tenge(sent)} не совпадает с расчётом: сумма договора "
                f"{_tenge(terms.contract_total)} − займ {_tenge(terms.credit_amount)} = "
                f"{_tenge(terms.initial_fee)}. Обновите форму."
            ),
        )


def _tenge(value: Decimal | int) -> str:
    return f"{value:,.0f} ₸".replace(",", " ")
