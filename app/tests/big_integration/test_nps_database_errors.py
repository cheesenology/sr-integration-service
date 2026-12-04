"""``nps-results`` with the real repository: a function error goes through ``map_asyncpg_errors``.

The other nps tests replace the repository; here the fake connection raises, so the path
``StoredProcedureError`` → classification → BIG envelope is the one production takes.
"""

from asyncpg.exceptions import RaiseError
from httpx import AsyncClient

from tests.big_integration.fakes import FakeConnection, _auth, _error, _url

FUNCTION = "rest.bi_nps_results"


async def test_refusal_of_the_function_is_400(client: AsyncClient, db: FakeConnection) -> None:
    db.responses = {FUNCTION: RaiseError("{Дата начала периода позже даты окончания}")}

    response = await client.get(_url("nps-results"), headers=_auth())

    assert response.status_code == 400
    assert response.json() == _error("Дата начала периода позже даты окончания", "INVALID_FIELD")


async def test_raised_text_not_on_the_list_is_500(client: AsyncClient, db: FakeConnection) -> None:
    db.responses = {FUNCTION: RaiseError("{Что-то сломалось у нас}")}

    response = await client.get(_url("nps-results"), headers=_auth())

    assert response.status_code == 500
    assert response.json() == _error("Что-то сломалось у нас", "INTERNAL_ERROR")
