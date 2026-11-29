"""Tree-sitter core for smali documents: parsing, caching, position mapping.

Tree-sitter works in (row, byte column) points over UTF-8 bytes, while LSP
positions arrive in the client's negotiated code units (UTF-16 by default).
DocumentTree bridges the two via pygls' PositionCodec (client units <-> code
points); the code point <-> byte column conversions happen here.
"""

from __future__ import annotations

from lsprotocol import types
from pygls.workspace.position_codec import PositionCodec, ServerTextPosition
from tree_sitter import Language, Node, Parser, Tree

from smalisp._vendor import tree_sitter_smali

SMALI_LANGUAGE = Language(tree_sitter_smali.language())

# Node types that start a statement inside a method body.
STATEMENT_CONTEXTS = ("expression", "ERROR", "method_definition", "class_definition")


def _point(point) -> tuple[int, int]:
    return (point.row, point.column)


def _is_ancestor(ancestor: Node, node: Node) -> bool:
    parent = node.parent
    while parent is not None:
        if parent == ancestor:
            return True
        parent = parent.parent
    return False


class DocumentTree:
    """A parsed smali document with LSP <-> tree-sitter position mapping."""

    def __init__(self, source: str) -> None:
        self.source = source
        self.lines = source.split("\n")
        self.data = source.encode("utf-8")
        self.parser = Parser(SMALI_LANGUAGE)
        self.tree: Tree = self.parser.parse(self.data)

    def point_from_position(
        self, codec: PositionCodec, position: types.Position
    ) -> tuple[int, int]:
        """LSP position (client code units) -> tree-sitter (row, byte column)."""
        sp = codec.position_from_client_units(self.lines, position)
        line = self.lines[sp.line] if sp.line < len(self.lines) else ""
        return (sp.line, len(line[: sp.character].encode("utf-8")))

    def position_from_point(
        self, codec: PositionCodec, point: tuple[int, int]
    ) -> types.Position:
        """tree-sitter (row, byte column) -> LSP position (client code units)."""
        row, byte_col = point
        line = self.lines[row] if row < len(self.lines) else ""
        cp_col = len(line.encode("utf-8")[:byte_col].decode("utf-8", errors="ignore"))
        return codec.position_to_client_units(
            self.lines, ServerTextPosition(row, cp_col)
        )

    def range_from_node(self, codec: PositionCodec, node: Node) -> types.Range:
        return types.Range(
            start=self.position_from_point(codec, _point(node.start_point)),
            end=self.position_from_point(codec, _point(node.end_point)),
        )

    def node_at(self, codec: PositionCodec, position: types.Position) -> Node:
        """Smallest named node at the position.

        At a token's end boundary tree-sitter returns the parent node; when a
        token ends exactly at the cursor, prefer that token instead.
        """
        row, col = self.point_from_position(codec, position)
        root = self.tree.root_node
        node = root.named_descendant_for_point_range((row, col), (row, col))
        if node is None:
            return root
        if col > 0:
            prev = root.named_descendant_for_point_range((row, col - 1), (row, col - 1))
            if (
                prev is not None
                and _point(prev.end_point) == (row, col)
                and prev != node
                and _is_ancestor(node, prev)
            ):
                return prev
        return node

    def statement_context(self, node: Node) -> Node | None:
        """Nearest enclosing statement-level node (expression, ERROR, ...)."""
        current = node
        while current is not None and current.type not in STATEMENT_CONTEXTS:
            current = current.parent
        return current


class TreeStore:
    """Per-URI cache of DocumentTree, reparsing when the source changes."""

    def __init__(self) -> None:
        self._trees: dict[str, tuple[str, DocumentTree]] = {}

    def get(self, uri: str, source: str) -> DocumentTree:
        cached = self._trees.get(uri)
        if cached is None or cached[0] != source:
            tree = DocumentTree(source)
            self._trees[uri] = (source, tree)
            return tree
        return cached[1]

    def peek(self, uri: str) -> DocumentTree | None:
        """Return the cached tree for uri without comparing source."""
        cached = self._trees.get(uri)
        return cached[1] if cached else None

    def evict(self, uri: str) -> None:
        self._trees.pop(uri, None)
