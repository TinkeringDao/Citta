"""TDD tests for extraction and memory hygiene guards."""

from __future__ import annotations

import json

import httpx
import pytest

from citta.config import NodeSettings
from citta.intelligence import (
    condense_action_item_title,
    extract_deterministic,
    extract_with_llm,
    is_broadcast_or_podcast_transcript,
    is_valid_action_item,
    is_valid_durable_memory,
    is_valid_person_name,
)


def test_is_valid_person_name_filters_non_persons_and_dynamic_owner() -> None:
    assert is_valid_person_name("Sam", owner_name="Maya") is True
    assert is_valid_person_name("Dr. Weber", owner_name="Maya") is True
    assert is_valid_person_name("Elena Vance", owner_name="Maya") is True
    assert is_valid_person_name("D'Souza", owner_name="Maya") is True
    assert is_valid_person_name("O'Brien", owner_name="Maya") is True
    assert is_valid_person_name("രാഹുൽ", owner_name="Maya") is True

    # Dynamic owner_name exclusion (unless allow_self=True)
    assert is_valid_person_name("Maya", owner_name="Maya") is False
    assert is_valid_person_name("Maya", owner_name="Maya", allow_self=True) is True

    # Generic non-person nouns, system tags, acronyms, days/months, orgs, lowercase nouns
    for bad in (
        "",
        "Contact",
        "Unknown",
        "Speaker",
        "Listening",
        "Citta",
        "AI",
        "LLM",
        "Monday",
        "October",
        "System",
        "door",
        "Acme GmbH",
        "Project Manager",
        "user",
        "Owner",
        "Sam's brother",
    ):
        assert is_valid_person_name(bad, owner_name="Maya") is False, f"Should reject {bad!r}"


def test_is_broadcast_or_podcast_transcript_detection() -> None:
    assert is_broadcast_or_podcast_transcript("Welcome back to the podcast! Today's sponsor is Acme.") is True
    assert is_broadcast_or_podcast_transcript("Thanks for watching, hit the subscribe button and link in the description.") is True
    assert is_broadcast_or_podcast_transcript("Please call the pediatric clinic tomorrow at 9 AM.") is False
    assert is_broadcast_or_podcast_transcript("Sam promised to send the quarterly test vector.") is False
    assert is_broadcast_or_podcast_transcript("Remind me to cancel my Patreon subscription tomorrow.") is False
    assert is_broadcast_or_podcast_transcript("Favorite tech podcast is Darknet Diaries.") is False


def test_condense_and_validate_action_items() -> None:
    assert condense_action_item_title("Hey Citta, remind me to call the dentist tomorrow") == "Call the dentist tomorrow"
    assert condense_action_item_title("I need to send the signed lease to Sam") == "Send the signed lease to Sam"
    assert condense_action_item_title("Hey Citta, remind me to order replacement M2.5 standoffs") == "Order replacement M2.5 standoffs"
    assert condense_action_item_title("Call Dr. Weber tomorrow at 9 AM") == "Call Dr. Weber tomorrow at 9 AM"
    assert condense_action_item_title("Erinnere mich daran, Kaffeebohnen zu kaufen") == "Kaffeebohnen zu kaufen"

    # Valid action items (including titles, German ordinal dates, Indic scripts)
    assert is_valid_action_item("Call the pediatric clinic at 9 AM", "remind me to call the pediatric clinic at 9 AM") is True
    assert is_valid_action_item("Call Dr. Weber tomorrow at 9 AM", "remind me to call Dr. Weber tomorrow at 9 AM") is True
    assert is_valid_action_item("Termin am 15. Mai bestätigen", "muss Termin am 15. Mai bestätigen") is True
    assert is_valid_action_item("दवा लेना", "कल दवा लेना है") is True
    assert is_valid_action_item("Buy coffee beans", "Erinnere mich daran Kaffeebohnen zu kaufen") is True
    assert is_valid_action_item("Review the Apache NOTICE file", "Hey Citta, remind me to review the Apache NOTICE file", is_command=True) is True

    # Invalid chatter / deictic / interrogative / immediate physical / LLM meta-hallucinations
    assert is_valid_action_item("Did you buy milk?", "Did you buy milk?") is False
    assert is_valid_action_item("Do it right now", "do it right now") is False
    assert is_valid_action_item("Go to bed", "I am going to bed now") is False
    assert is_valid_action_item("Open the door", "please open the door") is False
    assert is_valid_action_item("Subscribe to the channel", "subscribe to the channel") is False
    assert is_valid_action_item("Keep communication open", "we had a nice chat about the weather") is False
    assert is_valid_action_item("Research local history", "that old bridge looked interesting") is False
    assert is_valid_action_item("So yeah, I started looking at it", "so yeah I started looking at it") is False


