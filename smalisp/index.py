"""Cross-file workspace symbol index for smali projects.

Indexes every .smali file under the workspace roots: class, method, and field
definitions plus all references to them. Lookups return tree-point spans;
conversion to LSP ranges happens at query time against the requesting
workspace's position codec, so results respect the negotiated encoding.

Thread-safety: the initial build runs on a background thread while handlers
serve lookups on the event loop. All map access is lock-protected; files are
parsed outside the lock and merged under it.
"""

from __future__ import annotations

import multiprocessing
import os
import threading
from dataclasses import dataclass, field
from pathlib import Path

from lsprotocol import types
from pygls.uris import from_fs_path

from smalisp.nodes import _child, _text, _walk
from smalisp.tree import DocumentTree, TreeStore

Point = tuple[int, int]
# Flat (start_row, start_col, end_row, end_col) to keep memory low on large
# workspaces — reference spans number in the hundreds of thousands.
Span = tuple[int, int, int, int]
# Definition/reference keys:
#   ("class", class_name)
#   ("method", class_name, signature_text)   e.g. ("method", "Lvn0;", "a()V")
#   ("field", class_name, field_name)
Key = tuple


def _span(node) -> Span:
    return (
        node.start_point.row,
        node.start_point.column,
        node.end_point.row,
        node.end_point.column,
    )


@dataclass
class FileEntry:
    path: str
    class_name: str | None = None
    definitions: dict[Key, Span] = field(default_factory=dict)
    references: dict[Key, list[Span]] = field(default_factory=dict)


def index_tree(tree: DocumentTree, path: str) -> FileEntry:
    """Extract definitions and references from one parsed file."""
    root = tree.tree.root_node
    entry = FileEntry(path=path)

    for node in _walk(root):
        if node.type == "class_directive":
            ident = _child(node, "class_identifier")
            if ident is not None:
                entry.class_name = _text(ident)
                entry.definitions[("class", entry.class_name)] = _span(ident)
            break

    class_name = entry.class_name
    for node in _walk(root):
        if node.type == "method_definition" and class_name is not None:
            sig = _child(node, "method_signature")
            if sig is not None:
                ident = _child(sig, "method_identifier")
                if ident is not None:
                    entry.definitions[("method", class_name, _text(sig))] = _span(ident)
        elif node.type == "field_definition" and class_name is not None:
            ident = _child(node, "field_identifier")
            if ident is not None:
                entry.definitions[("field", class_name, _text(ident))] = _span(ident)
        elif node.type == "full_method_signature":
            class_ident = _child(node, "class_identifier")
            sig = _child(node, "method_signature")
            if class_ident is not None and sig is not None:
                ident = _child(sig, "method_identifier")
                if ident is not None:
                    key = ("method", _text(class_ident), _text(sig))
                    entry.references.setdefault(key, []).append(_span(ident))
        elif node.type == "body":
            class_ident = _child(node, "class_identifier")
            field_ident = _child(node, "field_identifier")
            if class_ident is not None and field_ident is not None:
                key = ("field", _text(class_ident), _text(field_ident))
                entry.references.setdefault(key, []).append(_span(field_ident))
        elif node.type == "class_identifier":
            # Every class_identifier is a class reference except the class
            # definition's own (its parent is the class_directive).
            if node.parent is not None and node.parent.type == "class_directive":
                continue
            key = ("class", _text(node))
            entry.references.setdefault(key, []).append(_span(node))

    return entry


def _index_chunk(paths: list[str]) -> list[FileEntry]:
    """Parse and index a chunk of files. Runs in a worker process."""
    entries = []
    for path in paths:
        try:
            source = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        entries.append(index_tree(DocumentTree(source), path))
    return entries


