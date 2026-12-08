# Contributing to Citta

Thank you for helping make private, self-hosted personal memory accessible to everyone.

## Principles
- **Privacy & Security First:** Every new endpoint must enforce Device Token authentication by default and pass the adversarial security suite (`pytest tests/test_security.py`).
- **Zero Personal Coupling:** Never hardcode personal names, LAN IP addresses, Tailscale hostnames, API keys, or local database fixtures.
- **Modular Seams:** Keep speech models, LLM providers, and memory backends behind clean protocols so self-hosters can pick what fits their hardware.
- **License Cleanliness:** All source contributions are licensed under Apache-2.0. Never commit third-party model weights or proprietary binaries.

## Local Development

```bash
uv sync --extra dev
uv run pytest -q
```

Commit messages follow Conventional Commits (`feat:`, `fix:`, `security:`, `docs:`, `refactor:`, `test:`).
