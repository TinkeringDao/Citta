"""Public intelligence facade for Citta."""

from citta.intelligence.extractor import (
    ExtractionResult,
    detect_wake_command,
    extract_deterministic,
    extract_with_llm,
    is_quote_grounded,
)

__all__ = [
    "ExtractionResult",
    "detect_wake_command",
    "extract_deterministic",
    "extract_with_llm",
    "is_quote_grounded",
]
