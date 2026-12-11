"""Which BIG error is the caller's to fix (4xx, do not repeat) and which is ours (5xx, repeat).

A 4xx is given only for a refusal on the closed list below: the text a stored function raised on
purpose (SQLSTATE P0001, primary message in ``{…}``) or a known unique index. Everything else,
including a raised text not on the list, is a 5xx: BI repeats it, and a wrong repeat costs a call,
while a wrong 4xx loses an event. Texts stay as they are; only the status and ``reason`` change.

The same text means different things on different routes («Данный статус не рассмотрен в логике»
is an unknown event status but a status a request cannot be created in), so rules are per route.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from asyncpg.exceptions import PostgresError, UniqueViolationError
from fastapi import status

_RAISE_SQLSTATE = "P0001"

# PHP ``_getBiErrorCode``: a function refusing a BI form or request starts its text with one of
# these; P003 was never on the list, so it reads as P400 like any other text.
PARTNER_ERROR_CODES = frozenset(
    f"P{number:03}" for number in (1, 2, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14)
)
_PARTNER_CODE_ROUTES = frozenset({"request-forms", "get-constructives"})
# The id the caller sent does not read as a number: the cast in the function fails.
_CAST_SQLSTATES = frozenset({"22P02", "22003"})


class Reason(StrEnum):
    INVALID_JSON = "INVALID_JSON"
    FIELD_REQUIRED = "FIELD_REQUIRED"
    INVALID_FIELD = "INVALID_FIELD"
    TOO_MANY_ITEMS = "TOO_MANY_ITEMS"
    NO_REQUEST_ID = "NO_REQUEST_ID"
    REQUEST_CANCELLED = "REQUEST_CANCELLED"
    UNKNOWN_STATUS = "UNKNOWN_STATUS"
    CANCEL_NOT_ALLOWED = "CANCEL_NOT_ALLOWED"
    STATUS_CHANGE_FORBIDDEN = "STATUS_CHANGE_FORBIDDEN"
    STATUS_NOT_ALLOWED = "STATUS_NOT_ALLOWED"
    ONE_ID_ONLY = "ONE_ID_ONLY"
    ZHK_NOT_OPEN = "ZHK_NOT_OPEN"
    ZHK_DELIVERED = "ZHK_DELIVERED"
    WRONG_PACKAGE = "WRONG_PACKAGE"
    WRONG_SELECTION = "WRONG_SELECTION"
    MATERIAL_UNAVAILABLE = "MATERIAL_UNAVAILABLE"
    PRICE_MISMATCH = "PRICE_MISMATCH"
    PRICE_NOT_DEFINED = "PRICE_NOT_DEFINED"
    SPEC_HAS_CLIENT = "SPEC_HAS_CLIENT"
    OTHER_CLIENT = "OTHER_CLIENT"
    FLAT_NOT_FOUND = "FLAT_NOT_FOUND"
    RESIDENT_NOT_FOUND = "RESIDENT_NOT_FOUND"
    NOT_APARTMENT = "NOT_APARTMENT"
    NO_PLANIROVKA = "NO_PLANIROVKA"
    ACTIVE_REQUEST = "ACTIVE_REQUEST"
    PACKAGE_NOT_FOUND = "PACKAGE_NOT_FOUND"
    INTERNAL_ERROR = "INTERNAL_ERROR"
    DATA_ERROR = "DATA_ERROR"
    SERVICE_DISABLED = "SERVICE_DISABLED"
    REFUSED = "REFUSED"


class Route(StrEnum):
    REQUEST_EVENT = "request-event-v3"
    REQUEST_CREATE = "request-create-v3"
    REMONT_PRESET = "remont-preset"
    REPAIR_PACK_PRICES = "repair-pack-prices"
    LOOKUP = "lookup"
    RESIDENT_AGREEMENT = "ddu-resident-agreement-status"
    REQUEST_FORMS = "request-forms"
    NOTIFY_CLIENT = "big-notify-client"
    GET_CONSTRUCTIVES = "get-constructives"
    NPS_RESULTS = "nps-results"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class ErrorOutcome:
    status_code: int
    reason: Reason

    @property
    def is_refusal(self) -> bool:
        return self.status_code < status.HTTP_500_INTERNAL_SERVER_ERROR


def refusal(reason: Reason) -> ErrorOutcome:
    return ErrorOutcome(status.HTTP_400_BAD_REQUEST, reason)


INTERNAL_ERROR = ErrorOutcome(status.HTTP_500_INTERNAL_SERVER_ERROR, Reason.INTERNAL_ERROR)
DATA_ERROR = ErrorOutcome(status.HTTP_500_INTERNAL_SERVER_ERROR, Reason.DATA_ERROR)
SERVICE_DISABLED = ErrorOutcome(status.HTTP_503_SERVICE_UNAVAILABLE, Reason.SERVICE_DISABLED)

type Rule = tuple[re.Pattern[str], ErrorOutcome]


def _rules(outcome: ErrorOutcome, *templates: str) -> list[Rule]:
    """``%`` in a template stands for any text, as in the ``RAISE`` format of the function."""
    return [
        (re.compile(re.escape(template).replace("%", ".*"), re.DOTALL), outcome)
        for template in templates
    ]


# encrypt_phone_book re-raises its own refusal as '% %' (number, sqlerrm): the text arrives with
# the number in front of the braces, so this one rule is matched anywhere in the message.
_BAD_PHONE: list[Rule] = [
    (
        re.compile(r".*\{Попытка использовать некорректный номер телефона .*\}.*", re.DOTALL),
        refusal(Reason.INVALID_FIELD),
    )
]

_ZHK_DELIVERED = _rules(
    refusal(Reason.ZHK_DELIVERED),
    "{Дата сдачи ЖК меньше текущей даты %}",
    "{Дата сдачи ЖК (минус 2 месяца) меньше текущей даты %}",
)

# Prices and areas we have not filled in: our data, not the caller's request.
_PRICE_DATA = _rules(
    DATA_ERROR,
    "{Дата сдачи ЖК не указана%}",
    "{В планировке для корректного расчета цены, необходимо занести площади всех комнат}",
    "{Цена заложенной ЧО не найдена}",
    "{После пересчета цена не найдена на дату %}",
    "{Не занесена площадь комнаты % по планировке %}",
    "{Площадь комнаты % по планировке % не заполнена или равно нулю}",
)

_EVENT_RULES: list[Rule] = [
    *_rules(refusal(Reason.NO_REQUEST_ID), '{Поле "client_request_id" не заполнено [ДДУ]}'),
    *_rules(
        refusal(Reason.FIELD_REQUIRED),
        '{Поле "placementUUID" не заполнено [ДДУ]}',
        '{Поле "status" не заполнено [ДДУ]}',
    ),
    # Every case seen so far is our twin flat after a block move in 1C (the request sits on the
    # other flat_id): our data, so BI keeps the event and repeats it (decision of 04.12.2026).
    *_rules(DATA_ERROR, "{Заявка не найдена [ДДУ]}"),
    *_rules(refusal(Reason.REQUEST_CANCELLED), "{Данная заявка в статусе отказано [ДДУ]}"),
    *_rules(refusal(Reason.UNKNOWN_STATUS), "{Данный статус не рассмотрен в логике [ДДУ]}"),
    # Only the cancel of a request in AGREEMENT/PAID/REMONT reaches this text: the event passes
    # no employee, so the position is empty (upd_client_request_status).
    *_rules(refusal(Reason.CANCEL_NOT_ALLOWED), "{У вас нет прав для перевода в этот статус}"),
    *_rules(
        refusal(Reason.STATUS_CHANGE_FORBIDDEN),
        "{Из статусов ДОГОВОР ЗАКЛЮЧЕН, В РЕМОНТЕ, ОПЛАЧЕНО нельзя переводить на предыдущие "
        "статусы%}",
    ),
    *_rules(
        DATA_ERROR,
        "{Заявка без статуса, обратитесь в SR [ДДУ]}",
        "{Смена статуса запрещена! Данная заявка создана в режиме ручной планировки%}",
        "{Невозможно создать ремонт%}",
    ),
]

_CREATE_RULES: list[Rule] = [
    *_rules(
        refusal(Reason.FIELD_REQUIRED),
        '{Поле "%" не заполнено%}',
        "{preset_material_id не может быть пустым}",
    ),
    *_rules(refusal(Reason.INVALID_FIELD), "{Неверный формат даты: %}"),
    *_BAD_PHONE,
    *_rules(refusal(Reason.ONE_ID_ONLY), "{Должно быть заполнено только одно поле из%}"),
    *_rules(
        refusal(Reason.STATUS_NOT_ALLOWED),
        "{Данный статус не подлежит созданию заявки [ДДУ]}",
        "{Данный статус не рассмотрен в логике [ДДУ]}",
    ),
    *_rules(refusal(Reason.ZHK_NOT_OPEN), "{На этот ЖК еще не открыто}"),
    *_ZHK_DELIVERED,
    *_rules(
        refusal(Reason.WRONG_PACKAGE),
        "{Неверно выбран пакет}",
        "{Не удалось создать заявку, неверный пакет ремонта [ДДУ]}",
        "{Не выбран обязательный пакет наполнения}",
        "{Выбранный пакет не соответствует ЖК для данной планировки}",
        "{Город пакета и планировки не совпадают}",
        "{Для выбранного пакета нет такого типа заявки}",
        "{Укажите тип заявки, ремонт под ключ или материалы под ключ}",
    ),
    *_rules(
        refusal(Reason.WRONG_SELECTION),
        "{Материал % не предусмотрен в данном пакете ремонта}",
        "{В одном конструктиве выбраны несколько наборов в одной комнате}",
        "{В одной группе конструктивов выбраны несколько наборов в одной комнате}",
        "{Список выбранных наборов неуникальна}",
        "{В разных комнатах выбраны двери из разной коллекции или высоты % %}",
    ),
    *_rules(refusal(Reason.MATERIAL_UNAVAILABLE), "{Материал временно недоступен %}"),
    *_rules(
        refusal(Reason.PRICE_MISMATCH),
        "{Вычисленная цена от BIG % не равна цене SR %}",
        "{Вычисленная цена наполнения от BIG % не равна цене наполнения SR %}",
    ),
    *_rules(
        refusal(Reason.PRICE_NOT_DEFINED),
        "{Не удалось создать заявку, цена не определена [ДДУ]}",
    ),
    *_rules(refusal(Reason.SPEC_HAS_CLIENT), "{На спецпроектной заявке уже есть клиент%}"),
    *_rules(refusal(Reason.OTHER_CLIENT), "{Заявка создана на другого клиента [ДДУ]}"),
    *_rules(SERVICE_DISABLED, "{Сервис временно отключен}"),
    *_PRICE_DATA,
]

# The kit list refuses only when the caller asks for it (``is_raise``); otherwise it is empty.
_PRESET_RULES: list[Rule] = [
    *_rules(refusal(Reason.FIELD_REQUIRED), "{ГУИД помещения не может быть пустым}"),
    *_rules(refusal(Reason.NO_PLANIROVKA), "{Нет привязанной планировки}"),
    *_rules(refusal(Reason.ACTIVE_REQUEST), "{По данной планировке у нас уже есть заявка}"),
    *_rules(refusal(Reason.NOT_APARTMENT), "{На данный тип помещения нет предложении, тип: %}"),
    # No CHO prices for a flat with a builder package: our data.
    *_rules(DATA_ERROR, "{Нет записей в таблице по заложенным пакетам}"),
    *_rules(SERVICE_DISABLED, "{Данный сервис отключен}"),
    *_ZHK_DELIVERED,
    *_PRICE_DATA,
]

_REPAIR_PACK_RULES: list[Rule] = [
    *_rules(refusal(Reason.FIELD_REQUIRED), "{ГУИД помещения не может быть пустым}"),
    *_rules(refusal(Reason.FLAT_NOT_FOUND), "{Помещение не найдено}"),
    *_rules(
        refusal(Reason.NOT_APARTMENT),
        "{Пакеты ЧО доступны только для типа помещения - Квартира}",
        "{На данный тип помещения нет предложении, тип: %}",
    ),
    *_rules(refusal(Reason.NO_PLANIROVKA), "{Нет привязанной планировки}"),
    *_rules(
        refusal(Reason.ACTIVE_REQUEST),
        "{По данному помещению есть активная заявка}",
        "{По данной планировке у нас уже есть заявка}",
    ),
    *_rules(DATA_ERROR, "{Нет записей в таблице по заложенным пакетам}"),
    *_ZHK_DELIVERED,
    *_PRICE_DATA,
]

_LOOKUP_RULES: list[Rule] = _rules(
    refusal(Reason.REQUEST_CANCELLED),
    "{Заявка в статусе отказано}",
)

_RESIDENT_AGREEMENT_RULES: list[Rule] = [
    *_rules(refusal(Reason.FIELD_REQUIRED), "{block_guid is empty}", "{payload_json is null}"),
    *_rules(refusal(Reason.RESIDENT_NOT_FOUND), "{resident not found by guid %}"),
]

_FORMS_RULES: list[Rule] = [
    *_rules(
        refusal(Reason.FIELD_REQUIRED),
        "{ФИО не может быть пустым}",
        "{Телефон не может быть пустым}",
        "{Источник лида не может быть пустым}",
        "{Основной номер телефона не может быть пустым}",
    ),
    *_rules(
        refusal(Reason.INVALID_FIELD),
        "{Основной номер может быть только один}",
        "{Неверный источник лида}",
    ),
    *_BAD_PHONE,
    *_rules(SERVICE_DISABLED, "{Ведутся технические работы}"),
]

_NPS_RULES: list[Rule] = _rules(
    refusal(Reason.INVALID_FIELD),
    "{Дата начала периода позже даты окончания}",
    "{Укажите обе даты периода или ни одной}",
)

_RULES: dict[Route, list[Rule]] = {
    Route.REQUEST_EVENT: _EVENT_RULES,
    Route.REQUEST_CREATE: _CREATE_RULES,
    Route.REMONT_PRESET: _PRESET_RULES,
    Route.REPAIR_PACK_PRICES: _REPAIR_PACK_RULES,
    Route.LOOKUP: _LOOKUP_RULES,
    Route.RESIDENT_AGREEMENT: _RESIDENT_AGREEMENT_RULES,
    Route.REQUEST_FORMS: _FORMS_RULES,
    Route.NOTIFY_CLIENT: _BAD_PHONE,
    Route.GET_CONSTRUCTIVES: [],
    Route.NPS_RESULTS: _NPS_RULES,
    Route.OTHER: [],
}


def classify_database_error(exc: BaseException, route: Route) -> ErrorOutcome:
    """The status and reason for a failed call; the error is the one the repository raised."""
    known = getattr(exc, "outcome", None)
    if isinstance(known, ErrorOutcome):
        return known
    cause = _postgres_error(exc)
    if cause is None:
        return INTERNAL_ERROR
    if isinstance(cause, UniqueViolationError):
        # A second create of the same flat that raced the first one: the function checks without a
        # lock. A repeat finds the request and answers 200 with its number (same IIN) or refuses
        # with OTHER_CLIENT, so this must stay a 5xx that BI repeats.
        return INTERNAL_ERROR
    # Only the cast of the bound argument itself: inside the function it would carry a CONTEXT.
    if route is Route.GET_CONSTRUCTIVES and cause.sqlstate in _CAST_SQLSTATES and not cause.context:
        return refusal(Reason.INVALID_FIELD)
    if cause.sqlstate != _RAISE_SQLSTATE or not cause.args:
        return INTERNAL_ERROR
    return classify_raised_text(str(cause.args[0]), route)


def classify_raised_text(primary_message: str, route: Route) -> ErrorOutcome:
    """The outcome for the primary message of a ``RAISE``; DETAIL and CONTEXT are not looked at."""
    text = primary_message.strip()
    if route in _PARTNER_CODE_ROUTES and text[1:5] in PARTNER_ERROR_CODES and text.startswith("{"):
        return refusal(Reason.REFUSED)
    for pattern, outcome in _RULES[route]:
        if pattern.fullmatch(text):
            return outcome
    return INTERNAL_ERROR


def rule_templates(route: Route) -> Iterable[str]:
    """The patterns of one route, for tests and for the list given to BI."""
    return (pattern.pattern for pattern, _ in _RULES[route])


def _postgres_error(exc: BaseException) -> PostgresError | None:
    cause: BaseException | None = exc
    seen: set[int] = set()
    while cause is not None and id(cause) not in seen:
        if isinstance(cause, PostgresError):
            return cause
        seen.add(id(cause))
        cause = cause.__cause__
    return None
