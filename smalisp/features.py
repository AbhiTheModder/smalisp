"""LSP feature handlers for smalisp, built on tree-sitter.

Nodes are located in the tree first; text is read only after that. The
optional `index` argument (smalisp.index) enables cross-file features.
"""

from __future__ import annotations

import threading
from collections.abc import Sequence

from lsprotocol import types
from pygls.lsp.server import LanguageServer
from pygls.uris import to_fs_path
from pygls.workspace.position_codec import PositionCodec
from tree_sitter import Node

from smalisp import grammar, suggest
from smalisp.index import WorkspaceIndex, index_tree
from smalisp.nodes import (
    _child,
    _enclosing,
    _find_first,
    _text,
    _walk,
    _walk_all,
    _within,
)
from smalisp.tree import DocumentTree, TreeStore

FOLDABLE_TYPES = {
    "method_definition",
    "annotation_directive",
    "subannotation_directive",
    "packed_switch_directive",
    "sparse_switch_directive",
    "array_data_directive",
}

LABEL_REFERENCE_PARENTS = {"expression", "catch_directive"}


def _class_name(tree: DocumentTree) -> str | None:
    directive = _find_first(tree.tree.root_node, "class_directive")
    if directive is None:
        return None
    ident = _child(directive, "class_identifier")
    return _text(ident) if ident is not None else None


def _method_signature(method: Node) -> Node | None:
    return _child(method, "method_signature")


def _label_definitions(method: Node) -> list[Node]:
    """Label definitions in a method: own-line labels and switch-case labels."""
    definitions = []
    for child in method.children:
        if child.type == "label":
            definitions.append(child)
        elif child.type in ("packed_switch_directive", "sparse_switch_directive"):
            definitions.extend(c for c in child.children if c.type == "label")
    return definitions


def _method_ref_definition(
    tree: DocumentTree, codec: PositionCodec, fms: Node, uri: str, index: WorkspaceIndex | None
):
    class_ident = _child(fms, "class_identifier")
    sig = _child(fms, "method_signature")
    if class_ident is None or sig is None:
        return None
    class_name, sig_text = _text(class_ident), _text(sig)

    if class_name == _class_name(tree):
        for node in _walk(tree.tree.root_node):
            if node.type != "method_definition":
                continue
            msig = _method_signature(node)
            if msig is not None and _text(msig) == sig_text:
                ident = _child(msig, "method_identifier") or msig
                return [types.Location(uri=uri, range=tree.range_from_node(codec, ident))]
        return None

    if index is not None:
        return index.lookup_method(class_name, sig_text, codec)
    return None


def _field_ref_definition(
    tree: DocumentTree, codec: PositionCodec, body: Node, uri: str, index: WorkspaceIndex | None
):
    class_ident = _child(body, "class_identifier")
    field_ident = _child(body, "field_identifier")
    if class_ident is None or field_ident is None:
        return None
    class_name, field_name = _text(class_ident), _text(field_ident)

    if class_name == _class_name(tree):
        for node in _walk(tree.tree.root_node):
            if node.type != "field_definition":
                continue
            ident = _child(node, "field_identifier")
            if ident is not None and _text(ident) == field_name:
                return [types.Location(uri=uri, range=tree.range_from_node(codec, ident))]
        return None

    if index is not None:
        return index.lookup_field(class_name, field_name, codec)
    return None


def _class_ref_definition(
    tree: DocumentTree, codec: PositionCodec, class_ident: Node, uri: str, index: WorkspaceIndex | None
):
    class_name = _text(class_ident)
    if class_name == _class_name(tree):
        directive = _find_first(tree.tree.root_node, "class_directive")
        ident = _child(directive, "class_identifier") if directive else None
        if ident is not None:
            return [types.Location(uri=uri, range=tree.range_from_node(codec, ident))]
        return None
    if index is not None:
        return index.lookup_class(class_name, codec)
    return None


