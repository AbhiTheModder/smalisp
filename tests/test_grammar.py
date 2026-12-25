"""Unit tests for the vendored opcode grammar."""

from smalisp.grammar import (
    GRAMMAR,
    INSTRUCTION_COMPLETIONS,
    INSTRUCTION_LOOKUP,
)


def test_grammar_loads_from_vendored_file():
    assert len(GRAMMAR) == 256


def test_instruction_lookup():
    entry = INSTRUCTION_LOOKUP["if-nez"]
    assert entry["opcode"] == "39"
    assert entry["format_id"] == "21t"


def test_completions_built_for_all_instructions():
    assert len(INSTRUCTION_COMPLETIONS) == len(GRAMMAR)
    assert all(item.label for item in INSTRUCTION_COMPLETIONS)
