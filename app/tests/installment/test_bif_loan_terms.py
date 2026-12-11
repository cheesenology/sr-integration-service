"""BI Finance: the loan against the contract total — initial fee, term, limits, the form preview."""

import json
from dataclasses import replace
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from src.features.installment.auth import InstallmentBasicAuthDep
from src.features.installment.bif.client import BIFToken
from src.features.installment.bif.service import BIFService
from src.features.installment.deps import get_bif_service
from src.features.installment.repo import InstallmentRepository
from src.main import app
from tests.installment.bif_fakes import (
    PROVIDER,
    application,
    bif_request,
    catalog_row,
    deal,
    repository,
)


def _service(repo: MagicMock) -> BIFService:
    client = MagicMock()
    client.issue_token = AsyncMock(return_value=BIFToken("access-1", "refresh-1", 600))
    client.access_token_expires_at = MagicMock(return_value=None)
    client.create_order = AsyncMock(return_value={"code": "SUCCESS", "appId": "1042"})
    return BIFService(repo, client, "stage", repeat_delay_seconds=0)


def _repo_with_contract(total: Decimal | None) -> MagicMock:
    repo = repository()
    repo.get_deal_for_apply = AsyncMock(return_value=deal(contract_total=total))
    return repo


# --- create ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_initial_fee_is_contract_total_minus_loan_and_term_is_12():
    repo = _repo_with_contract(Decimal("5000000.00"))
    svc = _service(repo)

    answer = await svc.create_application(bif_request(principal=1000000, period=24))

    loan = svc.client.create_order.await_args.args[2]["orderData"]["loanInfo"]
    assert loan["creditAmount"] == 1000000
    assert loan["initialFee"] == 4000000
    assert loan["creditTerm"] == 12
    assert loan["repaymentType"] == "1"
    insert = repo.insert_application.await_args.kwargs
    assert insert["principal"] == Decimal(1000000)
    assert insert["initial_fee"] == Decimal(4000000)
    assert insert["period"] == 12
    assert answer.contract_total == Decimal(5000000)
    assert answer.credit_amount == Decimal(1000000)
    assert answer.initial_fee == Decimal(4000000)
    assert answer.top_up == Decimal(4000000)
    assert answer.period == 12


@pytest.mark.asyncio
async def test_repayment_type_without_config_is_equal_principal_shares():
    repo = _repo_with_contract(Decimal(5000000))
    config = {k: v for k, v in PROVIDER.config.items() if k != "repayment_type"}
    repo.get_provider_by_code = AsyncMock(return_value=replace(PROVIDER, config=config))
    svc = _service(repo)

    await svc.create_application(bif_request())

    assert svc.client.create_order.await_args.args[2]["orderData"]["loanInfo"]["repaymentType"] == (
        "1"
    )


@pytest.mark.asyncio
async def test_object_cost_is_the_contract_total():
    svc = _service(_repo_with_contract(Decimal("5000000.00")))

    await svc.create_application(bif_request(principal=1000000))

    loan = svc.client.create_order.await_args.args[2]["orderData"]["loanInfo"]
    assert (loan["objectCost"], loan["creditAmount"], loan["initialFee"]) == (
        5000000,
        1000000,
        4000000,
    )


@pytest.mark.asyncio
async def test_no_repair_address_is_400():
    repo = repository()
    repo.get_deal_for_apply = AsyncMock(return_value=deal(repair_address=" "))
    svc = _service(repo)

    with pytest.raises(HTTPException) as exc:
        await svc.create_application(bif_request())

    assert exc.value.status_code == 400
    assert "адреса объекта ремонта" in exc.value.detail
    repo.insert_application.assert_not_awaited()


NEW_CODE = "bezzalogovyy-kredit-big-park"