def find_definition(
    tree: DocumentTree,
    codec: PositionCodec,
    position: types.Position,
    uri: str,
    index: WorkspaceIndex | None = None,
):
    node = tree.node_at(codec, position)

    # Nodes inside an ERROR container are recovery remnants, not semantics
    # (a junk `body` can adopt a mistyped token as its field_identifier).
    if _outermost_error(node) is not None:
        return None

    # Labels resolve to the matching definition in the enclosing method.
    if node.type == "label":
        method = _enclosing(node, "method_definition")
        if method is None:
            return None
        target = _text(node)
        for definition in _label_definitions(method):
            if _text(definition) == target:
                return [types.Location(uri=uri, range=tree.range_from_node(codec, definition))]
        return None

    # p-regs resolve to their .param directive, v-regs to .locals/.registers.
    if node.type in ("variable", "parameter"):
        method = _enclosing(node, "method_definition")
        if method is None:
            return None
        if node.type == "parameter":
            for child in method.children:
                if child.type == "param_directive":
                    param = _child(child, "parameter")
                    if param is not None and _text(param) == _text(node):
                        return [types.Location(uri=uri, range=tree.range_from_node(codec, child))]
            sig = _method_signature(method)
            if sig is not None:
                return [types.Location(uri=uri, range=tree.range_from_node(codec, sig))]
            return None
        for child in method.children:
            if child.type in ("locals_directive", "registers_directive"):
                return [types.Location(uri=uri, range=tree.range_from_node(codec, child))]
        return None

    # In a full_method_signature, the cursor on the class part resolves to
    # the class; everywhere else to the method.
    fms = _enclosing(node, "full_method_signature")
    if fms is not None:
        class_ident = _child(fms, "class_identifier")
        if class_ident is not None and _within(node, class_ident):
            return _class_ref_definition(tree, codec, class_ident, uri, index)
        return _method_ref_definition(tree, codec, fms, uri, index)

    # Field reference.
    body = _enclosing(node, "body")
    if body is not None and _child(body, "field_identifier") is not None:
        class_ident = _child(body, "class_identifier")
        if class_ident is not None and _within(node, class_ident):
            return _class_ref_definition(tree, codec, class_ident, uri, index)
        return _field_ref_definition(tree, codec, body, uri, index)

    # Remaining class references; the cursor may land on an identifier
    # segment inside the class_identifier.
    class_ident = (
        node if node.type == "class_identifier" else _enclosing(node, "class_identifier")
    )
    if class_ident is not None:
        return _class_ref_definition(tree, codec, class_ident, uri, index)
    return None


def _symbol_key_at(tree: DocumentTree, node: Node) -> tuple | None:
    """Index key for the symbol at node, or None if there is no symbol."""
    # Recovery remnants carry no reliable symbol identity.
    if _outermost_error(node) is not None:
        return None

    fms = _enclosing(node, "full_method_signature")
    if fms is not None:
        class_ident = _child(fms, "class_identifier")
        sig = _child(fms, "method_signature")
        if class_ident is not None and sig is not None:
            if _within(node, class_ident):
                return ("class", _text(class_ident))
            return ("method", _text(class_ident), _text(sig))

    body = _enclosing(node, "body")
    if body is not None and _child(body, "field_identifier") is not None:
        class_ident = _child(body, "class_identifier")
        field_ident = _child(body, "field_identifier")
        if class_ident is not None and _within(node, class_ident):
            return ("class", _text(class_ident))
        if class_ident is not None and field_ident is not None:
            return ("field", _text(class_ident), _text(field_ident))

    if node.type == "method_identifier":
        method = _enclosing(node, "method_definition")
        if method is not None:
            sig = _method_signature(method)
            class_name = _class_name(tree)
            if sig is not None and class_name is not None:
                return ("method", class_name, _text(sig))

    if node.type == "field_identifier":
        field_def = _enclosing(node, "field_definition")
        if field_def is not None:
            class_name = _class_name(tree)
            if class_name is not None:
                return ("field", class_name, _text(node))

    class_ident = (
        node if node.type == "class_identifier" else _enclosing(node, "class_identifier")
    )
    if class_ident is not None:
        return ("class", _text(class_ident))
    return None


def find_references(
    tree: DocumentTree,
    codec: PositionCodec,
    node: Node,
    uri: str,
    index: WorkspaceIndex | None,
    include_declaration: bool,
):
    """Locations referencing the symbol at node."""
    # Labels are method-scoped and file-local.
    if node.type == "label":
        method = _enclosing(node, "method_definition")
        if method is None:
            return None
        target = _text(node)
        locations = []
        for n in _walk(method):
            if n.type != "label" or _text(n) != target or n.parent is None:
                continue
            parent_type = n.parent.type
            is_reference = parent_type in LABEL_REFERENCE_PARENTS
            is_definition = parent_type in (
                "method_definition",
                "packed_switch_directive",
                "sparse_switch_directive",
            )
            if is_reference or (include_declaration and is_definition):
                locations.append(
                    types.Location(uri=uri, range=tree.range_from_node(codec, n))
                )
        return locations or None

    key = _symbol_key_at(tree, node)
    if key is None:
        return None

    if index is not None:
        locations = index.to_locations(index.lookup_refs(key), codec)
        if include_declaration:
            locations += index.to_locations(index.lookup_def(key), codec)
        return locations or None

    # File-local fallback when no index is available.
    entry = index_tree(tree, uri)

    def to_location(span) -> types.Location:
        return types.Location(
            uri=uri,
            range=types.Range(
                start=tree.position_from_point(codec, (span[0], span[1])),
                end=tree.position_from_point(codec, (span[2], span[3])),
            ),
        )

    locations = [to_location(span) for span in entry.references.get(key, [])]
    if include_declaration and key in entry.definitions:
        locations.append(to_location(entry.definitions[key]))
    return locations or None


