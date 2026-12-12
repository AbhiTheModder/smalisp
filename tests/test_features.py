"""Unit tests for the LSP feature handlers (smalisp.features)."""

from pathlib import Path

import pytest
from lsprotocol import types
from pygls.workspace.position_codec import PositionCodec

from smalisp.features import (
    _error_hover,
    _label_completions,
    _outermost_error,
    compute_diagnostics,
    document_symbols,
    find_definition,
    find_references,
    folding_ranges,
    selection_ranges,
    symbol_hover,
)
from smalisp.tree import DocumentTree

FIXTURES = Path(__file__).parent / "fixtures" / "smali"
CODEC = PositionCodec()
URI = "file:///test.smali"


def load(name: str) -> DocumentTree:
    return DocumentTree((FIXTURES / name).read_text())


def find_line(tree: DocumentTree, content: str) -> int:
    for i, line in enumerate(tree.lines):
        if content in line:
            return i
    raise AssertionError(f"line containing {content!r} not found")


def pos(tree: DocumentTree, line_content: str, needle: str, offset: int = 0) -> types.Position:
    """Position of `needle` (+offset) in the first line containing line_content."""
    idx = find_line(tree, line_content)
    return types.Position(line=idx, character=tree.lines[idx].index(needle) + offset)


def test_definition_label_reference():
    tree = load("tz1.smali")
    position = pos(tree, "if-nez", ":cond_0", offset=2)
    result = find_definition(tree, CODEC, position, URI)
    assert result is not None and len(result) == 1
    # The definition is the own-line `:cond_0` label.
    assert result[0].range.start.line == find_line(tree, "    :cond_0")


def test_definition_label_definition_resolves_to_itself():
    tree = load("tz1.smali")
    position = pos(tree, "    :cond_0", ":cond_0", offset=2)
    result = find_definition(tree, CODEC, position, URI)
    assert result is not None
    assert result[0].range.start.line == find_line(tree, "    :cond_0")


def test_definition_undefined_label_returns_none():
    tree = load("tz1.smali")
    position = pos(tree, "if-nez", ":cond_0", offset=2)
    # Rename the definition so the reference no longer matches.
    source = tree.source.replace("    :cond_0\n", "    :other\n")
    renamed = DocumentTree(source)
    position = pos(renamed, "if-nez", ":cond_0", offset=2)
    assert find_definition(renamed, CODEC, position, URI) is None


def test_definition_v_register_points_to_locals_directive():
    tree = load("HandWritten.smali")
    position = pos(tree, "const/4 v0", "v0", offset=1)
    result = find_definition(tree, CODEC, position, URI)
    assert result is not None
    assert result[0].range.start.line == find_line(tree, ".locals 2")


def test_definition_p_register_falls_back_to_method_signature():
    tree = load("HandWritten.smali")
    # p0 has no .param directive; only p1 does.
    position = pos(tree, "iget v1, p0", "p0", offset=1)
    result = find_definition(tree, CODEC, position, URI)
    assert result is not None
    assert result[0].range.start.line == find_line(tree, ".method public test")


def test_definition_p_register_with_param_directive():
    tree = load("HandWritten.smali")
    position = pos(tree, '.param p1, "namedParam"', "p1", offset=1)
    result = find_definition(tree, CODEC, position, URI)
    assert result is not None
    assert result[0].range.start.line == find_line(tree, ".param p1")


def test_definition_same_file_method_reference():
    tree = load("HandWritten.smali")
    position = pos(tree, "invoke-static", "helper", offset=2)
    result = find_definition(tree, CODEC, position, URI)
    assert result is not None
    assert result[0].range.start.line == find_line(tree, ".method public static helper")


def test_definition_same_file_field_reference():
    tree = load("HandWritten.smali")
    position = pos(tree, "iget v1, p0", "myField", offset=2)
    result = find_definition(tree, CODEC, position, URI)
    assert result is not None
    assert result[0].range.start.line == find_line(tree, ".field public myField")


