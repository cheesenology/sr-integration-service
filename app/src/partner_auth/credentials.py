"""Secrets, tokens and addresses of partners. No database here."""

import hashlib
import ipaddress
import re
import secrets
from collections.abc import Iterable

from .models import TOKEN_PREFIX

_SCOPE_RE = re.compile(r"[a-z0-9_]+(\.[a-z0-9_]+)+")
_CLIENT_CODE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_TOKEN_RE = re.compile(re.escape(TOKEN_PREFIX) + r"[A-Za-z0-9_-]{43}")


def sha256_hex(value: str) -> str:
    # The secret and the token are 32 random bytes: a slow password hash adds nothing to them.
    return hashlib.sha256(value.encode("utf-8", "surrogateescape")).hexdigest()


def new_access_token() -> str:
    return TOKEN_PREFIX + secrets.token_urlsafe(32)


def is_access_token(value: str) -> bool:
    return _TOKEN_RE.fullmatch(value) is not None


def is_client_code(value: str) -> bool:
    return _CLIENT_CODE_RE.fullmatch(value) is not None


def is_scope_name(value: str) -> bool:
    return _SCOPE_RE.fullmatch(value) is not None


def secret_matches(secret: str, secret_hash: str | None) -> bool:
    """Constant time. No hash (unknown partner, no secret yet) never matches."""
    matches = secrets.compare_digest(sha256_hex(secret), secret_hash or "0" * 64)
    return matches and bool(secret_hash)


def ip_is_allowed(ip: str | None, allowed: Iterable[str]) -> bool:
    """An empty list allows any address. With a list, an unknown address is refused."""
    networks = [ipaddress.ip_network(item, strict=False) for item in allowed]
    if not networks:
        return True
    try:
        address = ipaddress.ip_address(ip or "")
    except ValueError:
        return False
    return any(address in network for network in networks)