def build_rename_edit(
    tree: DocumentTree,
    codec: PositionCodec,
    node: Node,
    uri: str,
    new_name: str,
    index: WorkspaceIndex | None,
):
    """WorkspaceEdit renaming the symbol at node to new_name."""
    new_name = new_name.strip()
    if not new_name:
        return None

    # Labels: file-local rename within the enclosing method.
    if node.type == "label":
        method = _enclosing(node, "method_definition")
        if method is None:
            return None
        target = _text(node)
        # Labels always carry a leading ':', so "cond_1" and ":cond_1"
        # rename identically.
        label_name = new_name.lstrip(":")
        if not label_name:
            return None
        new_text = ":" + label_name
        edits = [
            types.TextEdit(range=tree.range_from_node(codec, n), new_text=new_text)
            for n in _walk(method)
            if n.type == "label" and _text(n) == target
        ]
        if not edits:
            return None
        return types.WorkspaceEdit(
            document_changes=[
                types.TextDocumentEdit(
                    text_document=types.OptionalVersionedTextDocumentIdentifier(
                        uri=uri, version=None
                    ),
                    edits=edits,
                )
            ]
        )

    key = _symbol_key_at(tree, node)
    if key is None or index is None:
        return None

    locations = index.to_locations(index.lookup_def(key) + index.lookup_refs(key), codec)
    if not locations:
        return None

    edits_by_uri: dict[str, list[types.TextEdit]] = {}
    for location in locations:
        edits_by_uri.setdefault(location.uri, []).append(
            types.TextEdit(range=location.range, new_text=new_name)
        )
    return types.WorkspaceEdit(
        document_changes=[
            types.TextDocumentEdit(
                text_document=types.OptionalVersionedTextDocumentIdentifier(
                    uri=loc_uri, version=None
                ),
                edits=edits,
            )
            for loc_uri, edits in edits_by_uri.items()
        ]
    )


def _reference_completions(
    tree: DocumentTree,
    node: Node,
    row: int,
    col: int,
    line_bytes: bytes,
    index: WorkspaceIndex | None,
):
    """Class/method/field name completion from the workspace index."""
    if index is None:
        return None

    # Class names: any class_identifier except the definition itself.
    class_ident = (
        node if node.type == "class_identifier" else _enclosing(node, "class_identifier")
    )
    if class_ident is not None and not (
        class_ident.parent is not None and class_ident.parent.type == "class_directive"
    ):
        if class_ident.start_point.row != row:
            return None
        prefix = line_bytes[class_ident.start_point.column : col].decode("utf-8")
        names = index.complete_classes(prefix)
        if names:
            return [
                types.CompletionItem(
                    label=name, kind=types.CompletionItemKind.Class, insert_text=name
                )
                for name in names
            ]
        return None

    # Method names.
    fms = _enclosing(node, "full_method_signature")
    if fms is not None and node.type == "method_identifier":
        class_ident = _child(fms, "class_identifier")
        sig = _child(fms, "method_signature")
        if class_ident is None or sig is None or not _within(node, sig):
            return None
        if node.start_point.row != row:
            return None
        prefix = line_bytes[node.start_point.column : col].decode("utf-8")
        names = index.complete_members("method", _text(class_ident), prefix)
        if names:
            return [
                types.CompletionItem(
                    label=name, kind=types.CompletionItemKind.Method, insert_text=name
                )
                for name in names
            ]

    # Field names.
    body = _enclosing(node, "body")
    if body is not None and node.type == "field_identifier":
        class_ident = _child(body, "class_identifier")
        if class_ident is None or node.start_point.row != row:
            return None
        prefix = line_bytes[node.start_point.column : col].decode("utf-8")
        names = index.complete_members("field", _text(class_ident), prefix)
        if names:
            return [
                types.CompletionItem(
                    label=name, kind=types.CompletionItemKind.Field, insert_text=name
                )
                for name in names
            ]
    return None


def _statement_start(tree: DocumentTree, node: Node) -> bool:
    """True when node starts at statement position: only whitespace precedes
    it on its line."""
    row = node.start_point.row
    col = node.start_point.column
    line = tree.lines[row] if row < len(tree.lines) else ""
    return not line.encode("utf-8")[:col].strip()


def _outermost_error(node: Node | None) -> Node | None:
    """Outermost ERROR ancestor of node (a recovery container), or None."""
    container: Node | None = None
    current: Node | None = node
    while current is not None:
        if current.type == "ERROR":
            container = current
        current = current.parent
    return container


def _error_regions(tree: DocumentTree, container: Node) -> list[Node]:
    """Statement-position ERROR regions of a container, in document order.

    A statement-position container owns the whole diagnostic; its nested
    ERRORs are fallout of the same recovery event. Nested statement-position
    ERRORs are still regions, so quick fixes can target them when the
    request is on their line. Mid-line fragments never are.
    """
    regions = [container] if _statement_start(tree, container) else []
    regions += [
        n
        for n in _walk_all(container)
        if n != container and n.type == "ERROR" and _statement_start(tree, n)
    ]
    return regions


def _target_region(tree: DocumentTree, container: Node) -> Node:
    """The region a container's diagnostic points at: the first
    statement-position region, else the container itself (mid-line-only
    errors, e.g. a stray comma)."""
    regions = _error_regions(tree, container)
    return regions[0] if regions else container


