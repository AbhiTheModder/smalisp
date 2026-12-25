"""Unit tests for the workspace index and cross-file features."""

from pathlib import Path

import pytest
from lsprotocol import types
from pygls.workspace.position_codec import PositionCodec

from smalisp.features import (
    _reference_completions,
    _symbol_key_at,
    build_rename_edit,
    find_definition,
    find_references,
)
from smalisp.index import WorkspaceIndex
from smalisp.tree import DocumentTree, TreeStore

FIXTURES = Path(__file__).parent / "fixtures" / "smali"
CODEC = PositionCodec()


@pytest.fixture()
def index():
    trees = TreeStore()
    idx = WorkspaceIndex(trees)
    idx.build([str(FIXTURES)], workers=1)
    return idx


def load(name: str) -> DocumentTree:
    return DocumentTree((FIXTURES / name).read_text())


def find_line(tree: DocumentTree, content: str) -> int:
    for i, line in enumerate(tree.lines):
        if content in line:
            return i
    raise AssertionError(f"line containing {content!r} not found")


def pos(tree: DocumentTree, line_content: str, needle: str, offset: int = 0) -> types.Position:
    idx = find_line(tree, line_content)
    return types.Position(line=idx, character=tree.lines[idx].index(needle) + offset)


def test_index_class_definition(index):
    results = index.lookup_def(("class", "Lvn0;"))
    assert len(results) == 1
    assert results[0][0].endswith("vn0.smali")


def test_index_method_definition(index):
    results = index.lookup_def(("method", "Lvn0;", "a()V"))
    assert len(results) == 1
    assert results[0][0].endswith("vn0.smali")


def test_index_method_reference(index):
    # tz1.smali invokes Lvn0;->a()V.
    results = index.lookup_refs(("method", "Lvn0;", "a()V"))
    assert len(results) == 1
    assert results[0][0].endswith("tz1.smali")


def test_index_class_reference(index):
    # The class part of the invoke in tz1 also references Lvn0;.
    results = index.lookup_refs(("class", "Lvn0;"))
    assert any(path.endswith("tz1.smali") for path, _ in results)


def test_index_update_replaces_stale_entries(index):
    path = str(FIXTURES / "vn0.smali")
    source = (FIXTURES / "vn0.smali").read_text()
    index.update_file(path, source.replace("a()V", "renamed()V"))
    assert index.lookup_def(("method", "Lvn0;", "a()V")) == []
    assert len(index.lookup_def(("method", "Lvn0;", "renamed()V"))) == 1


def test_build_parallel_matches_serial():
    serial = WorkspaceIndex(TreeStore())
    serial.build([str(FIXTURES)], workers=1)
    parallel = WorkspaceIndex(TreeStore())
    parallel.build([str(FIXTURES)], workers=2)
    assert parallel.lookup_def(("method", "Lvn0;", "a()V")) == serial.lookup_def(
        ("method", "Lvn0;", "a()V")
    )
    assert parallel.lookup_refs(("method", "Lvn0;", "a()V")) == serial.lookup_refs(
        ("method", "Lvn0;", "a()V")
    )
    assert len(parallel._entries) == len(serial._entries)


def test_cross_file_method_definition(index):
    tree = load("tz1.smali")
    position = pos(tree, "invoke-static", "Lvn0;->a()V", offset=8)
    result = find_definition(tree, CODEC, position, "file:///tz1.smali", index)
    assert result is not None and len(result) == 1
    assert result[0].uri.endswith("vn0.smali")


def test_cross_file_class_definition(index):
    tree = load("tz1.smali")
    position = pos(tree, "invoke-static", "Lvn0;->a()V", offset=2)
    result = find_definition(tree, CODEC, position, "file:///tz1.smali", index)
    assert result is not None and len(result) == 1
    assert result[0].uri.endswith("vn0.smali")


def test_cross_file_definition_unknown_class_returns_none(index):
    tree = load("tz1.smali")
    source = tree.source.replace("Lvn0;", "Lnonexistent;")
    renamed = DocumentTree(source)
    position = pos(renamed, "invoke-static", "Lnonexistent;->a()V", offset=8)
    assert find_definition(renamed, CODEC, position, "file:///tz1.smali", index) is None


def test_references_cross_file(index):
    tree = load("vn0.smali")
    position = pos(tree, ".method public static synthetic a()V", "a()V", offset=0)
    node = tree.node_at(CODEC, position)
    locations = find_references(tree, CODEC, node, "file:///vn0.smali", index, True)
    assert locations is not None
    uris = {loc.uri for loc in locations}
    assert any(uri.endswith("tz1.smali") for uri in uris)  # the reference
    assert any(uri.endswith("vn0.smali") for uri in uris)  # the declaration


def test_references_excludes_declaration_when_asked(index):
    tree = load("vn0.smali")
    position = pos(tree, ".method public static synthetic a()V", "a()V", offset=0)
    node = tree.node_at(CODEC, position)
    locations = find_references(tree, CODEC, node, "file:///vn0.smali", index, False)
    assert locations is not None
    assert all(loc.uri.endswith("tz1.smali") for loc in locations)


