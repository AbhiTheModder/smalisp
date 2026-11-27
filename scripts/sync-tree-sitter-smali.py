#!/usr/bin/env python3
"""Vendor the tree-sitter-smali parser sources from the pinned upstream rev.

Usage: python scripts/sync-tree-sitter-smali.py
"""

import urllib.request
from pathlib import Path

TREE_SITTER_SMALI_REV = "cdf4fd71a6e24cc1da5b1061420f2489fc9e8ff3"
BASE_URL = f"https://raw.githubusercontent.com/tree-sitter-grammars/tree-sitter-smali/{TREE_SITTER_SMALI_REV}"

VENDOR_DIR = Path(__file__).parent.parent / "smalisp" / "_vendor" / "tree_sitter_smali"

FILES = {
    "bindings/python/tree_sitter_smali/__init__.py": "__init__.py",
    "bindings/python/tree_sitter_smali/__init__.pyi": "__init__.pyi",
    "bindings/python/tree_sitter_smali/py.typed": "py.typed",
    "bindings/python/tree_sitter_smali/binding.c": "binding.c",
    "src/parser.c": "parser.c",
    "src/scanner.c": "scanner.c",
    "src/tree_sitter/parser.h": "tree_sitter/parser.h",
    "src/tree_sitter/alloc.h": "tree_sitter/alloc.h",
    "src/tree_sitter/array.h": "tree_sitter/array.h",
}


def main() -> None:
    for src, dest in FILES.items():
        target = VENDOR_DIR / dest
        target.parent.mkdir(parents=True, exist_ok=True)
        urllib.request.urlretrieve(f"{BASE_URL}/{src}", target)
        print(f"vendored {src} -> {target.relative_to(VENDOR_DIR.parent.parent)}")
    print(f"Pinned rev: {TREE_SITTER_SMALI_REV}")


if __name__ == "__main__":
    main()