class WorkspaceIndex:
    def __init__(self, trees: TreeStore) -> None:
        self._trees = trees
        self._lock = threading.Lock()
        self._entries: dict[str, FileEntry] = {}
        self._defs: dict[Key, list[tuple[str, Span]]] = {}
        self._refs: dict[Key, list[tuple[str, Span]]] = {}

    def build(self, roots: list[str], workers: int | None = None) -> None:
        """Index all .smali files under roots. Call from a worker thread.

        With workers > 1 the parse+walk work is spread across processes (the
        Python tree walk is GIL-bound, so threads would not help).
        """
        files = []
        for root in roots:
            files.extend(str(p) for p in sorted(Path(root).rglob("*.smali")))
        if not files:
            return
        if workers is None:
            workers = max(1, min(os.cpu_count() or 1, 8))
        if workers == 1:
            for path in files:
                self.update_file(path)
            return
        chunk_size = max(1, len(files) // (workers * 4))
        chunks = [files[i : i + chunk_size] for i in range(0, len(files), chunk_size)]
        with multiprocessing.Pool(workers) as pool:
            for entries in pool.imap_unordered(_index_chunk, chunks):
                with self._lock:
                    for entry in entries:
                        self._merge_locked(entry)

    def update_file(self, path: str, source: str | None = None) -> None:
        uri = from_fs_path(path)
        if source is None:
            # Background bulk indexing: parse without populating the shared
            # TreeStore (that cache is for open documents only).
            try:
                source = Path(path).read_text(encoding="utf-8", errors="replace")
            except OSError:
                return
            tree = DocumentTree(source)
        else:
            # Open document: share the handler-facing cache.
            tree = self._trees.get(uri, source)
        entry = index_tree(tree, path)
        with self._lock:
            self._merge_locked(entry)

    def _merge_locked(self, entry: FileEntry) -> None:
        self._remove_locked(entry.path)
        self._entries[entry.path] = entry
        for key, span in entry.definitions.items():
            self._defs.setdefault(key, []).append((entry.path, span))
        for key, spans in entry.references.items():
            self._refs.setdefault(key, []).extend((entry.path, s) for s in spans)

    def remove_file(self, path: str) -> None:
        with self._lock:
            self._remove_locked(path)

    def _remove_locked(self, path: str) -> None:
        entry = self._entries.pop(path, None)
        if entry is None:
            return
        for key in entry.definitions:
            locations = self._defs.get(key)
            if locations:
                remaining = [loc for loc in locations if loc[0] != path]
                if remaining:
                    self._defs[key] = remaining
                else:
                    del self._defs[key]
        for key in entry.references:
            locations = self._refs.get(key)
            if locations:
                remaining = [loc for loc in locations if loc[0] != path]
                if remaining:
                    self._refs[key] = remaining
                else:
                    del self._refs[key]

    def lookup_def(self, key: Key) -> list[tuple[str, Span]]:
        with self._lock:
            return list(self._defs.get(key, []))

    def lookup_refs(self, key: Key) -> list[tuple[str, Span]]:
        with self._lock:
            return list(self._refs.get(key, []))

    def search_defs(self, query: str, limit: int = 100) -> list[tuple[Key, str, Span]]:
        """Definitions whose name contains the query (case-insensitive)."""
        query = query.lower()
        with self._lock:
            results = []
            for key, locations in self._defs.items():
                if query not in key[-1].lower():
                    continue
                for path, span in locations:
                    results.append((key, path, span))
                    if len(results) >= limit:
                        return results
            return results

    def complete_classes(self, prefix: str, limit: int = 50) -> list[str]:
        prefix = prefix.lower()
        with self._lock:
            names = [
                key[1]
                for key in self._defs
                if key[0] == "class" and key[1].lower().startswith(prefix)
            ]
            return sorted(names)[:limit]

    def complete_members(self, kind: str, class_name: str, prefix: str, limit: int = 50) -> list[str]:
        """Method signatures or field names of a class, filtered by prefix."""
        prefix = prefix.lower()
        with self._lock:
            names = []
            for key in self._defs:
                if key[0] != kind or key[1] != class_name:
                    continue
                name = key[2]
                if kind == "method":
                    name = name.split("(", 1)[0]
                if name.lower().startswith(prefix):
                    names.append(key[2] if kind == "method" else name)
            return sorted(set(names))[:limit]

    def _tree_for(self, path: str, uri: str) -> DocumentTree | None:
        tree = self._trees.peek(uri)
        if tree is not None:
            return tree
        try:
            source = Path(path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        return DocumentTree(source)

    def to_locations(self, results: list[tuple[str, Span]], codec) -> list[types.Location]:
        locations = []
        for path, span in results:
            uri = from_fs_path(path)
            tree = self._tree_for(path, uri)
            if tree is None:
                continue
            locations.append(
                types.Location(
                    uri=uri,
                    range=types.Range(
                        start=tree.position_from_point(codec, (span[0], span[1])),
                        end=tree.position_from_point(codec, (span[2], span[3])),
                    ),
                )
            )
        return locations

    def lookup_class(self, class_name: str, codec) -> list[types.Location] | None:
        return self.to_locations(self.lookup_def(("class", class_name)), codec) or None

    def lookup_method(self, class_name: str, sig: str, codec) -> list[types.Location] | None:
        return self.to_locations(self.lookup_def(("method", class_name, sig)), codec) or None

    def lookup_field(self, class_name: str, field_name: str, codec) -> list[types.Location] | None:
        return self.to_locations(self.lookup_def(("field", class_name, field_name)), codec) or None
