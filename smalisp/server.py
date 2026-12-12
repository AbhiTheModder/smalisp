"""smalisp language server instance."""

from pygls.lsp.server import LanguageServer

from smalisp import features
from smalisp.index import WorkspaceIndex
from smalisp.tree import TreeStore

server = LanguageServer("smalisp", "0.2.0")
trees = TreeStore()
index = WorkspaceIndex(trees)

features.register(server, trees, index)
