#!/usr/bin/env bash
set -euo pipefail

# Fail if .env is tracked by git
if git ls-files --error-unmatch .env >/dev/null 2>&1; then
  echo "ERROR: .env is tracked in git!"
  exit 1
fi

# Scan tracked files for common secret/token patterns
PATTERN='([0-9]{8,10}:AA[A-Za-z0-9_-]{30,}|AIza[0-9A-Za-z_-]{35}|ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{22,}|sk-[A-Za-z0-9]{20,})'
if git grep -nE "$PATTERN" -- ':!scripts/check_no_secrets.sh' ':!docs/PROOF.md' >/dev/null 2>&1; then
  echo "ERROR: Potential secret detected in tracked files:"
  git grep -nE "$PATTERN" -- ':!scripts/check_no_secrets.sh' ':!docs/PROOF.md'
  exit 1
fi

echo "OK: no tracked secrets or .env found."
