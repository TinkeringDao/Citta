"""Unittest-compatible smoke suite for stdlib unittest discover and pytest."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from citta.memory import CittaStore
from citta.security import EgressBlockedError, SecurityManager, validate_egress_url


class CittaSmokeTests(unittest.TestCase):
    def test_pairing_and_token_verification(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sec = SecurityManager(Path(td) / "citta.db")
            ch = sec.create_pairing_challenge(lan_url="http://198.51.100.5:8000")
            raw_tok, principal = sec.claim_pairing(ch.code, device_name="UnitTest")
            verified = sec.verify_bearer_token(raw_tok)
            self.assertIsNotNone(verified)
            self.assertEqual(verified.token_id, principal.token_id)
            self.assertTrue(sec.revoke_device(principal.token_id))
            self.assertIsNone(sec.verify_bearer_token(raw_tok))

    def test_ssrf_blocks_metadata(self) -> None:
        with self.assertRaises(EgressBlockedError):
            validate_egress_url("http://169.254.169.254/latest/meta-data/", allow_private=True, resolve_dns=False)

    def test_local_memory_and_markdown_export(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            store = CittaStore(Path(td) / "citta.db")
            store.add_memory(content="Always test backups before upgrading")
            hits = store.search_memories("backups")
            self.assertEqual(len(hits), 1)
            self.assertIn("Always test backups", store.export_markdown())
