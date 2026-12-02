"""Smali opcode grammar: loading, lookup, and documentation rendering."""

from pathlib import Path

import yaml
from lsprotocol import types

GRAMMAR_PATH = Path(__file__).parent / "grammar.yaml"


def load_grammar() -> list[dict]:
    with open(GRAMMAR_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


GRAMMAR = load_grammar()

INSTRUCTION_LOOKUP = {
    instruction["name"].lower(): instruction
    for instruction in GRAMMAR
    if instruction.get("name")
}

INSTRUCTION_COMPLETIONS = [
    types.CompletionItem(
        label=instruction["name"],
        kind=types.CompletionItemKind.Keyword,
        documentation=types.MarkupContent(
            kind=types.MarkupKind.Markdown,
            value=f"**{instruction['name']}**\n\n{instruction.get('short_desc', '')}\n\n**Syntax:** `{instruction.get('syntax', '')}`",
        ),
        insert_text=instruction["name"],
    )
    for instruction in GRAMMAR
    if instruction.get("name")
]


def find_instruction(name: str) -> dict | None:
    return INSTRUCTION_LOOKUP.get(name.lower())


def operand_slots(instruction: dict) -> int:
    """Number of operand groups an instruction's syntax requires.

    Derived from the vendored syntax string: top-level comma groups after
    the opcode name, with braces ("{vC, vD}") counting as one group.
    "return-void" -> 0, "const vAA, +BBBBBBBB" -> 2,
    "invoke-static {vC, vD}, meth@BBBB" -> 2. Unknown syntax (missing field)
    counts as 0: never flag what we cannot describe.
    """
    syntax = instruction.get("syntax", "")
    name = instruction.get("name", "")
    rest = syntax.removeprefix(name)
    groups = []
    depth = 0
    current = ""
    for char in rest:
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        if char == "," and depth == 0:
            groups.append(current)
            current = ""
        else:
            current += char
    groups.append(current)
    return sum(1 for group in groups if group.strip())


def completion_items(prefix: str) -> list[types.CompletionItem]:
    prefix = prefix.lower()
    return [
        item for item in INSTRUCTION_COMPLETIONS if item.label.lower().startswith(prefix)
    ]


def hover_markdown(instruction: dict) -> str:
    content = [
        f"## {instruction.get('name', 'Unknown').upper()}",
        f"**Opcode:** `0x{instruction.get('opcode', '00')}`",
        f"**Format:** `{instruction.get('format_id', 'Unknown')}`",
        f"**Syntax:** `{instruction.get('syntax', 'Unknown')}`",
        "",
        f"**{instruction.get('short_desc', 'No description')}**",
        "",
        instruction.get("long_desc", "No detailed description."),
        "",
    ]

    args_info = instruction.get("args_info", "")
    if args_info:
        content.extend(["**Arguments:**", args_info, ""])

    example = instruction.get("example", "")
    example_desc = instruction.get("example_desc", "")
    if example:
        content.extend(["**Example:**", f"```{example}```", ""])
        if example_desc:
            content.extend([f"*{example_desc}*", ""])

    note = instruction.get("note", "")
    if note:
        content.extend(["**Note:**", note, ""])

    return "\n".join(content)
