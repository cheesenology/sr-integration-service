"""OAuth2 client credentials for partners: ``POST /oauth/token`` and the check of the token.

A new partner route takes ``partner_auth("orders.read")`` and gets the ``Partner`` that calls it.
"""

__all__ = (
    "Partner",
    "PartnerCallLogMiddleware",
    "partner_auth",
    "register_partner_auth_handlers",
)

from .call_log import PartnerCallLogMiddleware
from .deps import partner_auth
from .errors import register_partner_auth_handlers
from .models import Partner