def _typo_at(tree: DocumentTree, target: Node) -> tuple[str, str, int, list[str]] | None:
    """(token, kind, token_byte_len, suggestions) for a mistyped opcode or
    directive at the target region, else None.

    Valid names are not typos. Everything else goes to the fuzzy matcher,
    whose distance budget already rejects tokens like "ret" that are far
    from any real name.
    """
    row = target.start_point.row
    col = target.start_point.column
    line = tree.lines[row] if row < len(tree.lines) else ""
    line_bytes = line.encode("utf-8")
    if line_bytes[:col].strip():
        return None
    parts = line_bytes[col:].split(maxsplit=1)
    if not parts:
        return None
    token_bytes = parts[0]
    token = token_bytes.decode("utf-8", "replace")

    if token.startswith("."):
        kind = "directive"
        if token.lower() in suggest.DIRECTIVES:
            return None
        names = suggest.DIRECTIVES
    else:
        kind = "opcode"
        if token.lower() in grammar.INSTRUCTION_LOOKUP:
            return None
        names = suggest.opcode_names()
    suggestions = suggest.suggest(token, names)
    if not suggestions:
        return None
    return token, kind, len(token_bytes), suggestions


def _directive_edit(uri: str, row: int, text: str) -> types.WorkspaceEdit:
    """WorkspaceEdit inserting `text` at the start of line `row`."""
    return types.WorkspaceEdit(
        document_changes=[
            types.TextDocumentEdit(
                text_document=types.OptionalVersionedTextDocumentIdentifier(
                    uri=uri, version=None
                ),
                edits=[
                    types.TextEdit(
                        range=types.Range(
                            start=types.Position(line=row, character=0),
                            end=types.Position(line=row, character=0),
                        ),
                        new_text=text,
                    )
                ],
            )
        ]
    )


def _region_for_request(
    tree: DocumentTree, container: Node, start_row: int, end_row: int
) -> Node | None:
    """Region governing a request: one starting inside rows [start, end],
    else the last one above it. Lines below a broken statement belong to its
    recovery event; lines above the first region get None."""
    regions = _error_regions(tree, container)
    if not regions:
        return None
    target = next((r for r in regions if start_row <= r.start_point.row <= end_row), None)
    if target is None:
        target = next(
            (r for r in reversed(regions) if r.start_point.row <= start_row), None
        )
    return target


def _opcode_typo_actions(
    tree: DocumentTree,
    codec: PositionCodec,
    params: types.CodeActionParams,
    uri: str,
) -> list[types.CodeAction]:
    """Quick fixes for mistyped statement tokens (opcodes and directives)."""
    start = tree.point_from_position(codec, params.range.start)
    end = tree.point_from_position(codec, params.range.end)
    container = _outermost_error(tree.node_at(codec, params.range.start))
    if container is None:
        return []
    target = _region_for_request(tree, container, start[0], end[0])
    if target is None:
        return []

    typo = _typo_at(tree, target)
    if typo is None:
        return []
    token, kind, token_len, suggestions = typo

    row = target.start_point.row
    col = target.start_point.column
    token_range = types.Range(
        start=tree.position_from_point(codec, (row, col)),
        end=tree.position_from_point(codec, (row, col + token_len)),
    )
    return [
        types.CodeAction(
            title=f"Fix {kind} typo: '{token}' -> '{suggestion}'",
            kind=types.CodeActionKind.QuickFix,
            edit=types.WorkspaceEdit(
                document_changes=[
                    types.TextDocumentEdit(
                        text_document=types.OptionalVersionedTextDocumentIdentifier(
                            uri=uri, version=None
                        ),
                        edits=[
                            types.TextEdit(range=token_range, new_text=suggestion)
                        ],
                    )
                ]
            ),
        )
        for suggestion in suggestions
    ]


def code_actions(
    tree: DocumentTree,
    codec: PositionCodec,
    params: types.CodeActionParams,
    uri: str,
):
    """Quick fixes derived from the parse tree at the requested range."""
    actions = []
    root = tree.tree.root_node

    # Missing .super: the grammar requires it, and in a broken file the
    # class_directive may sit at root level.
    directive = _find_first(root, "class_directive")
    has_super = _find_first(root, "super_directive") is not None
    if directive is not None and not has_super:
        row = directive.end_point.row + 1
        actions.append(
            types.CodeAction(
                title="Add missing .super directive",
                kind=types.CodeActionKind.QuickFix,
                edit=_directive_edit(uri, row, ".super Ljava/lang/Object;\n"),
            )
        )

    # Method without .locals/.registers (also a parse error).
    for method in _walk(root):
        if method.type != "method_definition":
            continue
        if any(
            c.type in ("locals_directive", "registers_directive")
            for c in method.named_children
        ):
            continue
        sig = _method_signature(method)
        if sig is None:
            continue
        row = sig.end_point.row + 1
        actions.append(
            types.CodeAction(
                title="Add missing .locals directive",
                kind=types.CodeActionKind.QuickFix,
                edit=_directive_edit(uri, row, "    .locals 0\n"),
            )
        )

    # Opcode/directive typos.
    actions.extend(_opcode_typo_actions(tree, codec, params, uri))
    return actions


