"""Public security facade for Citta."""

from citta.security.auth import (
    TOKEN_PREFIX,
    VALID_SCOPES,
    DevicePrincipal,
    PairingChallenge,
    PairingClaimError,
    SecurityManager,
    validate_tls_spki_pin,
)
from citta.security.deception import (
    EXAMPLE_HONEY_TOKEN,
    HONEY_TOKEN_PREFIX,
    DeceptionMiddleware,
    DeceptionShield,
    DecoyReply,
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
    "DeceptionMiddleware",
    "DeceptionShield",
    "DecoyReply",
    "DevicePrincipal",
    "EXAMPLE_HONEY_TOKEN",
    "EgressBlockedError",
    "HONEY_TOKEN_PREFIX",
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
    "validate_tls_spki_pin",
]
