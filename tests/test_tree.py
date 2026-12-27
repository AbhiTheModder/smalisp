"""Unit tests for the tree-sitter core: parsing, node lookup, position mapping."""

from pathlib import Path

from lsprotocol import types
from pygls.workspace.position_codec import PositionCodec

from smalisp.features import _opcode_prefix
from smalisp.tree import DocumentTree, TreeStore

FIXTURES = Path(__file__).parent / "fixtures" / "smali"
CODEC = PositionCodec()  # UTF-16, the LSP default


def make_tree(source: str) -> DocumentTree:
    return DocumentTree(source)


def test_all_fixtures_parse_without_errors():
    for fixture in FIXTURES.rglob("*.smali"):
        tree = make_tree(fixture.read_text())
        assert not tree.tree.root_node.has_error, fixture


def test_node_at_opcode():
    tree = make_tree((FIXTURES / "tz1.smali").read_text())
    # Line 10: `    if-nez p0, :cond_0`; cursor inside the opcode token.
    node = tree.node_at(CODEC, types.Position(line=10, character=6))
    assert node.type == "opcode"
    assert node.text == b"if-nez"


def test_node_at_prefers_token_ending_at_cursor():
    tree = make_tree((FIXTURES / "tz1.smali").read_text())
    # Cursor exactly at the end of `if-nez` (char 10, the following space):
    # tree-sitter would return the parent expression; node_at must return
    # the opcode token.
    node = tree.node_at(CODEC, types.Position(line=10, character=10))
    assert node.type == "opcode"
    assert node.text == b"if-nez"


def test_node_at_register():
    tree = make_tree((FIXTURES / "tz1.smali").read_text())
    node = tree.node_at(CODEC, types.Position(line=10, character=13))
    assert node.type == "parameter"
    assert node.text == b"p0"


def test_position_round_trip_with_unicode():
    source = '.class public LTest;\n.method public a()V\n    .locals 1\n    const-string v0, "héllo wörld"\n.end method\n'
    tree = make_tree(source)
    line = tree.lines[3]
    # Every UTF-16 position on the unicode-containing line must round-trip.
    for char in range(len(line) + 1):
        pos = types.Position(line=3, character=char)
        point = tree.point_from_position(CODEC, pos)
        back = tree.position_from_point(CODEC, point)
        assert (back.line, back.character) == (3, char), (char, point, back)


def test_range_from_node():
    tree = make_tree((FIXTURES / "tz1.smali").read_text())
    node = tree.node_at(CODEC, types.Position(line=10, character=6))
    rng = tree.range_from_node(CODEC, node)
    assert (rng.start.line, rng.start.character) == (10, 4)
    assert (rng.end.line, rng.end.character) == (10, 10)


HEADER = (
    ".class public LTest;\n.super Ljava/lang/Object;\n"
    ".method public a()V\n    .locals 2\n"
)
FOOTER = ".end method\n"


def prefix_at(source: str, line: int, character: int) -> str | None:
    tree = make_tree(source)
    pos = types.Position(line=line, character=character)
    row, col = tree.point_from_position(CODEC, pos)
    node = tree.node_at(CODEC, pos)
    line_bytes = tree.lines[row].encode("utf-8")
    return _opcode_prefix(tree, node, row, col, line_bytes)


def test_prefix_mid_opcode():
    assert prefix_at(HEADER + "    if-nez p0, :c\n" + FOOTER, 4, 6) == "if"


def test_prefix_partial_opcode_error_node():
    assert prefix_at(HEADER + "    if-\n" + FOOTER, 4, 7) == "if-"


def test_prefix_partial_opcode_swallowed_by_directive():
    source = (
        HEADER
        + '    .local v0, "namedLocal":I\n'
        + "\n"
        + "    cons\n"
        + "    iget v1, p0, LTest;->myField:I\n"
        + FOOTER
    )
    assert prefix_at(source, 6, 8) == "cons"


def test_prefix_partial_opcode_before_label():
    source = HEADER + "    cons\n    :cond_0\n    return-void\n" + FOOTER
    assert prefix_at(source, 4, 8) == "cons"


def test_prefix_opcode_slash_continuation():
    assert prefix_at(HEADER + "    const/\n" + FOOTER, 4, 10) == "const/"


def test_prefix_opcode_hyphen_continuation():
    assert prefix_at(HEADER + "    const-s\n" + FOOTER, 4, 11) == "const-s"


def test_prefix_full_opcode_at_token_end():
    assert prefix_at(HEADER + "    move\n" + FOOTER, 4, 8) == "move"


def test_prefix_none_on_register():
    assert prefix_at(HEADER + "    move v0, v1\n" + FOOTER, 4, 9) is None


def test_prefix_none_in_argument_position():
    assert prefix_at(HEADER + "    move v\n" + FOOTER, 4, 9) is None


def test_prefix_empty_on_fresh_statement_line():
    assert prefix_at(HEADER + "    \n" + FOOTER, 4, 4) == ""


def test_tree_store_caches_and_reparses():
    store = TreeStore()
    first = store.get("file:///a.smali", ".class public LA;\n")
    assert store.get("file:///a.smali", ".class public LA;\n") is first

    second = store.get("file:///a.smali", ".class public LB;\n")
    assert second is not first
    assert second.source == ".class public LB;\n"

    store.evict("file:///a.smali")
    assert store.get("file:///a.smali", ".class public LB;\n") is not second


def test_tree_store_evict_missing_is_noop():
    TreeStore().evict("file:///never-opened.smali")
