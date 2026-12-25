"""Shared tree-sitter node helpers used across feature and index modules."""

from __future__ import annotations

from tree_sitter import Node


def _text(node: Node) -> str:
    # Missing nodes have no text.
    return (node.text or b"").decode("utf-8")


def _walk(node: Node):
    """Yield node and all named descendants (anonymous tokens skipped)."""
    yield node
    for child in node.named_children:
        yield from _walk(child)


def _walk_all(node: Node):
    """Yield node and all descendants, including anonymous tokens.

    Needed for missing-node diagnostics: missing nodes can be anonymous
    tokens (e.g. a missing `.end method`).
    """
    yield node
    for child in node.children:
        yield from _walk_all(child)


def _find_first(root: Node, type_: str) -> Node | None:
    for node in _walk(root):
        if node.type == type_:
            return node
    return None


def _enclosing(node: Node, type_: str) -> Node | None:
    current = node
    while current is not None:
        if current.type == type_:
            return current
        current = current.parent
    return None


def _within(node: Node, ancestor: Node) -> bool:
    """True if node is ancestor itself or somewhere inside its subtree."""
    current = node
    while current is not None:
        if current == ancestor:
            return True
        current = current.parent
    return False


def _child(node: Node, type_: str) -> Node | None:
    return next((c for c in node.named_children if c.type == type_), None)
