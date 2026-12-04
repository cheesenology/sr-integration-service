"""Which error is a refusal (4xx, BI does not repeat) and which is ours (5xx, BI repeats).

The golden set is every distinct error text the production log had for these routes over
19.10–23.11.2026 (``docs/exports/2026-11/bi-integration-calls/pg_ddu_errors_2026-11-23.txt``).
"""

import pytest
from asyncpg.exceptions import (
    InvalidTextRepresentationError,
    RaiseError,
    UndefinedColumnError,
    UniqueViolationError,
)

from src.features.big_integration.error_reasons import (
    ErrorOutcome,
    Reason,
    Route,
    classify_database_error,
    refusal,
)
from src.features.big_integration.errors import BigIntegrationDatabaseError


def _raised(text: str) -> RaiseError:
    return RaiseError(text)


def _unique(constraint: str) -> UniqueViolationError:
    error = UniqueViolationError(f'duplicate key value violates unique constraint "{constraint}"')
    error.constraint_name = constraint
    return error


def _wrapped(cause: BaseException) -> BigIntegrationDatabaseError:
    """As a repository raises it: the database error is the ``__cause__``."""
    try:
        raise BigIntegrationDatabaseError("text") from cause
    except BigIntegrationDatabaseError as exc:
        return exc


GOLDEN = [
    (
        Route.REQUEST_CREATE,
        "{Вычисленная цена от BIG 4500000 не равна цене SR <NULL>}",
        400,
        "PRICE_MISMATCH",
    ),
    (
        Route.REQUEST_CREATE,
        "{Вычисленная цена от BIG 4500000 не равна цене SR 4400000}",
        400,
        "PRICE_MISMATCH",
    ),
    (Route.REQUEST_CREATE, "{Заявка создана на другого клиента [ДДУ]}", 400, "OTHER_CLIENT"),
    (
        Route.REQUEST_CREATE,
        "{На спецпроектной заявке уже есть клиент. Отмените заявку/бронь для снятия клиента с "
        "заявки [ДДУ]}",
        400,
        "SPEC_HAS_CLIENT",
    ),
    (Route.REQUEST_CREATE, "{Неверно выбран пакет}", 400, "WRONG_PACKAGE"),
    (Route.REQUEST_CREATE, "T1 ОТКАТ: тест ничего не сохранил", 500, "INTERNAL_ERROR"),
    (Route.REMONT_PRESET, "{Нет привязанной планировки}", 400, "NO_PLANIROVKA"),
    (Route.REMONT_PRESET, "{По данной планировке у нас уже есть заявка}", 400, "ACTIVE_REQUEST"),
    (
        Route.REMONT_PRESET,
        "{Дата сдачи ЖК (минус 2 месяца) меньше текущей даты 01.11.2026}",
        400,
        "ZHK_DELIVERED",
    ),
    (Route.REMONT_PRESET, "{Данный сервис отключен}", 503, "SERVICE_DISABLED"),
    (Route.REQUEST_EVENT, "{Данная заявка в статусе отказано [ДДУ]}", 400, "REQUEST_CANCELLED"),
    (Route.REQUEST_EVENT, "{Данный статус не рассмотрен в логике [ДДУ]}", 400, "UNKNOWN_STATUS"),
    (Route.REQUEST_EVENT, "{Заявка не найдена [ДДУ]}", 500, "DATA_ERROR"),
    (Route.REQUEST_EVENT, '{Поле "client_request_id" не заполнено [ДДУ]}', 400, "NO_REQUEST_ID"),
    (Route.REQUEST_EVENT, "{У вас нет прав для перевода в этот статус}", 400, "CANCEL_NOT_ALLOWED"),
    # Raised by an old version of the event function, gone since 20.10: no longer a refusal.
    (
        Route.REQUEST_EVENT,
        "{Данный ремонт уже принят в работу, отменить невозможно. Обратитесь в SR [ДДУ]}",
        500,
        "INTERNAL_ERROR",
    ),
]


@pytest.mark.parametrize(("route", "text", "status_code", "reason"), GOLDEN)
def test_production_errors_get_the_documented_outcome(
    route: Route, text: str, status_code: int, reason: str
) -> None:
    outcome = classify_database_error(_wrapped(_raised(text)), route)

    assert outcome == ErrorOutcome(status_code, Reason(reason))


@pytest.mark.parametrize(
    ("route", "error"),
    [
        (Route.REQUEST_EVENT, UndefinedColumnError("column r.error_text does not exist")),
        (Route.REQUEST_CREATE, InvalidTextRepresentationError("invalid regular expression")),
        (Route.REQUEST_EVENT, RaiseError("tuple concurrently updated")),
    ],
)
def test_production_failures_are_ours(route: Route, error: Exception) -> None:
    assert classify_database_error(_wrapped(error), route).reason is Reason.INTERNAL_ERROR


