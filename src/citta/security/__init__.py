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
    ValidatedEgressTarget,
    resolve_and_validate_egress_url,
    safe_egress_request,
    safe_egress_stream,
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
    "ValidatedEgressTarget",
    "resolve_and_validate_egress_url",
    "safe_egress_request",
    "safe_egress_stream",
    "validate_egress_url",
]
