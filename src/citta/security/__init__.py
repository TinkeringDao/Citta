"""Public security facade for Citta."""

from citta.security.auth import (
    TOKEN_PREFIX,
    VALID_SCOPES,
    DevicePrincipal,
    PairingChallenge,
    PairingClaimError,
    SecurityManager,
)
from citta.security.guard import (
    EgressBlockedError,
    SecurityHeadersMiddleware,
    SlidingWindowRateLimiter,
    validate_egress_url,
)

__all__ = [
    "DevicePrincipal",
    "EgressBlockedError",
    "PairingChallenge",
    "PairingClaimError",
    "SecurityHeadersMiddleware",
    "SecurityManager",
    "SlidingWindowRateLimiter",
    "TOKEN_PREFIX",
    "VALID_SCOPES",
    "validate_egress_url",
]