def test_references_label_file_local(index):
    tree = load("tz1.smali")
    position = pos(tree, "if-nez", ":cond_0", offset=2)
    node = tree.node_at(CODEC, position)
    locations = find_references(tree, CODEC, node, "file:///tz1.smali", index, True)
    assert locations is not None
    assert len(locations) == 2  # one reference + one definition
    assert all(loc.uri == "file:///tz1.smali" for loc in locations)


def test_references_file_local_fallback_without_index():
    tree = load("HandWritten.smali")
    position = pos(tree, ".method public static helper", "helper", offset=2)
    node = tree.node_at(CODEC, position)
    locations = find_references(tree, CODEC, node, "file:///HandWritten.smali", None, True)
    assert locations is not None
    # Definition + the invoke-static reference in test().
    assert len(locations) == 2


def test_symbol_key_at_method_definition():
    tree = load("HandWritten.smali")
    position = pos(tree, ".method public static helper", "helper", offset=2)
    node = tree.node_at(CODEC, position)
    assert _symbol_key_at(tree, node) == ("method", "LHandWritten;", "helper()V")


def test_rename_method_cross_file(index):
    tree = load("vn0.smali")
    position = pos(tree, ".method public static synthetic a()V", "a()V", offset=0)
    node = tree.node_at(CODEC, position)
    edit = build_rename_edit(tree, CODEC, node, "file:///vn0.smali", "renamed", index)
    assert edit is not None
    changes = edit.document_changes
    uris = {change.text_document.uri for change in changes}
    assert any(uri.endswith("vn0.smali") for uri in uris)
    assert any(uri.endswith("tz1.smali") for uri in uris)
    for change in changes:
        assert all(e.new_text == "renamed" for e in change.edits)


def test_rename_label_file_local(index):
    tree = load("tz1.smali")
    position = pos(tree, "if-nez", ":cond_0", offset=2)
    node = tree.node_at(CODEC, position)
    edit = build_rename_edit(tree, CODEC, node, "file:///tz1.smali", ":new_label", index)
    assert edit is not None
    assert len(edit.document_changes) == 1
    change = edit.document_changes[0]
    assert change.text_document.uri == "file:///tz1.smali"
    assert len(change.edits) == 2  # reference + definition
    assert all(e.new_text == ":new_label" for e in change.edits)


def test_rename_empty_name_returns_none(index):
    tree = load("tz1.smali")
    position = pos(tree, "if-nez", ":cond_0", offset=2)
    node = tree.node_at(CODEC, position)
    assert build_rename_edit(tree, CODEC, node, "file:///tz1.smali", "  ", index) is None


def test_search_defs(index):
    results = index.search_defs("helper")
    assert len(results) == 1
    key, path, _ = results[0]
    assert key == ("method", "LHandWritten;", "helper()V")
    assert path.endswith("HandWritten.smali")


def test_complete_classes(index):
    assert index.complete_classes("Lvn") == ["Lvn0;"]
    assert index.complete_classes("LHa") == ["LHandWritten;"]


def test_complete_members(index):
    assert index.complete_members("method", "LHandWritten;", "hel") == ["helper()V"]
    assert index.complete_members("field", "LHandWritten;", "my") == ["myField"]


def test_reference_completion_class(index):
    tree = load("HandWritten.smali")
    position = pos(tree, "const-class", "LHandWritten;", offset=3)
    row, col = tree.point_from_position(CODEC, position)
    node = tree.node_at(CODEC, position)
    line_bytes = tree.lines[row].encode("utf-8")
    items = _reference_completions(tree, node, row, col, line_bytes, index)
    assert items is not None
    assert [item.label for item in items] == ["LHandWritten;"]


def test_reference_completion_method(index):
    tree = load("HandWritten.smali")
    position = pos(tree, "invoke-static", "helper", offset=3)
    row, col = tree.point_from_position(CODEC, position)
    node = tree.node_at(CODEC, position)
    line_bytes = tree.lines[row].encode("utf-8")
    items = _reference_completions(tree, node, row, col, line_bytes, index)
    assert items is not None
    assert [item.label for item in items] == ["helper()V"]


def test_reference_completion_none_without_index():
    tree = load("HandWritten.smali")
    position = pos(tree, "const-class", "LHandWritten;", offset=3)
    row, col = tree.point_from_position(CODEC, position)
    node = tree.node_at(CODEC, position)
    line_bytes = tree.lines[row].encode("utf-8")
    assert _reference_completions(tree, node, row, col, line_bytes, None) is None


def test_rename_label_without_colon_keeps_colon(index):
    """Regression: renaming ':cond_0' to 'cond_1' must produce ':cond_1'."""
    tree = load("tz1.smali")
    position = pos(tree, "if-nez", ":cond_0", offset=2)
    node = tree.node_at(CODEC, position)
    edit = build_rename_edit(tree, CODEC, node, "file:///tz1.smali", "cond_1", index)
    assert edit is not None
    change = edit.document_changes[0]
    assert len(change.edits) == 2
    assert all(e.new_text == ":cond_1" for e in change.edits)


def test_rename_label_colon_only_rejected(index):
    tree = load("tz1.smali")
    position = pos(tree, "if-nez", ":cond_0", offset=2)
    node = tree.node_at(CODEC, position)
    assert build_rename_edit(tree, CODEC, node, "file:///tz1.smali", ":", index) is None
