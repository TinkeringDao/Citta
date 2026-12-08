#!/usr/bin/env python3
"""Static hygiene gate ensuring zero personal identifiers, private IPs, secrets, or AI footprint files."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

FORBIDDEN_FILENAMES = {
    "AGENTS.md",
    "CLAUDE.md",
    ".cursorrules",
}
FORBIDDEN_PATH_PARTS = {".superpowers", "docs/agents", ".antigravity"}

# Patterns disallowed in tracked source files (docs examples must use RFC 5737 / placeholder values)
FORBIDDEN_PATTERNS = [
    (re.compile(r"\b192\.168\.\d+\.\d+\b"), "hardcoded 192.168.x.x LAN IP"),
    (re.compile(r"\b100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d+\.\d+\b"), "hardcoded Tailscale IP"),
    (re.compile(r"BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY"), "private key material"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"), "GitHub token"),
    (re.compile(r"\btskey-[a-z]+-[A-Za-z0-9]+\b"), "Tailscale auth key"),
]

# Files allowed to mention CIDR ranges (e.g., SSRF guard & security docs & tests)
CIDR_EXEMPT_PREFIXES = (
    "src/citta/security/",
    "tests/",
    "SECURITY.md",
    "android_app/app/src/main/res/xml/network_security_config.xml",
)


def main() -> int:
    git_bin = shutil.which("git") or "/usr/bin/git"
    res = subprocess.run(
        [git_bin, "ls-files", "-z"],
        cwd=ROOT,
        capture_output=True,
        check=True,
    )
    files = [f for f in res.stdout.decode("utf-8", errors="replace").split("\0") if f]
    errors: list[str] = []

    for rel in files:
        p = Path(rel)
        if p.name in FORBIDDEN_FILENAMES:
            errors.append(f"Forbidden file: {rel}")
        for part in FORBIDDEN_PATH_PARTS:
            if part in rel:
                errors.append(f"Forbidden path segment ({part}): {rel}")
        full = ROOT / rel
        if not full.is_file() or full.suffix.lower() in {".png", ".ico", ".webp", ".so", ".ttf", ".jar"}:
            continue
        try:
            text = full.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        for pat, desc in FORBIDDEN_PATTERNS:
            if "IP" in desc and any(rel.startswith(pref) for pref in CIDR_EXEMPT_PREFIXES):
                continue
            for m in pat.finditer(text):
                line = text.count("\n", 0, m.start()) + 1
                errors.append(f"{rel}:{line}: {desc} ({m.group(0)})")

    if errors:
        print("OPSEC/hygiene check failed:", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