def document_symbols(
    tree: DocumentTree, codec: PositionCodec
) -> list[types.DocumentSymbol]:
    root = tree.tree.root_node
    class_def = _find_first(root, "class_definition")
    if class_def is None:
        return []

    children = []
    for node in class_def.children:
        if node.type == "method_definition":
            sig = _method_signature(node)
            ident = _child(sig, "method_identifier") if sig is not None else None
            if ident is None:
                continue
            name = _text(ident)
            kind = (
                types.SymbolKind.Constructor
                if name in ("<init>", "<clinit>")
                else types.SymbolKind.Method
            )
            children.append(
                types.DocumentSymbol(
                    name=name,
                    kind=kind,
                    range=tree.range_from_node(codec, node),
                    selection_range=tree.range_from_node(codec, ident),
                    detail=_text(sig) if sig is not None else None,
                )
            )
        elif node.type == "field_definition":
            ident = _child(node, "field_identifier")
            if ident is None:
                continue
            modifiers = _child(node, "access_modifiers")
            is_enum = modifiers is not None and "enum" in _text(modifiers).split()
            field_type = _child(node, "field_type")
            children.append(
                types.DocumentSymbol(
                    name=_text(ident),
                    kind=types.SymbolKind.EnumMember if is_enum else types.SymbolKind.Field,
                    range=tree.range_from_node(codec, node),
                    selection_range=tree.range_from_node(codec, ident),
                    detail=_text(field_type) if field_type is not None else None,
                )
            )

    directive = _child(class_def, "class_directive")
    class_ident = _child(directive, "class_identifier") if directive is not None else None
    if class_ident is None:
        return children
    return [
        types.DocumentSymbol(
            name=_text(class_ident),
            kind=types.SymbolKind.Class,
            range=tree.range_from_node(codec, class_def),
            selection_range=tree.range_from_node(codec, class_ident),
            children=children,
        )
    ]


def _error_hover(
    tree: DocumentTree,
    codec: PositionCodec,
    container: Node,
    position: types.Position,
) -> types.Hover | None:
    """Hover inside a recovery container: the governing typo suggestion, or
    None. Semantic hover never applies here; node types inside a container
    are parser reconstructions (a junk `body` can adopt a typo as its
    field_identifier)."""
    row, _ = tree.point_from_position(codec, position)
    target = _region_for_request(tree, container, row, row)
    if target is None:
        return None
    typo = _typo_at(tree, target)
    if typo is None:
        return None
    token, kind, token_len, suggestions = typo
    point = target.start_point
    return types.Hover(
        contents=types.MarkupContent(
            kind=types.MarkupKind.Markdown,
            value=f"**Unknown {kind}** `{token}`\n\nDid you mean `{suggestions[0]}`?",
        ),
        range=types.Range(
            start=tree.position_from_point(codec, (point.row, point.column)),
            end=tree.position_from_point(codec, (point.row, point.column + token_len)),
        ),
    )


def symbol_hover(tree: DocumentTree, node: Node) -> str | None:
    if node.type == "method_identifier":
        method = _enclosing(node, "method_definition")
        if method is not None:
            sig = _method_signature(method)
            return f"**Method** `{_text(sig)}`\n\nClass: `{_class_name(tree)}`" if sig else None
        fms = _enclosing(node, "full_method_signature")
        if fms is not None:
            return f"**Method reference** `{_text(fms)}`"

    if node.type == "field_identifier":
        field_def = _enclosing(node, "field_definition")
        if field_def is not None:
            return f"**Field**\n\n```\n{_text(field_def)}\n```"
        body = _enclosing(node, "body")
        if body is not None:
            return f"**Field reference** `{_text(body)}`"

    if node.type == "label":
        method = _enclosing(node, "method_definition")
        if method is None:
            return None
        target = _text(node)
        refs = sum(
            1
            for n in _walk(method)
            if n.type == "label"
            and n.parent is not None
            and n.parent.type in LABEL_REFERENCE_PARENTS
            and _text(n) == target
        )
        return f"**Label** `{target}`\n\n{refs} reference(s) in this method"

    if node.type in ("variable", "parameter"):
        method = _enclosing(node, "method_definition")
        if method is None:
            return None
        sig = _method_signature(method)
        kind = "Parameter register" if node.type == "parameter" else "Register"
        return f"**{kind}** `{_text(node)}`\n\nMethod: `{_text(sig)}`" if sig else None

    class_ident = (
        node if node.type == "class_identifier" else _enclosing(node, "class_identifier")
    )
    if class_ident is not None:
        return f"**Class** `{_text(class_ident)}`"

    return None


