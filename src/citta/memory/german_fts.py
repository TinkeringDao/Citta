"""Multilingual text normalization and strict FTS5 query sanitization."""

from __future__ import annotations

import re
import unicodedata

GERMAN_REPLACEMENTS = (
    ("ä", "ae"),
    ("ö", "oe"),
    ("ü", "ue"),
    ("ß", "ss"),
)

# FTS5 boolean/proximity keywords that must never act as operators from untrusted queries
FTS5_RESERVED = frozenset({"AND", "OR", "NOT", "NEAR"})
TOKEN_RE = re.compile(r"[\w\u0D00-\u0D7F\u0900-\u097F\u0B80-\u0BFF\u0C00-\u0C7F]+", re.UNICODE)


def normalize_german(text: str) -> str:
    """Fold German umlauts and sharp-s for accent-insensitive search."""
    lowered = unicodedata.normalize("NFKC", text or "").lower()
    for src, dst in GERMAN_REPLACEMENTS:
        lowered = lowered.replace(src, dst)
    return lowered


def sanitize_fts5_query(raw_query: str, *, max_terms: int = 16) -> str:
    """Convert arbitrary user input into a safe FTS5 MATCH expression.

    Neutralizes quotes, column filters (`col:`), wildcard prefix bombs (`*`),
    boolean operators (`AND`/`OR`/`NOT`/`NEAR`), and SQL/control characters.
    Returns an empty string if no searchable tokens remain.
    """
    cleaned = unicodedata.normalize("NFKC", raw_query or "").replace("\x00", " ")
    tokens = TOKEN_RE.findall(cleaned)
    safe_terms: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        if len(tok) > 48:
            tok = tok[:48]
        if tok.upper() in FTS5_RESERVED:
            continue
        low = tok.lower()
        if low in seen:
            continue
        seen.add(low)
        # Double-quoting each alphanumeric token guarantees FTS5 treats it strictly as a literal term
        escaped = tok.replace('"', "")
        if escaped:
            safe_terms.append(f'"{escaped}"')
        if len(safe_terms) >= max_terms:
            break
    return " OR ".join(safe_terms)