def test_definition_same_file_class_reference():
    tree = load("HandWritten.smali")
    position = pos(tree, "const-class", "LHandWritten;", offset=3)
    result = find_definition(tree, CODEC, position, URI)
    assert result is not None
    assert result[0].range.start.line == find_line(tree, ".class public LHandWritten")


def test_definition_cross_file_without_index_returns_none():
    tree = load("tz1.smali")
    # invoke-static {}, Lvn0;->a()V — Lvn0; is a different class.
    position = pos(tree, "invoke-static", "Lvn0;->a()V", offset=8)
    assert find_definition(tree, CODEC, position, URI) is None


def test_document_symbols_class_with_children():
    tree = load("HandWritten.smali")
    symbols = document_symbols(tree, CODEC)
    assert len(symbols) == 1
    klass = symbols[0]
    assert klass.name == "LHandWritten;"
    assert klass.kind == types.SymbolKind.Class
    children = klass.children or []
    names = {child.name for child in children}
    assert names == {"myField", "helper", "test"}
    kinds = {child.name: child.kind for child in children}
    assert kinds["myField"] == types.SymbolKind.Field
    assert kinds["helper"] == types.SymbolKind.Method
    assert kinds["test"] == types.SymbolKind.Method


def test_document_symbols_constructor_kind():
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n"
        ".method public constructor <init>()V\n    .locals 0\n    return-void\n.end method\n"
    )
    symbols = document_symbols(DocumentTree(source), CODEC)
    methods = symbols[0].children or []
    assert methods[0].name == "<init>"
    assert methods[0].kind == types.SymbolKind.Constructor


def test_document_symbols_enum_members():
    tree = load("Enum.smali")
    symbols = document_symbols(tree, CODEC)
    fields = {
        c.name: c.kind
        for c in (symbols[0].children or [])
        if c.kind in (
            types.SymbolKind.Field,
            types.SymbolKind.EnumMember,
        )
    }
    assert fields["CENTER"] == types.SymbolKind.EnumMember
    assert fields["LEFT"] == types.SymbolKind.EnumMember


def test_document_symbols_minimal_class():
    tree = load("a8.smali")
    symbols = document_symbols(tree, CODEC)
    assert len(symbols) == 1
    assert symbols[0].name == "La8;"
    assert symbols[0].children == []


def test_symbol_hover_register():
    tree = load("HandWritten.smali")
    position = pos(tree, "const/4 v0", "v0", offset=1)
    node = tree.node_at(CODEC, position)
    markdown = symbol_hover(tree, node)
    assert markdown is not None
    assert "v0" in markdown
    assert "Register" in markdown


def test_symbol_hover_method_definition():
    tree = load("HandWritten.smali")
    position = pos(tree, ".method public static helper", "helper", offset=2)
    node = tree.node_at(CODEC, position)
    markdown = symbol_hover(tree, node)
    assert markdown is not None
    assert "helper()V" in markdown


def test_symbol_hover_label_counts_references():
    tree = load("tz1.smali")
    position = pos(tree, "    :cond_0", ":cond_0", offset=2)
    node = tree.node_at(CODEC, position)
    markdown = symbol_hover(tree, node)
    assert markdown is not None
    assert ":cond_0" in markdown
    assert "1 reference(s)" in markdown


def test_symbol_hover_class():
    tree = load("HandWritten.smali")
    position = pos(tree, "const-class", "LHandWritten;", offset=3)
    node = tree.node_at(CODEC, position)
    markdown = symbol_hover(tree, node)
    assert markdown is not None
    assert "LHandWritten;" in markdown


def test_diagnostics_syntax_error_missing_super():
    source = (
        ".class public LBad;\n.method public a()V\n"
        "    .locals 0\n    return-void\n.end method\n"
    )
    diagnostics = compute_diagnostics(DocumentTree(source), CODEC)
    errors = [d for d in diagnostics if d.severity == types.DiagnosticSeverity.Error]
    assert len(errors) >= 1
    assert errors[0].message == "Syntax error"