def _error_diagnostics(
    tree: DocumentTree, codec: PositionCodec
) -> list[types.Diagnostic]:
    """One diagnostic per outermost ERROR (recovery container), at its first
    statement-position region.

    Container spans are recovery regions, not error locations: a typo can
    poison the directive above it (the container then starts mid-line while
    the real error is a nested statement-position ERROR), and a
    statement-position container can hold mid-line fallout (an orphaned '>').
    Several bad statements may merge into one container; one diagnostic per
    container matches one recovery event.

    A first token that fuzzy-matches a real opcode or directive adds a
    "Did you mean ...?" to the message.
    """
    diagnostics = []
    for container in _walk_all(tree.tree.root_node):
        if container.type != "ERROR" or _outermost_error(container) != container:
            continue

        target = _target_region(tree, container)
        start = target.start_point
        end = target.end_point
        line = tree.lines[start.row] if start.row < len(tree.lines) else ""
        if end.row != start.row:
            end_point = (start.row, len(line.encode("utf-8")))
        else:
            end_point = (end.row, end.column)

        message = "Syntax error"
        typo = _typo_at(tree, target)
        if typo is not None:
            token, kind, _, suggestions = typo
            message = (
                f"Syntax error: unknown {kind} '{token}'. "
                f"Did you mean '{suggestions[0]}'?"
            )
        diagnostics.append(
            types.Diagnostic(
                range=types.Range(
                    start=tree.position_from_point(codec, (start.row, start.column)),
                    end=tree.position_from_point(codec, end_point),
                ),
                severity=types.DiagnosticSeverity.Error,
                source="smalisp",
                message=message,
            )
        )
    return diagnostics


def _missing_diagnostics(
    tree: DocumentTree, codec: PositionCodec
) -> list[types.Diagnostic]:
    """`Expected '<type>'` for parser-inserted missing nodes, deduplicated.

    Missing opcode tokens are the parser's recovery guess, never user
    intent, so they are skipped; structural omissions like a missing
    `.end method` are reported.
    """
    diagnostics = []
    seen = set()
    for node in _walk_all(tree.tree.root_node):
        if not node.is_missing:
            continue
        if grammar.find_instruction(node.type) is not None:
            continue
        key = (node.start_byte, node.type)
        if key in seen:
            continue
        seen.add(key)
        diagnostics.append(
            types.Diagnostic(
                range=tree.range_from_node(codec, node),
                severity=types.DiagnosticSeverity.Error,
                source="smalisp",
                message=f"Expected '{node.type}'",
            )
        )
    return diagnostics


def _incomplete_statement_diagnostics(
    tree: DocumentTree, codec: PositionCodec
) -> list[types.Diagnostic]:
    """Statements missing required operands.

    The grammar accepts a bare opcode as a complete expression, so `const`
    without operands parses silently. grammar.yaml's syntax string documents
    the required operand groups; fewer named operands than that is an error.
    """
    diagnostics = []
    for node in _walk(tree.tree.root_node):
        if node.type != "expression" or _outermost_error(node) is not None:
            continue
        opcode = _child(node, "opcode")
        if opcode is None:
            continue
        name = _text(opcode)
        instruction = grammar.find_instruction(name)
        if instruction is None:
            continue  # unknown opcodes are reported separately
        required = grammar.operand_slots(instruction)
        if required == 0:
            continue
        operands = [c for c in node.children if c.is_named and c.type != "opcode"]
        if len(operands) >= required:
            continue
        start = node.start_point
        line = tree.lines[start.row] if start.row < len(tree.lines) else ""
        diagnostics.append(
            types.Diagnostic(
                range=types.Range(
                    start=tree.position_from_point(codec, (start.row, start.column)),
                    end=tree.position_from_point(
                        codec, (start.row, len(line.encode("utf-8")))
                    ),
                ),
                severity=types.DiagnosticSeverity.Error,
                source="smalisp",
                message=(
                    f"Incomplete statement: '{name}' expects "
                    f"'{instruction.get('syntax', name)}'"
                ),
            )
        )
    return diagnostics


def compute_diagnostics(
    tree: DocumentTree, codec: PositionCodec
) -> list[types.Diagnostic]:
    diagnostics = _error_diagnostics(tree, codec)
    diagnostics += _missing_diagnostics(tree, codec)
    diagnostics += _incomplete_statement_diagnostics(tree, codec)

    for node in _walk(tree.tree.root_node):
        if node.type != "opcode":
            continue
        name = _text(node)
        if not name or node.is_missing:
            # Zero-width wrapper around a missing token.
            continue
        if grammar.find_instruction(name) is None:
            diagnostics.append(
                types.Diagnostic(
                    range=tree.range_from_node(codec, node),
                    severity=types.DiagnosticSeverity.Warning,
                    source="smalisp",
                    message=f"Unknown opcode '{name}'",
                )
            )
    return diagnostics


def folding_ranges(tree: DocumentTree) -> list[types.FoldingRange]:
    ranges = []
    for node in _walk(tree.tree.root_node):
        if node.type not in FOLDABLE_TYPES:
            continue
        start_row = node.start_point.row
        end_row = node.end_point.row
        if node.end_point.column == 0:
            end_row -= 1
        if end_row > start_row:
            ranges.append(
                types.FoldingRange(
                    start_line=start_row,
                    end_line=end_row,
                    kind=types.FoldingRangeKind.Region,
                )
            )
    return ranges


