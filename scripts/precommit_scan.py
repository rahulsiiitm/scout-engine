#!/usr/bin/env python3
"""Scan staged paths and contents for likely credentials or candidate PII."""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import PurePosixPath

SECRET_PATTERNS = [
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{24,}\b"),
    re.compile(r"(?i)(?:password|api[_-]?key|client[_-]?secret)\s*[:=]\s*[\"'][^\"']{8,}[\"']"),
]
EMAIL = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.I)
PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d ()-]{8,}\d)(?!\w)")
PRIVATE_SUFFIXES = {".pdf", ".doc", ".docx", ".fernet", ".pem", ".p12", ".sqlite", ".sqlite3"}


def main() -> int:
    names = subprocess.run(["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
                           check=True, capture_output=True, text=True).stdout.splitlines()
    issues = []
    for name in names:
        path = PurePosixPath(name)
        if path.suffix.lower() in PRIVATE_SUFFIXES or path.name.lower() in {".env", "credentials.json", "token.json"}:
            issues.append(f"{name}: private-data file must not be committed")
            continue
        result = subprocess.run(["git", "show", f":{name}"], check=False, capture_output=True)
        try:
            text = result.stdout.decode("utf-8")
        except UnicodeDecodeError:
            issues.append(f"{name}: non-text staged file requires manual review")
            continue
        for pattern in SECRET_PATTERNS:
            if pattern.search(text):
                issues.append(f"{name}: possible credential detected")
                break
        if not any(part in {"tests", "fixtures"} for part in path.parts):
            if EMAIL.search(text) or any(sum(char.isdigit() for char in match.group(0)) >= 10 for match in PHONE.finditer(text)):
                issues.append(f"{name}: possible personal email or phone detected")
    if issues:
        print("Pre-commit privacy scan failed:", *issues, sep="\n- ", file=sys.stderr)
        return 1
    print(f"Privacy scan passed ({len(names)} staged files).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
