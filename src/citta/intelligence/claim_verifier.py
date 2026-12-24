"""Deterministic ownership, third-party commitment, and rejected-feedback claim verifier for Action Items.

Runs immediately after LLM extraction as a fast (<1ms), zero-cloud fact-checking gate verifying
each candidate personal todo against:
  1. Rejected-feedback negative memory (blocks near-duplicate patterns the owner already dismissed)
  2. Speaker ownership (media / ambient listening speakers cannot emit personal todos)
  3. Third-party commitment guard ("he/she/they will...", "er/sie wird..." without owner commitment)
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

_UMLAUT_MAP = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_NON_WORD_RE = re.compile(r"[^\w\u0900-\u0D7F]+", re.UNICODE)

_THIRD_PARTY_COMMIT_RE = re.compile(
    r"\b(?:"
    r"(?:he|she|they)\s+(?:will|would|is\s+going\s+to|are\s+going\s+to|plans?\s+to|promised\s+to|offered\s+to|wants?\s+to)"
    r"|(?:he|she|they)'ll|(?:he|she)'s\s+going\s+to|they're\s+going\s+to"
    r"|(?:er|sie)\s+(?:wird|werden|w[üu]rde|will|m[öo]chte|plant|hat\s+versprochen|ruft|meldet\s+sich|k[üu]mmert\s+sich)"
    r"|die\s+(?:machen|werden|k[üu]mmern\s+sich|melden\s+sich)"
    r")\b",
    re.IGNORECASE,
)

_FIRST_PERSON_COMMIT_RE = re.compile(
    r"\b(?:"
    r"i\s+(?:will|need\s+to|have\s+to|must|should|am\s+going\s+to)"
    r"|i(?:'ll|'m\s+going\s+to)"
    r"|we\s+(?:will|need\s+to|have\s+to|should|must)|we'll"
    r"|let\s+me|remind\s+me|remember\s+to|don'?t\s+let\s+me\s+forget"
    r"|ich\s+(?:werde|muss|sollte|will|rufe|schicke|sende|k[üu]mmere|melde|buche|mache|frage|vereinbare)"
    r"|wir\s+(?:m[üu]ssen|sollten|werden|wollen)"
    r"|erinnere\s+mich"
    r")\b",
    re.IGNORECASE,
)

_STOPWORDS: frozenset[str] = frozenset(
    {
        "the", "and", "for", "with", "that", "this", "from", "about", "regarding",
        "into", "your", "our", "their", "have", "will", "should", "need", "must",
        "der", "die", "das", "und", "mit", "für", "fuer", "von", "zu", "auf", "über", "ueber",
        "den", "dem", "des", "ein", "eine", "einen", "einem", "einer", "ist",
        "sind", "noch", "auch", "mal", "bitte", "today", "tomorrow", "heute", "morgen",
    }
)


@dataclass(frozen=True)
class ClaimVerdict:
    keep: bool
    reason: str


def _normalize_claim_text(text: str) -> str:
    lowered = (text or "").strip().lower().translate(_UMLAUT_MAP)
    return _NON_WORD_RE.sub(" ", lowered).strip()


def _content_tokens(text: str) -> set[str]:
    norm = _normalize_claim_text(text)
    return {t for t in norm.split() if len(t) >= 3 and t not in _STOPWORDS}


def matches_rejected_feedback(title: str, rejected_examples: list[str] | None) -> bool:
    """Return True when a candidate todo title closely matches a pattern previously dismissed by the owner."""
    if not rejected_examples:
        return False
    cand_norm = _normalize_claim_text(title)
    if not cand_norm:
        return False
    cand_toks = _content_tokens(title)
    for rej in rejected_examples:
        rej_str = str(rej or "").strip()
        if not rej_str:
            continue
        rej_norm = _normalize_claim_text(rej_str)
        if not rej_norm:
            continue
        if cand_norm == rej_norm:
            return True
        if not cand_toks:
            continue
        rej_toks = _content_tokens(rej_str)
        if not rej_toks:
            continue
        inter = len(cand_toks & rej_toks)
        union = len(cand_toks | rej_toks)
        if union > 0 and (inter / union) >= 0.65:
            return True
        if len(rej_toks) >= 2 and rej_toks.issubset(cand_toks) and (inter / len(cand_toks)) >= 0.60:
            return True
    return False


def verify_todo_claim(
    title: str,
    *,
    source_quote: str = "",
    speaker: str = "Owner",
    owner_name: str = "Owner",
    is_command: bool = False,
    rejected_examples: list[str] | None = None,
) -> ClaimVerdict:
    """Deterministic ownership, third-party commitment, and negative-feedback gate for one candidate todo."""
    if not is_command and matches_rejected_feedback(title, rejected_examples):
        return ClaimVerdict(keep=False, reason="matches_rejected_feedback")

    spk_low = (speaker or "").strip().lower()
    if spk_low == "media":
        return ClaimVerdict(keep=False, reason="media_speaker")
    if not is_command and spk_low == "listening":
        return ClaimVerdict(keep=False, reason="listening_speaker")

    owner_low = (owner_name or "").strip().lower()
    if not is_command and owner_low and spk_low and spk_low not in {owner_low, "owner"}:
        return ClaimVerdict(keep=False, reason=f"non_owner_speaker:{speaker}")

    quote_hay = (source_quote or "").strip()
    if (
        not is_command
        and quote_hay
        and _THIRD_PARTY_COMMIT_RE.search(quote_hay)
        and not _FIRST_PERSON_COMMIT_RE.search(quote_hay)
    ):
        return ClaimVerdict(keep=False, reason="third_party_commitment")

    return ClaimVerdict(keep=True, reason="ok")


def filter_verified_todos(
    todos: list[dict[str, Any]],
    *,
    speaker: str = "Owner",
    owner_name: str = "Owner",
    is_command: bool = False,
    rejected_examples: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Filter candidate personal todos through all deterministic claim-verification checks."""
    out: list[dict[str, Any]] = []
    for item in todos:
        verdict = verify_todo_claim(
            str(item.get("title") or ""),
            source_quote=str(item.get("source_quote") or ""),
            speaker=speaker,
            owner_name=owner_name,
            is_command=is_command,
            rejected_examples=rejected_examples,
        )
        if verdict.keep:
            out.append(item)
    return out