@pytest.mark.asyncio
async def test_new_product_code_in_config_and_catalog_works():
    repo = _repo_with_contract(Decimal(5000000))
    repo.get_provider_by_code = AsyncMock(
        return_value=replace(PROVIDER, config={**PROVIDER.config, "product_code": NEW_CODE})
    )
    repo.list_provider_products = AsyncMock(
        return_value=[catalog_row(provider_product_id=NEW_CODE)]
    )
    svc = _service(repo)

    terms = await svc.get_loan_terms(3041810)
    await svc.create_application(bif_request())

    assert terms.max_credit == Decimal(4300000)
    assert repo.insert_application.await_args.kwargs["product_id"] == NEW_CODE
    assert svc.client.create_order.await_args.args[2]["orderData"]["productCode"] == NEW_CODE


@pytest.mark.asyncio
async def test_new_product_code_only_in_config_is_503():
    repo = _repo_with_contract(Decimal(5000000))
    repo.get_provider_by_code = AsyncMock(
        return_value=replace(PROVIDER, config={**PROVIDER.config, "product_code": NEW_CODE})
    )
    svc = _service(repo)

    with pytest.raises(HTTPException) as exc:
        await svc.get_loan_terms(3041810)

    assert exc.value.status_code == 503
    assert NEW_CODE in exc.value.detail


@pytest.mark.asyncio
async def test_loan_equal_to_contract_total_means_zero_fee():
    svc = _service(_repo_with_contract(Decimal(2500000)))

    answer = await svc.create_application(bif_request(principal=2500000))

    assert answer.initial_fee == Decimal(0)
    assert svc.client.create_order.await_args.args[2]["orderData"]["loanInfo"]["initialFee"] == 0


@pytest.mark.asyncio
async def test_loan_over_contract_total_is_400():
    repo = _repo_with_contract(Decimal(800000))
    svc = _service(repo)

    with pytest.raises(HTTPException) as exc:
        await svc.create_application(bif_request(principal=1000000))

    assert exc.value.status_code == 400
    assert exc.value.detail == "Сумма займа 1 000 000 ₸ больше суммы договора 800 000 ₸."
    repo.insert_application.assert_not_awaited()
    svc.client.create_order.assert_not_awaited()


@pytest.mark.asyncio
async def test_loan_over_bif_limit_is_400():
    repo = _repo_with_contract(Decimal(10000000))
    svc = _service(repo)

    with pytest.raises(HTTPException) as exc:
        await svc.create_application(bif_request(principal=4300001))

    assert exc.value.status_code == 400
    assert exc.value.detail == "Сумма займа 4 300 001 ₸ больше лимита BI Finance 4 300 000 ₸."
    repo.insert_application.assert_not_awaited()


@pytest.mark.asyncio
async def test_limit_comes_from_the_catalog():
    repo = _repo_with_contract(Decimal(10000000))
    repo.list_provider_products = AsyncMock(
        return_value=[catalog_row(principal_max=Decimal(2000000))]
    )
    svc = _service(repo)

    with pytest.raises(HTTPException) as exc:
        await svc.create_application(bif_request(principal=2500000))

    assert exc.value.status_code == 400
    assert "лимита BI Finance 2 000 000 ₸" in exc.value.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("total", [None, Decimal(0)])
async def test_no_contract_total_is_400(total):
    repo = _repo_with_contract(total)
    svc = _service(repo)

    with pytest.raises(HTTPException) as exc:
        await svc.create_application(bif_request())

    assert exc.value.status_code == 400
    assert exc.value.detail.startswith("Сумма договора по сделке не найдена или равна 0")
    repo.insert_application.assert_not_awaited()


@pytest.mark.asyncio
async def test_sent_initial_fee_that_differs_is_400():
    repo = _repo_with_contract(Decimal(5000000))
    svc = _service(repo)

    with pytest.raises(HTTPException) as exc:
        await svc.create_application(bif_request(principal=1000000, initial_fee=Decimal(0)))

    assert exc.value.status_code == 400
    assert "= 4 000 000 ₸" in exc.value.detail
    repo.insert_application.assert_not_awaited()


@pytest.mark.asyncio
async def test_sent_initial_fee_that_matches_is_accepted():
    svc = _service(_repo_with_contract(Decimal(5000000)))

    answer = await svc.create_application(
        bif_request(principal=1000000, initial_fee=Decimal(4000000))
    )

    assert answer.initial_fee == Decimal(4000000)