def test_same_text_means_different_things_on_different_routes() -> None:
    text = "{Данный статус не рассмотрен в логике [ДДУ]}"

    assert (
        classify_database_error(_raised(text), Route.REQUEST_EVENT).reason is Reason.UNKNOWN_STATUS
    )
    assert (
        classify_database_error(_raised(text), Route.REQUEST_CREATE).reason
        is Reason.STATUS_NOT_ALLOWED
    )


def test_unknown_raised_text_is_a_failure() -> None:
    """A refusal we have not put on the list is repeated by BI rather than lost."""
    outcome = classify_database_error(
        _raised("{Система не смогла определить склад}"), Route.REQUEST_EVENT
    )

    assert outcome == ErrorOutcome(500, Reason.INTERNAL_ERROR)


def test_braces_outside_the_primary_message_do_not_make_a_refusal() -> None:
    error = UndefinedColumnError("column x does not exist")
    error.context = "PL/pgSQL function f() line 1 at RAISE {Заявка не найдена [ДДУ]}"

    assert classify_database_error(error, Route.REQUEST_EVENT).reason is Reason.INTERNAL_ERROR


def test_braced_text_with_another_sqlstate_is_a_failure() -> None:
    error = InvalidTextRepresentationError("{Заявка не найдена [ДДУ]}")

    assert classify_database_error(error, Route.REQUEST_EVENT).reason is Reason.INTERNAL_ERROR


@pytest.mark.parametrize(
    "constraint", ["crm_deal_tab_idx1", "client_request_tab_idx21", "client_request_tab_pkey"]
)
def test_unique_violation_is_ours_so_a_racing_repeat_is_retried(constraint: str) -> None:
    """A repeat of a create that raced the first one hits the index (no lock in the function).
    As a 4xx BI would stop and never learn the number; as a 5xx the next repeat gets 200 with it."""
    assert (
        classify_database_error(_unique(constraint), Route.REQUEST_CREATE).reason
        is Reason.INTERNAL_ERROR
    )


def test_missing_builder_package_prices_are_our_data() -> None:
    text = "{Нет записей в таблице по заложенным пакетам}"

    for route in (Route.REMONT_PRESET, Route.REPAIR_PACK_PRICES):
        assert classify_database_error(_raised(text), route).reason is Reason.DATA_ERROR


def test_phone_refusal_wrapped_with_the_number_is_found() -> None:
    """encrypt_phone_book re-raises '% %' (number, sqlerrm): the number comes before the braces."""
    text = "8700 {Попытка использовать некорректный номер телефона 8700}"

    for route in (Route.REQUEST_CREATE, Route.REQUEST_FORMS, Route.NOTIFY_CLIENT):
        assert classify_database_error(_raised(text), route) == refusal(Reason.INVALID_FIELD)


@pytest.mark.parametrize(
    ("text", "reason"),
    [("{P001 Текст}", "REFUSED"), ("{P014}", "REFUSED"), ("{P003 Текст}", "INTERNAL_ERROR")],
)
def test_partner_codes_are_refusals_only_on_routes_that_give_them(text: str, reason: str) -> None:
    assert classify_database_error(_raised(text), Route.REQUEST_FORMS).reason is Reason(reason)
    assert (
        classify_database_error(_raised(text), Route.REQUEST_EVENT).reason is Reason.INTERNAL_ERROR
    )


def test_cast_of_the_callers_id_is_a_refusal_on_get_constructives() -> None:
    error = InvalidTextRepresentationError('invalid input syntax for type integer: "x"')

    assert classify_database_error(error, Route.GET_CONSTRUCTIVES) == refusal(Reason.INVALID_FIELD)
    assert classify_database_error(error, Route.LOOKUP).reason is Reason.INTERNAL_ERROR


def test_cast_inside_the_function_is_ours_on_get_constructives() -> None:
    error = InvalidTextRepresentationError('invalid input syntax for type integer: "x"')
    error.context = "PL/pgSQL function rest.bi_get_client_request_material_json(integer) line 5"

    assert classify_database_error(error, Route.GET_CONSTRUCTIVES).reason is Reason.INTERNAL_ERROR


def test_outcome_set_in_python_wins() -> None:
    error = BigIntegrationDatabaseError("bad encoding", outcome=refusal(Reason.INVALID_JSON))

    assert classify_database_error(error, Route.OTHER) == refusal(Reason.INVALID_JSON)


def test_error_made_in_python_without_outcome_is_a_failure() -> None:
    error = BigIntegrationDatabaseError("Пустой ответ от rest.ddu__request_event_v3")

    assert classify_database_error(error, Route.REQUEST_EVENT).reason is Reason.INTERNAL_ERROR