def test_diagnostics_unknown_opcode():
    # sub-int/lit16 exists in the tree-sitter grammar but not in grammar.yaml
    # (odex-era opcode coverage drift between the two sources).
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n.method public a()V\n"
        "    .locals 2\n    sub-int/lit16 v0, v1, 0x1\n    return-void\n.end method\n"
    )
    diagnostics = compute_diagnostics(DocumentTree(source), CODEC)
    warnings = [d for d in diagnostics if d.severity == types.DiagnosticSeverity.Warning]
    assert len(warnings) == 1
    assert "sub-int/lit16" in warnings[0].message


def test_diagnostics_clean_file():
    tree = load("HandWritten.smali")
    assert compute_diagnostics(tree, CODEC) == []


def test_folding_ranges_methods():
    tree = load("HandWritten.smali")
    ranges = folding_ranges(tree)
    spans = {(r.start_line, r.end_line) for r in ranges}
    ends = [i for i, line in enumerate(tree.lines) if line.strip() == ".end method"]
    helper_start = find_line(tree, ".method public static helper")
    test_start = find_line(tree, ".method public test")
    assert (helper_start, ends[0]) in spans
    assert (test_start, ends[1]) in spans


def test_selection_ranges_nested():
    tree = load("HandWritten.smali")
    position = pos(tree, "const/4 v0", "v0", offset=1)
    results = selection_ranges(tree, CODEC, [position])
    assert len(results) == 1
    innermost = results[0]
    # Innermost range is the v0 token itself.
    line = find_line(tree, "const/4 v0")
    assert innermost.range.start.line == line
    assert innermost.range.start.character == tree.lines[line].index("v0")
    # Walk to the outermost: must contain the innermost and reach the class.
    outermost = innermost
    while outermost.parent is not None:
        parent = outermost.parent
        assert parent.range.start.line <= outermost.range.start.line
        assert parent.range.end.line >= outermost.range.end.line
        outermost = parent
    assert outermost.range.start.line == 0


def label_completions_at(tree, position):
    row, col = tree.point_from_position(CODEC, position)
    node = tree.node_at(CODEC, position)
    line_bytes = tree.lines[row].encode("utf-8")
    return _label_completions(tree, node, row, col, line_bytes)


def test_label_completion_on_reference():
    tree = load("tz1.smali")
    position = pos(tree, "if-nez", ":cond_0", offset=3)  # after `:co`
    items = label_completions_at(tree, position)
    assert items is not None
    assert [item.label for item in items] == [":cond_0"]


def test_label_completion_not_on_definition():
    tree = load("tz1.smali")
    position = pos(tree, "    :cond_0", ":cond_0", offset=3)
    assert label_completions_at(tree, position) is None


def test_label_completion_not_on_register():
    tree = load("HandWritten.smali")
    position = pos(tree, "const/4 v0", "v0", offset=1)
    assert label_completions_at(tree, position) is None


from smalisp.features import code_actions


def make_params(line: int, character: int = 0) -> types.CodeActionParams:
    return types.CodeActionParams(
        text_document=types.TextDocumentIdentifier(uri=URI),
        range=types.Range(
            start=types.Position(line=line, character=character),
            end=types.Position(line=line, character=character),
        ),
        context=types.CodeActionContext(diagnostics=[]),
    )


def test_code_action_add_missing_super():
    source = (
        ".class public LBad;\n.method public a()V\n"
        "    .locals 0\n    return-void\n.end method\n"
    )
    tree = DocumentTree(source)
    actions = code_actions(tree, CODEC, make_params(0), URI)
    titles = [a.title for a in actions]
    assert "Add missing .super directive" in titles
    action = next(a for a in actions if a.title == "Add missing .super directive")
    edit = action.edit.document_changes[0].edits[0]
    assert edit.new_text == ".super Ljava/lang/Object;\n"
    assert edit.range.start.line == 1  # inserted after the .class line


def test_code_action_no_super_action_when_present():
    tree = load("HandWritten.smali")
    actions = code_actions(tree, CODEC, make_params(0), URI)
    assert all("super" not in a.title for a in actions)


