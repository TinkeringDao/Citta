## Summary

<!-- Concise description of the bug fix or feature and why it is needed. -->

## Related Issue

<!-- Closes # -->

## Verification

- [ ] Backend & security tests pass (`uv run pytest -v`)
- [ ] Linter passes (`uv run ruff check src tests scripts`)
- [ ] OPSEC hygiene check passes (`python3 scripts/check_opsec.py`)
- [ ] Android unit tests pass if `android_app/` was touched (`cd android_app && ./gradlew testDebugUnitTest`)
- [ ] Commits are cryptographically signed and contain no secrets, tokens, or personal data