def selection_ranges(
    tree: DocumentTree,
    codec: PositionCodec,
    positions: Sequence[types.Position],
) -> list[types.SelectionRange]:
    results = []
    for position in positions:
        node = tree.node_at(codec, position)
        ranges = []
        seen = set()
        current = node
        while current is not None:
            rng = tree.range_from_node(codec, current)
            key = (
                rng.start.line,
                rng.start.character,
                rng.end.line,
                rng.end.character,
            )
            if key not in seen:
                seen.add(key)
                ranges.append(rng)
            current = current.parent
        # Chain is outermost-first: the leaf is the innermost range, per spec.
        selection: types.SelectionRange | None = None
        for rng in reversed(ranges):
            selection = types.SelectionRange(range=rng, parent=selection)
        if selection is not None:
            results.append(selection)
    return results


def _opcode_prefix(tree: DocumentTree, node: Node, row: int, col: int, line_bytes: bytes) -> str | None:
    """Opcode prefix being typed at (row, col), or None outside opcode position."""
    ctx = tree.statement_context(node)
    if ctx is None:
        return None

    if ctx.type == "expression":
        opcode = _child(ctx, "opcode")
        if opcode is None or opcode.start_point.row != row:
            return None
        start = opcode.start_point.column
        end = opcode.end_point.column
        if start <= col <= end:
            return line_bytes[start:col].decode("utf-8")
        return None

    if ctx.type == "ERROR":
        if ctx.parent is None or ctx.parent.type not in (
            "method_definition",
            "class_definition",
        ):
            return None
        if ctx.start_point.row != row:
            return None
        start = ctx.start_point.column
        # A complete opcode before the cursor means argument position.
        for child in ctx.children:
            if child.type == "opcode" and tuple(child.end_point) <= (row, col):
                return None
        if line_bytes[:start].strip():
            return None
        return line_bytes[start:col].decode("utf-8")

    # method_definition / class_definition: fresh statement line.
    if line_bytes[:col].strip():
        return None
    return ""


def _label_completions(tree: DocumentTree, node: Node, row: int, col: int, line_bytes: bytes):
    """Label completions when the cursor is on a label reference."""
    if node.type != "label":
        return None
    if node.parent is None or node.parent.type not in LABEL_REFERENCE_PARENTS:
        return None
    if node.start_point.row != row:
        return None
    method = _enclosing(node, "method_definition")
    if method is None:
        return None
    prefix = line_bytes[node.start_point.column : col].decode("utf-8")
    items = [
        types.CompletionItem(
            label=name,
            kind=types.CompletionItemKind.Reference,
            insert_text=name,
        )
        for definition in _label_definitions(method)
        if (name := _text(definition)).startswith(prefix)
    ]
    return items or None