def test_code_action_add_missing_locals():
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n"
        ".method public a()V\n    return-void\n.end method\n"
    )
    tree = DocumentTree(source)
    actions = code_actions(tree, CODEC, make_params(2), URI)
    titles = [a.title for a in actions]
    assert "Add missing .locals directive" in titles


def test_code_action_opcode_typo_suggestion():
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n.method public a()V\n"
        "    .locals 0\n    retur-void\n.end method\n"
    )
    tree = DocumentTree(source)
    line = find_line(tree, "retur-void")
    actions = code_actions(tree, CODEC, make_params(line, 6), URI)
    titles = [a.title for a in actions]
    assert any("return-void" in t for t in titles), titles


def test_code_action_no_typo_action_for_valid_partial():
    # 'ret' is far from any full name; the distance budget rejects it and
    # completions own the mid-word case.
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n.method public a()V\n"
        "    .locals 0\n    ret\n.end method\n"
    )
    tree = DocumentTree(source)
    line = find_line(tree, "    ret")
    actions = code_actions(tree, CODEC, make_params(line, 6), URI)
    assert all("typo" not in a.title for a in actions)


def test_code_action_clean_file_has_no_actions():
    tree = load("HandWritten.smali")
    actions = code_actions(tree, CODEC, make_params(0), URI)
    assert actions == []


from smalisp.tree import DocumentTree as _DT


def user_typo_source() -> str:
    return (FIXTURES / "HandWritten.smali").read_text().replace("const/4", "cnst/4")


def test_diagnostics_typo_reported_on_correct_line():
    tree = _DT(user_typo_source())
    diagnostics = compute_diagnostics(tree, CODEC)
    errors = [
        d
        for d in diagnostics
        if d.severity == types.DiagnosticSeverity.Error
        and d.message.startswith("Syntax error")
    ]
    start_lines = {d.range.start.line for d in errors}
    # The typo is on line 15; the error must be reported there...
    assert 15 in start_lines
    # ...not on the .local line (13) that error recovery swallowed.
    assert 13 not in start_lines


def test_diagnostics_recovery_container_not_reported():
    # One diagnostic per recovery container: the inner cnst/4 error (line 15),
    # with the mid-line '>' fallout fragment (line 16) suppressed.
    tree = _DT(user_typo_source())
    diagnostics = compute_diagnostics(tree, CODEC)
    syntax_errors = [d for d in diagnostics if d.message.startswith("Syntax error")]
    assert len(syntax_errors) == 1
    assert syntax_errors[0].range.start.line == 15
    assert syntax_errors[0].range.start.character == 4
    assert syntax_errors[0].range.end.character == 18  # covers `cnst/4 v0, 0x1`


def test_diagnostics_container_at_statement_start_suppresses_fallout():
    # Same typo without the .local directive: the container itself starts at
    # statement position; the nested '>' fallout must not add a diagnostic.
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n"
        ".method public a()V\n    .locals 2\n"
        "    cnst/4 v0, 0x1\n    iget v1, p0, LTest;->f:I\n"
        "    return-void\n.end method\n"
    )
    tree = _DT(source)
    diagnostics = compute_diagnostics(tree, CODEC)
    syntax_errors = [d for d in diagnostics if d.message.startswith("Syntax error")]
    assert len(syntax_errors) == 1
    assert syntax_errors[0].range.start.line == 4
    assert syntax_errors[0].range.start.character == 4


def test_diagnostics_midline_error_reported_when_alone():
    # A double comma is a real mid-line error; with no statement-position
    # error in its container, the fallback reports it at the comma.
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n"
        ".method public a()V\n    .locals 2\n"
        "    move v0,, v1\n    return-void\n.end method\n"
    )
    tree = _DT(source)
    diagnostics = compute_diagnostics(tree, CODEC)
    syntax_errors = [d for d in diagnostics if d.message == "Syntax error"]
    assert len(syntax_errors) == 1
    assert (syntax_errors[0].range.start.line, syntax_errors[0].range.start.character) == (4, 11)


