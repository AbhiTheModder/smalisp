#!/usr/bin/env python3
"""Sync the vendored smali opcode grammar from the smalig repo.

Usage: python scripts/sync-grammar.py
"""

import urllib.request
from pathlib import Path

GRAMMAR_URL = "https://github.com/RevEngiSquad/smalig/raw/refs/heads/main/smalig/grammar.yaml"
GRAMMAR_PATH = Path(__file__).parent.parent / "smalisp" / "grammar.yaml"


def main() -> None:
    urllib.request.urlretrieve(GRAMMAR_URL, GRAMMAR_PATH)
    print(f"Synced grammar to {GRAMMAR_PATH}")


if __name__ == "__main__":
    main()
