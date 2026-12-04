from asyncpg.exceptions import PostgresError

from src.exceptions.db import postgres_raise_message

from .error_reasons import ErrorOutcome


class BigIntegrationDatabaseError(Exception):
    """A failed call. ``outcome`` is set only for errors made here, not by the database:
    the database error itself is classified from ``__cause__`` by ``classify_database_error``.
    """

    def __init__(self, message: str, *, outcome: ErrorOutcome | None = None) -> None:
        self.message = message
        self.outcome = outcome
        super().__init__(message)


def to_big_integration_database_error(exc: Exception) -> BigIntegrationDatabaseError:
    cause: BaseException | None = exc
    while cause is not None:
        if isinstance(cause, PostgresError):
            return BigIntegrationDatabaseError(postgres_raise_message(cause))
        cause = cause.__cause__
    return BigIntegrationDatabaseError(str(exc))