def test_is_valid_durable_memory_filters_chatter_and_keeps_facts() -> None:
    # Valid durable facts (including honorifics & general category & podcast preferences)
    assert is_valid_durable_memory("Dentist practice is Dr. Weber on Leopoldstraße 14", category="health") is True
    assert is_valid_durable_memory("Dentist practice is Dr. Weber on Leopoldstraße 14", category="general") is True
    assert is_valid_durable_memory("Favorite tech podcast is Darknet Diaries.", category="fact") is True
    assert is_valid_durable_memory("Gate keypad PIN for the courtyard bicycle shed is 4829", category="home") is True
    assert is_valid_durable_memory("Favorite espresso beans come from Guatemala.", category="fact") is True
    assert is_valid_durable_memory("Short pin 42", category="bookmark") is True

    # Invalid ephemeral chatter, questions, broadcasts, assistant meta-memories, raw dumps
    assert is_valid_durable_memory("Yeah, okay, so I was about to leave.", category="fact") is False
    assert is_valid_durable_memory("Did you check the stove?", category="fact") is False
    assert is_valid_durable_memory("Going to bed right now.", category="fact") is False
    assert is_valid_durable_memory("Welcome back to the podcast with our listeners.", category="fact") is False
    assert is_valid_durable_memory("Citta has a habit of leaving reminders for the speaker.", category="fact") is False
    assert is_valid_durable_memory("I was about to walk out the door.", category="fact") is False
    assert is_valid_durable_memory("Too short", category="fact") is False


def test_deterministic_extraction_quarantines_broadcast_and_non_person_waiting_on() -> None:
    # Broadcast media without wake command produces zero todos and zero waiting_on
    broadcast = (
        "Welcome back to the podcast! Remind me to check the link in the description. "
        "Contact will send the bonus episode tonight."
    )
    res_bc = extract_deterministic(broadcast, owner_name="Maya")
    assert res_bc.todos == []
    assert res_bc.waiting_on == []

    # Non-person 'waiting_on' subject ("Contact", "Monday") is rejected while real person ("Sam") is kept
    res_bad_person = extract_deterministic("Contact will send the updated spreadsheet tomorrow.", owner_name="Maya")
    assert res_bad_person.waiting_on == []

    res_good_person = extract_deterministic("Sam will send the updated spreadsheet tomorrow.", owner_name="Maya")
    assert len(res_good_person.waiting_on) == 1
    assert res_good_person.waiting_on[0]["person"] == "Sam"

    # Decimals (M2.5) and honorifics (Dr. Weber) survive non-wake deterministic extraction intact
    res_decimal = extract_deterministic("Remind me to order replacement M2.5 standoffs.", owner_name="Maya")
    assert res_decimal.todos[0]["title"] == "Order replacement M2.5 standoffs"

    res_title = extract_deterministic("Remind me to call Dr. Weber tomorrow.", owner_name="Maya")
    assert res_title.todos[0]["title"] == "Call Dr. Weber tomorrow"

    res_wait_dec = extract_deterministic("Sam will send the M2.5 standoff spec.", owner_name="Maya")
    assert res_wait_dec.waiting_on[0]["item"] == "the M2.5 standoff spec"


@pytest.mark.asyncio
async def test_extract_with_llm_applies_hygiene_guards_to_todos_waiting_on_and_memories() -> None:
    transcript = (
        "We talked about the dentist at Marienplatz 8 and I need to call the clinic tomorrow at 9 AM. "
        "Sam promised to send the lease PDF. Also going to bed now."
    )

    llm_payload = {
        "summary": "Dentist and lease follow-up.",
        "memories": [
            {"content": "Dentist practice is at Marienplatz 8.", "category": "health"},
            {"content": "Yeah, going to bed right now.", "category": "fact"},
            {"content": "Citta has a habit of leaving reminders.", "category": "fact"},
        ],
        "todos": [
            {
                "title": "I need to call the clinic tomorrow at 9 AM",
                "due_hint": "tomorrow 9 AM",
                "source_quote": "I need to call the clinic tomorrow at 9 AM",
            },
            {
                "title": "Go to bed",
                "due_hint": "",
                "source_quote": "going to bed now",
            },
            {
                "title": "Research dental insurance options",
                "due_hint": "",
                "source_quote": "We talked about the dentist at Marienplatz 8",
            },
        ],
        "waiting_on": [
            {
                "person": "Sam",
                "item": "the lease PDF",
                "source_quote": "Sam promised to send the lease PDF",
            },
            {
                "person": "Contact",
                "item": "the lease PDF",
                "source_quote": "Sam promised to send the lease PDF",
            },
        ],
    }

    def _handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"role": "assistant", "content": json.dumps(llm_payload)}}]},
        )

    def _static_public_resolver(host: str, port: int) -> list:
        return [(2, 1, 6, "", ("93.184.216.50", port))]

    cfg = NodeSettings(
        owner_name="Maya",
        llm_mode="byok",
        llm_base_url="https://llm.example.com",
        llm_api_key="sk-test",
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as client:
        ext = await extract_with_llm(
            transcript,
            settings=cfg,
            allow_private_egress=False,
            client=client,
            resolve_dns=True,
            resolver=_static_public_resolver,
        )

    assert ext.used_llm is True
    assert [m["content"] for m in ext.memories] == ["Dentist practice is at Marienplatz 8."]
    assert len(ext.todos) == 1
    assert ext.todos[0]["title"] == "Call the clinic tomorrow at 9 AM"
    assert len(ext.waiting_on) == 1
    assert ext.waiting_on[0]["person"] == "Sam"
