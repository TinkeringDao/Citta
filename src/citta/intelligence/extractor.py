"""Grounded multilingual extraction (wake commands, Action Items, Memories) & LLM client."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from citta.config import NodeSettings
from citta.security import safe_egress_request

logger = logging.getLogger(__name__)

# Explicit EN/DE/Indic reminder & commitment patterns (tightened to prevent false positives)
EXPLICIT_REMINDER_PATTERNS = (
    re.compile(r"\b(?:remind me to|don'?t let me forget to|note to self[,:\s]+|todo[,:\s]+|add a todo(?: to)?)\s+(.{4,160})", re.I),
    re.compile(r"\b(?:erinner(?:e)? mich(?: daran)?[,]?\s+|nicht vergessen[,:\s]+|aufgabe[,:\s]+)(.{4,160})", re.I),
    re.compile(r"(?:ഓർമ്മിപ്പിക്കണേ|മറക്കരുത്|റിമൈൻഡർ)\s*[:,\-]?\s*(.{3,160})"),
)

WAITING_ON_PATTERNS = (
    re.compile(r"\b([A-Z][a-z]{2,20})\s+(?:will send|promised to|is going to send|owes me)\s+(.{4,140})"),
    re.compile(r"\bwaiting on\s+([A-Z][a-z]{2,20})\s+(?:to|for)\s+(.{4,140})", re.I),
)

NUMBER_WORDS = {
    "zero": "0", "one": "1", "two": "2", "three": "3", "four": "4",
    "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
    "ten": "10", "eleven": "11", "twelve": "12",
}


def _normalize_grounding_tokens(text: str) -> set[str]:
    words = re.findall(r"[\w\u0D00-\u0D7F]+", (text or "").lower())
    return {NUMBER_WORDS.get(w, w) for w in words if len(w) >= 2 or w.isdigit()}


def is_quote_grounded(quote: str, transcript: str, *, threshold: float = 0.70) -> bool:
    """Verify an LLM-returned source quote actually appears in the spoken transcript."""
    q_tokens = _normalize_grounding_tokens(quote)
    if not q_tokens:
        return False
    t_tokens = _normalize_grounding_tokens(transcript)
    if not t_tokens:
        return False
    overlap = len(q_tokens & t_tokens) / len(q_tokens)
    return overlap >= threshold


@dataclass
class ExtractionResult:
    summary: str = ""
    memories: list[dict[str, Any]] = field(default_factory=list)
    todos: list[dict[str, Any]] = field(default_factory=list)
    waiting_on: list[dict[str, Any]] = field(default_factory=list)
    wake_command: str | None = None
    used_llm: bool = False


def detect_wake_command(text: str, wake_phrases: list[str]) -> str | None:
    """Detect explicit voice commands addressed to Citta (e.g. 'Hey Citta, remind me to ...')."""
    raw = (text or "").strip()
    if not raw:
        return None
    phrases = sorted((p.strip() for p in wake_phrases if p.strip()), key=len, reverse=True)
    for phrase in phrases:
        m = re.search(rf"\b{re.escape(phrase)}[,:\s]+(.{{3,220}})", raw, re.IGNORECASE)
        if m:
            cmd = m.group(1).strip().rstrip(".!?")
            if cmd:
                return cmd
    return None


def extract_deterministic(
    transcript: str,
    *,
    owner_name: str = "Owner",
    speaker: str = "Owner",
    wake_phrases: list[str] | None = None,
    english_reading: str = "",
) -> ExtractionResult:
    """Fast, zero-hallucination deterministic extraction for wake commands and explicit reminders."""
    result = ExtractionResult()
    if speaker.strip().lower() == "listening":
        # Never turn background TV/podcast audio into personal Action Items
        return result

    combined = f"{transcript}\n{english_reading}".strip()
    phrases = wake_phrases if wake_phrases is not None else ["citta", "hey citta", "ok citta"]

    wake_cmd = detect_wake_command(combined, phrases)
    if wake_cmd:
        result.wake_command = wake_cmd
        # Strip leading reminder verb so the Todo title stays crisp
        title = re.sub(
            r"^(?:please\s+)?(?:remind me to|add(?: a)? todo(?: to)?|note to self[,:\s]+|remember to)\s+",
            "",
            wake_cmd,
            flags=re.I,
        ).strip()
        if title:
            result.todos.append(
                {
                    "title": title[:160],
                    "owner_name": owner_name,
                    "due_hint": "",
                    "source_quote": wake_cmd[:180],
                }
            )

    if not result.todos:
        for pat in EXPLICIT_REMINDER_PATTERNS:
            m = pat.search(combined)
            if m:
                task = m.group(1).strip().split(".")[0].strip()
                if len(task) >= 4:
                    result.todos.append(
                        {
                            "title": task[:160],
                            "owner_name": owner_name,
                            "due_hint": "",
                            "source_quote": m.group(0)[:180],
                        }
                    )
                    break

    for pat in WAITING_ON_PATTERNS:
        m = pat.search(combined)
        if m:
            person, item = m.group(1).strip(), m.group(2).strip().split(".")[0].strip()
            if person.lower() != owner_name.lower() and len(item) >= 4:
                result.waiting_on.append(
                    {
                        "person": person,
                        "item": item[:160],
                        "source_quote": m.group(0)[:180],
                    }
                )
                break

    first_sentence = (english_reading or transcript).strip().split("\n")[0][:180]
    result.summary = first_sentence
    return result


async def extract_with_llm(
    transcript: str,
    *,
    settings: NodeSettings,
    local_llm_url: str = "",
    allow_private_egress: bool = False,
    speaker: str = "Owner",
    english_reading: str = "",
    client: httpx.AsyncClient | None = None,
    resolve_dns: bool = True,
    resolver: Callable[[str, int], list] | None = None,
) -> ExtractionResult:
    """Run grounded LLM extraction via local `citta-llm` or external OpenAI-compatible BYOK API.

    Always falls back cleanly to deterministic extraction when LLM is disabled or unreachable,
    and rejects any LLM-proposed Action Item whose `source_quote` fails grounding verification.
    """
    det = extract_deterministic(
        transcript,
        owner_name=settings.owner_name,
        speaker=speaker,
        wake_phrases=settings.wake_phrases,
        english_reading=english_reading,
    )
    if speaker.strip().lower() == "listening" or settings.llm_mode == "disabled":
        return det

    endpoint = ""
    api_key = ""
    model_name = settings.llm_model_id
    endpoint_allow_private = allow_private_egress
    if settings.llm_mode == "byok" and settings.llm_base_url:
        endpoint = settings.llm_base_url.strip().rstrip("/")
        api_key = settings.llm_api_key
        model_name = settings.llm_byok_model or "gpt-4o-mini"
    elif settings.llm_mode == "local" and local_llm_url:
        endpoint = local_llm_url.strip().rstrip("/")
        model_name = settings.llm_model_id
        endpoint_allow_private = True

    if not endpoint:
        return det

    system_prompt = (
        f"You are Citta, a grounded personal memory extractor for {settings.owner_name}. "
        "Return ONLY valid JSON with keys: summary (string), memories (list of {content, category}), "
        "todos (list of {title, due_hint, source_quote}), waiting_on (list of {person, item, source_quote}). "
        "Only extract todos if there is an explicit commitment or reminder; every source_quote MUST be verbatim from the transcript."
    )
    user_content = transcript if not english_reading else f"{transcript}\n\nEnglish reading: {english_reading}"
    payload: dict[str, Any] = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_content[:4000]},
        ],
        "temperature": 0.1,
        "response_format": {"type": "json_object"},
        "chat_template_kwargs": {"enable_thinking": False},
    }
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    try:
        resp = await safe_egress_request(
            "POST",
            f"{endpoint}/v1/chat/completions",
            allow_private=endpoint_allow_private,
            max_redirects=0,
            headers=headers,
            json=payload,
            timeout=25.0,
            client=client,
            resolve_dns=resolve_dns,
            resolver=resolver,
        )
        resp.raise_for_status()
        raw_text = resp.json()["choices"][0]["message"]["content"]
        parsed = json.loads(raw_text)
    except Exception as exc:
        logger.debug("LLM extraction unavailable (%s); using deterministic result", exc)
        return det

    out = ExtractionResult(
        summary=str(parsed.get("summary") or det.summary)[:240],
        wake_command=det.wake_command,
        used_llm=True,
    )
    source_text = f"{transcript} {english_reading}"
    for m in parsed.get("memories") or []:
        if isinstance(m, dict) and str(m.get("content", "")).strip():
            out.memories.append(
                {
                    "content": str(m["content"]).strip()[:500],
                    "category": str(m.get("category") or "fact")[:32],
                }
            )
    for t in parsed.get("todos") or []:
        if isinstance(t, dict) and str(t.get("title", "")).strip():
            quote = str(t.get("source_quote") or "")
            if is_quote_grounded(quote, source_text):
                out.todos.append(
                    {
                        "title": str(t["title"]).strip()[:160],
                        "owner_name": settings.owner_name,
                        "due_hint": str(t.get("due_hint") or "")[:64],
                        "source_quote": quote[:180],
                    }
                )
    if not out.todos and det.todos:
        out.todos = det.todos
    for w in parsed.get("waiting_on") or []:
        if isinstance(w, dict) and str(w.get("person", "")).strip() and str(w.get("item", "")).strip():
            quote = str(w.get("source_quote") or "")
            if is_quote_grounded(quote, source_text):
                out.waiting_on.append(
                    {
                        "person": str(w["person"]).strip()[:64],
                        "item": str(w["item"]).strip()[:160],
                        "source_quote": quote[:180],
                    }
                )
    if not out.waiting_on and det.waiting_on:
        out.waiting_on = det.waiting_on
    return out