def register(
    server: LanguageServer,
    trees: TreeStore,
    index: WorkspaceIndex | None = None,
) -> None:
    def get_tree(ls: LanguageServer, uri: str) -> DocumentTree:
        document = ls.workspace.get_text_document(uri)
        return trees.get(uri, document.source)

    def publish_diagnostics(ls: LanguageServer, uri: str) -> None:
        tree = get_tree(ls, uri)
        ls.text_document_publish_diagnostics(
            types.PublishDiagnosticsParams(
                uri=uri,
                diagnostics=compute_diagnostics(tree, ls.workspace.position_codec),
            )
        )

    @server.feature(
        types.TEXT_DOCUMENT_COMPLETION,
        types.CompletionOptions(resolve_provider=False, trigger_characters=[" ", "\t"]),
    )
    def completion(ls: LanguageServer, params: types.CompletionParams):
        tree = get_tree(ls, params.text_document.uri)
        codec = ls.workspace.position_codec
        row, col = tree.point_from_position(codec, params.position)
        node = tree.node_at(codec, params.position)
        line = tree.lines[row] if row < len(tree.lines) else ""
        line_bytes = line.encode("utf-8")

        prefix = _opcode_prefix(tree, node, row, col, line_bytes)
        if prefix is not None:
            if prefix == "":
                context = params.context
                if context is None or context.trigger_kind != types.CompletionTriggerKind.Invoked:
                    return None
            items = grammar.completion_items(prefix)
            if items:
                return types.CompletionList(is_incomplete=False, items=items)
            return None

        items = _label_completions(tree, node, row, col, line_bytes)
        if items:
            return types.CompletionList(is_incomplete=False, items=items)

        items = _reference_completions(tree, node, row, col, line_bytes, index)
        if items:
            return types.CompletionList(is_incomplete=False, items=items)
        return None

    @server.feature(types.TEXT_DOCUMENT_HOVER)
    def hover(ls: LanguageServer, params: types.HoverParams):
        tree = get_tree(ls, params.text_document.uri)
        codec = ls.workspace.position_codec
        node = tree.node_at(codec, params.position)

        if node.type == "opcode":
            instruction = grammar.find_instruction(_text(node))
            if instruction is None:
                return None
            return types.Hover(
                contents=types.MarkupContent(
                    kind=types.MarkupKind.Markdown,
                    value=grammar.hover_markdown(instruction),
                ),
                range=tree.range_from_node(codec, node),
            )

        container = _outermost_error(node)
        if container is not None:
            return _error_hover(tree, codec, container, params.position)

        markdown = symbol_hover(tree, node)
        if markdown is None:
            return None
        return types.Hover(
            contents=types.MarkupContent(kind=types.MarkupKind.Markdown, value=markdown),
            range=tree.range_from_node(codec, node),
        )

    @server.feature(types.TEXT_DOCUMENT_DEFINITION)
    def definition(ls: LanguageServer, params: types.DefinitionParams):
        tree = get_tree(ls, params.text_document.uri)
        return find_definition(
            tree,
            ls.workspace.position_codec,
            params.position,
            params.text_document.uri,
            index,
        )

    @server.feature(types.TEXT_DOCUMENT_DOCUMENT_SYMBOL)
    def document_symbol(ls: LanguageServer, params: types.DocumentSymbolParams):
        tree = get_tree(ls, params.text_document.uri)
        return document_symbols(tree, ls.workspace.position_codec)

    @server.feature(types.TEXT_DOCUMENT_FOLDING_RANGE)
    def folding_range(ls: LanguageServer, params: types.FoldingRangeParams):
        tree = get_tree(ls, params.text_document.uri)
        return folding_ranges(tree)

    @server.feature(types.TEXT_DOCUMENT_SELECTION_RANGE)
    def selection_range(ls: LanguageServer, params: types.SelectionRangeParams):
        tree = get_tree(ls, params.text_document.uri)
        return selection_ranges(tree, ls.workspace.position_codec, params.positions)

    @server.feature(types.TEXT_DOCUMENT_REFERENCES)
    def references(ls: LanguageServer, params: types.ReferenceParams):
        tree = get_tree(ls, params.text_document.uri)
        codec = ls.workspace.position_codec
        node = tree.node_at(codec, params.position)
        include = params.context.include_declaration if params.context else True
        return find_references(
            tree, codec, node, params.text_document.uri, index, include
        )

    @server.feature(types.TEXT_DOCUMENT_RENAME)
    def rename(ls: LanguageServer, params: types.RenameParams):
        tree = get_tree(ls, params.text_document.uri)
        codec = ls.workspace.position_codec
        node = tree.node_at(codec, params.position)
        return build_rename_edit(
            tree, codec, node, params.text_document.uri, params.new_name, index
        )

    @server.feature(types.TEXT_DOCUMENT_CODE_ACTION)
    def code_action(ls: LanguageServer, params: types.CodeActionParams):
        tree = get_tree(ls, params.text_document.uri)
        return code_actions(
            tree, ls.workspace.position_codec, params, params.text_document.uri
        )

    @server.feature(types.WORKSPACE_SYMBOL)
    def workspace_symbol(ls: LanguageServer, params: types.WorkspaceSymbolParams):
        if index is None:
            return []
        codec = ls.workspace.position_codec
        symbols = []
        for key, path, span in index.search_defs(params.query):
            locations = index.to_locations([(path, span)], codec)
            if not locations:
                continue
            kind = {
                "class": types.SymbolKind.Class,
                "method": types.SymbolKind.Method,
                "field": types.SymbolKind.Field,
            }[key[0]]
            name = key[-1]
            container = None
            if key[0] == "method":
                name = name.split("(", 1)[0]
                container = key[1]
            elif key[0] == "field":
                container = key[1]
            symbols.append(
                types.SymbolInformation(
                    name=name,
                    kind=kind,
                    location=locations[0],
                    container_name=container,
                )
            )
        return symbols

    @server.feature(types.INITIALIZED)
    def initialized(ls: LanguageServer, params: types.InitializedParams):
        if index is None:
            return
        roots = _workspace_paths(ls)
        if not roots:
            return
        threading.Thread(target=index.build, args=(roots,), daemon=True).start()

    @server.feature(types.TEXT_DOCUMENT_DID_OPEN)
    def did_open(ls: LanguageServer, params: types.DidOpenTextDocumentParams):
        uri = params.text_document.uri
        publish_diagnostics(ls, uri)
        if index is not None:
            path = to_fs_path(uri)
            if path:
                index.update_file(path, params.text_document.text)

    @server.feature(types.TEXT_DOCUMENT_DID_CHANGE)
    def did_change(ls: LanguageServer, params: types.DidChangeTextDocumentParams):
        uri = params.text_document.uri
        publish_diagnostics(ls, uri)
        if index is not None:
            path = to_fs_path(uri)
            if path:
                document = ls.workspace.get_text_document(uri)
                index.update_file(path, document.source)

    @server.feature(types.TEXT_DOCUMENT_DID_CLOSE)
    def did_close(ls: LanguageServer, params: types.DidCloseTextDocumentParams):
        trees.evict(params.text_document.uri)


def _workspace_paths(ls: LanguageServer) -> list[str]:
    paths = []
    for folder in ls.workspace.folders.values():
        path = to_fs_path(folder.uri)
        if path:
            paths.append(path)
    if not paths and ls.workspace.root_uri:
        path = to_fs_path(ls.workspace.root_uri)
        if path:
            paths.append(path)
    return paths