def test_diagnostics_one_per_recovery_container():
    # Two typos in the same method get merged into one recovery container:
    # one diagnostic; fixing it and reparsing reveals the next.
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n"
        ".method public a()V\n    .locals 2\n"
        "    cnst/4 v0, 0x1\n    iget v1, p0, LTest;->f:I\n"
        "    move v0, v1\n    reurn-void\n    return-void\n.end method\n"
    )
    tree = _DT(source)
    diagnostics = compute_diagnostics(tree, CODEC)
    syntax_errors = [d for d in diagnostics if d.message.startswith("Syntax error")]
    assert len(syntax_errors) == 1
    assert syntax_errors[0].range.start.line == 4


def test_diagnostics_separate_containers_for_separate_methods():
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n"
        ".method public a()V\n    .locals 2\n    cnst/4 v0, 0x1\n"
        "    return-void\n.end method\n"
        ".method public b()V\n    .locals 2\n    reurn-void\n.end method\n"
    )
    tree = _DT(source)
    diagnostics = compute_diagnostics(tree, CODEC)
    syntax_errors = [d for d in diagnostics if d.message.startswith("Syntax error")]
    assert {d.range.start.line for d in syntax_errors} == {4, 9}


def test_code_action_typo_cnst_suggests_const4():
    tree = _DT(user_typo_source())
    actions = code_actions(tree, CODEC, make_params(15, 6), URI)
    assert actions, "expected typo suggestions for cnst/4"
    assert "Fix opcode typo: 'cnst/4' -> 'const/4'" == actions[0].title
    edit = actions[0].edit.document_changes[0].edits[0]
    assert edit.new_text == "const/4"
    assert (edit.range.start.line, edit.range.start.character) == (15, 4)
    assert edit.range.end.character == 10  # replaces exactly `cnst/4`


def test_code_action_typo_offered_from_swept_line():
    # Cursor on the iget line, which the inner ERROR also swallowed: the fix
    # must still be offered.
    tree = _DT(user_typo_source())
    actions = code_actions(tree, CODEC, make_params(16, 6), URI)
    assert any("'cnst/4' -> 'const/4'" in a.title for a in actions)


def test_code_action_no_typo_on_poisoned_directive_line():
    # Cursor on the .local line (inside the outer recovery container, but not
    # inside a statement-start ERROR): no opcode-typo action.
    tree = _DT(user_typo_source())
    actions = code_actions(tree, CODEC, make_params(13, 28), URI)
    assert all("typo" not in a.title for a in actions)


def test_code_action_typo_cons_with_operands():
    # 'cons' prefixes the valid opcode 'const', but operands on the line
    # prove the statement is finished: a quick fix, not mid-typing.
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n.method public a()V\n"
        "    .locals 0\n    cons v0, 0x1\n.end method\n"
    )
    tree = _DT(source)
    actions = code_actions(tree, CODEC, make_params(4, 6), URI)
    assert "Fix opcode typo: 'cons' -> 'const'" in [a.title for a in actions]


def test_code_action_typo_cons4():
    # The reported case: 'const/4' missing its 't'.
    tree = _DT(user_typo_source().replace("cnst/4", "cons/4"))
    titles = [a.title for a in code_actions(tree, CODEC, make_params(15, 6), URI)]
    assert "Fix opcode typo: 'cons/4' -> 'const/4'" in titles


def test_code_action_typo_from_line_start():
    # Cursor at column 0 used to resolve to the outer container and bail;
    # the request line must still target its broken statement.
    tree = _DT(user_typo_source())
    actions = code_actions(tree, CODEC, make_params(15, 0), URI)
    assert any("'cnst/4' -> 'const/4'" in a.title for a in actions)


def test_code_action_typo_transposition():
    # Damerau-Levenshtein: an adjacent transposition is one edit.
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n.method public a()V\n"
        "    .locals 0\n    ocnst/4 v0, 0x1\n.end method\n"
    )
    tree = _DT(source)
    actions = code_actions(tree, CODEC, make_params(4, 6), URI)
    assert "Fix opcode typo: 'ocnst/4' -> 'const/4'" in [a.title for a in actions]