@pytest.mark.asyncio
async def test_no_catalog_row_of_the_product_is_503():
    repo = _repo_with_contract(Decimal(5000000))
    repo.list_provider_products = AsyncMock(return_value=[catalog_row(provider_product_id="other")])
    svc = _service(repo)

    with pytest.raises(HTTPException) as exc:
        await svc.create_application(bif_request())

    assert exc.value.status_code == 503
    repo.insert_application.assert_not_awaited()


@pytest.mark.asyncio
async def test_repeat_of_unanswered_application_compares_the_computed_fee():
    repo = _repo_with_contract(Decimal(5000000))
    repo.get_applications_by_client_request = AsyncMock(
        return_value=[
            application(
                id=21,
                uuid=None,
                reference_id="SR-21",
                status="APPLY_UNKNOWN",
                initial_fee=Decimal(4000000),
            )
        ]
    )
    svc = _service(repo)

    await svc.create_application(bif_request(principal=1000000))

    repo.insert_application.assert_not_awaited()
    loan = svc.client.create_order.await_args.args[2]["orderData"]["loanInfo"]
    assert loan["initialFee"] == 4000000


# --- stored application: approved less --------------------------------------------


@pytest.mark.asyncio
async def test_application_carries_approved_amount_and_top_up_from_the_view():
    """The bank approved 900 000 of 1 000 000: no new application, the client pays the rest."""
    row = {
        **application(status="APPROVED").model_dump(),
        "approved_params": json.dumps({"amount": 900000, "principal": 900000, "period": 12}),
        "contract_total": Decimal("5000000.00"),
        "credit_amount": Decimal("1000000.00"),
        "initial_fee": Decimal("4000000.00"),
        "approved_amount": Decimal("900000.00"),
        "top_up": Decimal("4100000.00"),
        "loan_amount": Decimal("900000.00"),
    }
    repo = InstallmentRepository(connection=MagicMock())
    repo.call_sp = AsyncMock(return_value=[row])

    stored = await repo.get_application_by_id(15)

    assert stored is not None
    assert (stored.contract_total, stored.credit_amount, stored.approved_amount) == (
        Decimal(5000000),
        Decimal(1000000),
        Decimal(900000),
    )
    assert stored.initial_fee == Decimal(4000000)
    assert stored.top_up == Decimal(4100000)


# --- form preview -----------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("total", "max_credit"),
    [(Decimal(10000000), Decimal(4300000)), (Decimal(2000000), Decimal(2000000))],
)
async def test_loan_terms_cap_the_loan_by_limit_and_contract(total, max_credit):
    svc = _service(_repo_with_contract(total))

    terms = await svc.get_loan_terms(3041810)

    assert terms.contract_total == total
    assert terms.credit_limit == Decimal(4300000)
    assert terms.max_credit == max_credit
    assert terms.term_months == 12


@pytest.mark.asyncio
async def test_loan_terms_of_unknown_deal_is_404():
    repo = repository()
    repo.get_deal_for_apply = AsyncMock(return_value=None)

    with pytest.raises(HTTPException) as exc:
        await _service(repo).get_loan_terms(1)

    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_loan_terms_without_contract_total_is_400():
    with pytest.raises(HTTPException) as exc:
        await _service(_repo_with_contract(Decimal(0))).get_loan_terms(3041810)

    assert exc.value.status_code == 400


def test_loan_terms_route():
    basic_auth = InstallmentBasicAuthDep.__metadata__[0].dependency
    app.dependency_overrides[basic_auth] = lambda: None
    app.dependency_overrides[get_bif_service] = lambda: _service(
        _repo_with_contract(Decimal("5000000.00"))
    )
    try:
        response = TestClient(app).get(
            "/api/v1/installment/ff/bif/loan-terms", params={"client_request_id": 3041810}
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200
    assert response.json() == {
        "client_request_id": 3041810,
        "contract_total": "5000000.00",
        "credit_limit": "4300000",
        "min_credit": "1.00",
        "max_credit": "4300000",
        "term_months": 12,
    }
