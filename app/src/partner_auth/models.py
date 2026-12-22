from dataclasses import dataclass
from enum import StrEnum

TOKEN_PATH = "/oauth/token"  # noqa: S105 — an address, not a secret
TOKEN_PREFIX = "srp_"  # noqa: S105
TOKEN_TTL_SECONDS = 900


class CallEvent(StrEnum):
    """``admin.api_call_log_tab.event``."""

    TOKEN_ISSUE = "token_issue"  # noqa: S105
    TOKEN_DENY = "token_deny"  # noqa: S105
    CALL = "call"


@dataclass(frozen=True, slots=True)
class PartnerAccount:
    """A partner as ``/oauth/token`` sees it, before the secret is checked."""

    client_id: int
    code: str
    secret_hash: str | None
    is_active: bool
    allowed_ips: tuple[str, ...]
    scopes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Partner:
    """The caller of a partner route. Whose data to give is decided by it, never by the request."""

    client_id: int
    code: str
    token_id: int
    allowed_ips: tuple[str, ...]
    scopes: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CallLogEntry:
    event: CallEvent
    client_id: int
    method: str
    path: str
    status_code: int
    token_id: int | None = None
    scope: str | None = None
    ip: str | None = None
    duration_ms: int | None = None
    error: str | None = None