def test_code_action_directive_typo():
    source = (
        ".class public LTest;\n.supr Ljava/lang/Object;\n"
        ".method public a()V\n    .locals 0\n    return-void\n.end method\n"
    )
    tree = _DT(source)
    actions = code_actions(tree, CODEC, make_params(1, 2), URI)
    action = next(
        a for a in actions if a.title == "Fix directive typo: '.supr' -> '.super'"
    )
    edit = action.edit.document_changes[0].edits[0]
    assert edit.new_text == ".super"
    assert edit.range.start.line == 1
    assert edit.range.start.character == 0


def test_code_action_lone_prefix_typo_with_comment():
    # A lone 'cons' still gets the fix; the distance budget rejects real
    # mid-word prefixes.
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n.method public a()V\n"
        "    .locals 0\n    cons # wait\n.end method\n"
    )
    tree = _DT(source)
    actions = code_actions(tree, CODEC, make_params(4, 6), URI)
    assert "Fix opcode typo: 'cons' -> 'const'" in [a.title for a in actions]


def test_code_action_valid_opcode_in_broken_statement():
    # A valid opcode with broken operands is an argument problem, not a
    # token typo: no rename-the-opcode action.
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n.method public a()V\n"
        "    .locals 0\n    const/4 v0,, 0x1\n.end method\n"
    )
    tree = _DT(source)
    actions = code_actions(tree, CODEC, make_params(4, 6), URI)
    assert all("typo" not in a.title for a in actions)


def test_diagnostics_did_you_mean_message():
    tree = _DT(user_typo_source())
    diagnostics = compute_diagnostics(tree, CODEC)
    assert any(
        d.message == "Syntax error: unknown opcode 'cnst/4'. Did you mean 'const/4'?"
        for d in diagnostics
    )


def a1c_style_source() -> str:
    return (
        ".class public final LTest;\n.super Ljava/lang/Object;\n"
        ".method public f()V\n    .locals 4\n"
        "    iput-object v2, v1, LTest;->a:Ljava/lang/Object;\n"
        "\n"
        "    const/4 v2, 0x0\n"
        "\n"
        "    cons\n"
        "\n"
        "    :goto_0\n"
        "    iget-object v3, v0, LTest;->b:Ljava/util/ArrayList;\n"
        "\n"
        "    invoke-virtual {v3}, Ljava/util/ArrayList;->size()I\n"
        "\n"
        "    return-void\n"
        ".end method\n"
    )


def test_a1c_diagnostics_one_error_no_artifacts():
    tree = _DT(a1c_style_source())
    diagnostics = compute_diagnostics(tree, CODEC)
    # No recovery artifacts: no missing-'nop' guess, no empty-opcode warning.
    assert all("Expected 'nop'" not in d.message for d in diagnostics)
    assert all("Unknown opcode ''" not in d.message for d in diagnostics)
    errors = [d for d in diagnostics if d.message.startswith("Syntax error")]
    assert len(errors) == 1
    assert errors[0].range.start.line == 8
    assert errors[0].message == (
        "Syntax error: unknown opcode 'cons'. Did you mean 'const'?"
    )


def test_a1c_code_action_on_lone_swept_typo():
    tree = _DT(a1c_style_source())
    actions = code_actions(tree, CODEC, make_params(8, 6), URI)
    assert [a.title for a in actions] == ["Fix opcode typo: 'cons' -> 'const'"]
    # From the swept lines inside the same container as well.
    assert code_actions(tree, CODEC, make_params(10, 6), URI)
    assert code_actions(tree, CODEC, make_params(11, 6), URI)


def test_a1c_hover_is_suggestion_not_junk_field_reference():
    # Hover on the mistyped token must not present the recovery-built
    # `body` as a real field reference.
    tree = _DT(a1c_style_source())
    position = types.Position(line=8, character=6)
    node = tree.node_at(CODEC, position)
    assert node.type == "field_identifier"  # the junk adoption itself
    container = _outermost_error(node)
    assert container is not None
    hover = _error_hover(tree, CODEC, container, position)
    assert hover is not None
    contents = hover.contents
    assert isinstance(contents, types.MarkupContent)
    assert "Field reference" not in contents.value
    assert "Unknown opcode" in contents.value
    assert "`const`" in contents.value
    hover_range = hover.range
    assert hover_range is not None
    assert hover_range.start == types.Position(line=8, character=4)
    assert hover_range.end == types.Position(line=8, character=8)


def test_a1c_semantics_suppressed_on_recovery_remnants():
    tree = _DT(a1c_style_source())
    position = types.Position(line=8, character=6)
    node = tree.node_at(CODEC, position)
    assert find_definition(tree, CODEC, position, URI) is None
    assert find_references(tree, CODEC, node, URI, None, True) is None


def test_hover_clean_field_reference_still_works():
    # The suppression is scoped to error containers: a real field reference
    # hover is unchanged.
    tree = load("HandWritten.smali")
    position = pos(tree, "iget v1", "myField")
    markdown = symbol_hover(tree, tree.node_at(CODEC, position))
    assert markdown is not None and markdown.startswith("**Field reference**")


# The grammar accepts a bare opcode as a complete expression (no ERROR, no
# missing nodes), so operand-less statements need a structural check.


def incomplete_source(statement: str) -> str:
    return (
        ".class public LTest;\n.super Ljava/lang/Object;\n.method public a()V\n"
        f"    .locals 2\n{statement}\n    return-void\n.end method\n"
    )


def test_diagnostics_incomplete_statement_bare_const():
    tree = _DT(incomplete_source("    const"))
    diagnostics = compute_diagnostics(tree, CODEC)
    incomplete = [d for d in diagnostics if d.message.startswith("Incomplete statement")]
    assert len(incomplete) == 1
    assert (incomplete[0].range.start.line, incomplete[0].range.start.character) == (4, 4)
    assert incomplete[0].range.end.character == 9  # squiggle covers `const`
    assert "'const'" in incomplete[0].message
    assert incomplete[0].severity == types.DiagnosticSeverity.Error


def test_diagnostics_incomplete_statement_partial_operands():
    # `const v0` has one of two required operand groups: still incomplete.
    tree = _DT(incomplete_source("    const v0"))
    diagnostics = compute_diagnostics(tree, CODEC)
    assert any(d.message.startswith("Incomplete statement: 'const'") for d in diagnostics)


@pytest.mark.parametrize(
    "statement",
    [
        "    const/4 v0, 0x1",
        "    return-void",
        "    nop",
        "    goto :cond_0",
        "    invoke-static {}, LTest;->a()V",
        "    const-string v0, \"x\"",
        "    move v0, v1",
    ],
)
def test_diagnostics_complete_statements_not_flagged(statement):
    source = incomplete_source(statement) + "    :cond_0\n"
    tree = _DT(source)
    diagnostics = compute_diagnostics(tree, CODEC)
    assert all(
        not d.message.startswith("Incomplete statement") for d in diagnostics
    ), statement


def test_diagnostics_real_files_stay_clean():
    # All vendored real apktool fixtures must stay diagnosis-clean.
    for path in FIXTURES.glob("*.smali"):
        tree = load(path.name)
        diagnostics = compute_diagnostics(tree, CODEC)
        assert diagnostics == [], f"{path}: {[(d.range.start.line, d.message) for d in diagnostics]}"


def test_diagnostics_missing_end_method():
    source = (
        ".class public LTest;\n.super Ljava/lang/Object;\n"
        ".method public a()V\n    .locals 0\n    return-void\n"
    )
    tree = _DT(source)
    diagnostics = compute_diagnostics(tree, CODEC)
    missing = [d for d in diagnostics if d.message == "Expected '.end method'"]
    assert len(missing) == 1
    assert missing[0].range.start.line == 5
