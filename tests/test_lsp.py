"""End-to-end LSP smoke tests: spawn the server over stdio and speak JSON-RPC."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "smali"


class LspClient:
    def __init__(self) -> None:
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "smalisp"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        # Popen types the streams as Optional; store them narrowed.
        stdin, stdout, stderr = self.proc.stdin, self.proc.stdout, self.proc.stderr
        assert stdin is not None and stdout is not None and stderr is not None
        self.stdin = stdin
        self.stdout = stdout
        self.stderr = stderr
        self._next_id = 1

    def _write(self, msg: dict) -> None:
        body = json.dumps(msg).encode()
        self.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        self.stdin.flush()

    def _read(self) -> dict:
        headers = {}
        while True:
            line = self.stdout.readline()
            if not line:
                stderr = self.stderr.read().decode()
                raise EOFError(f"server closed stdout.\nstderr:\n{stderr}")
            line = line.strip()
            if not line:
                break
            key, value = line.decode().split(":", 1)
            headers[key.strip().lower()] = value.strip()
        body = self.stdout.read(int(headers["content-length"]))
        return json.loads(body)

    def request(self, method: str, params: dict | None = None) -> dict:
        rid = self._next_id
        self._next_id += 1
        msg = {"jsonrpc": "2.0", "id": rid, "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)
        while True:
            resp = self._read()
            if "method" in resp and "id" in resp:
                # Server->client request: reply with null so it never blocks.
                self._write({"jsonrpc": "2.0", "id": resp["id"], "result": None})
                continue
            if resp.get("id") == rid:
                return resp

    def notify(self, method: str, params: dict | None = None) -> None:
        msg = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            msg["params"] = params
        self._write(msg)

    def read_notification(self, method: str) -> dict:
        """Read messages until a notification with the given method arrives."""
        while True:
            msg = self._read()
            if "method" in msg and "id" in msg:
                self._write({"jsonrpc": "2.0", "id": msg["id"], "result": None})
                continue
            if msg.get("method") == method:
                return msg

    def close(self) -> None:
        try:
            self.request("shutdown")
            self.notify("exit")
            self.proc.wait(timeout=10)
        except (EOFError, BrokenPipeError, subprocess.TimeoutExpired):
            self.proc.kill()


@pytest.fixture()
def client():
    c = LspClient()
    yield c
    c.close()


def initialize(client: LspClient) -> dict:
    resp = client.request(
        "initialize",
        {
            "processId": None,
            "rootUri": FIXTURES.as_uri(),
            "capabilities": {},
        },
    )
    client.notify("initialized", {})
    return resp


def open_document(client: LspClient, name: str) -> str:
    path = FIXTURES / name
    uri = path.as_uri()
    client.notify(
        "textDocument/didOpen",
        {
            "textDocument": {
                "uri": uri,
                "languageId": "smali",
                "version": 1,
                "text": path.read_text(),
            }
        },
    )
    return uri


def open_inline(client: LspClient, uri: str, text: str) -> str:
    client.notify(
        "textDocument/didOpen",
        {
            "textDocument": {
                "uri": uri,
                "languageId": "smali",
                "version": 1,
                "text": text,
            }
        },
    )
    return uri


def test_initialize_advertises_auto_capabilities(client):
    resp = initialize(client)
    assert "result" in resp, resp
    caps = resp["result"]["capabilities"]
    assert caps.get("hoverProvider") is True
    assert "completionProvider" in caps
    assert resp["result"]["serverInfo"]["name"] == "smalisp"


def test_hover_opcode(client):
    initialize(client)
    uri = open_document(client, "tz1.smali")
    # Line 10 (0-indexed): `    if-nez p0, :cond_0`; token spans chars 4..11.
    resp = client.request(
        "textDocument/hover",
        {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 6}},
    )
    assert "result" in resp, resp
    hover = resp["result"]
    assert hover is not None
    contents = hover["contents"]
    assert contents["kind"] == "markdown"
    assert "if-nez" in contents["value"]
    assert "0x39" in contents["value"]


def test_completion_opcode_prefix(client):
    initialize(client)
    uri = open_document(client, "tz1.smali")
    resp = client.request(
        "textDocument/completion",
        {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 6}},
    )
    assert "result" in resp, resp
    items = resp["result"]["items"]
    labels = {item["label"] for item in items}
    assert "if-nez" in labels
    assert all(label.startswith("if") for label in labels)


def test_hover_on_register_shows_register_info(client):
    initialize(client)
    uri = open_document(client, "tz1.smali")
    # Character 12 is inside `p0`.
    resp = client.request(
        "textDocument/hover",
        {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 12}},
    )
    assert "result" in resp, resp
    hover = resp["result"]
    assert hover is not None
    assert "p0" in hover["contents"]["value"]
    assert "Parameter register" in hover["contents"]["value"]


def test_completion_in_argument_position_returns_null(client):
    initialize(client)
    uri = open_document(client, "tz1.smali")
    resp = client.request(
        "textDocument/completion",
        {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 12}},
    )
    assert resp["result"] is None


def test_definition_label_reference(client):
    initialize(client)
    uri = open_document(client, "tz1.smali")
    # Line 10: `    if-nez p0, :cond_0`; char 18 is inside the label reference.
    resp = client.request(
        "textDocument/definition",
        {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 18}},
    )
    assert "result" in resp, resp
    locations = resp["result"]
    assert len(locations) == 1
    assert locations[0]["uri"] == uri
    # Definition is the own-line `:cond_0` on line 17.
    assert locations[0]["range"]["start"]["line"] == 17


def test_document_symbols(client):
    initialize(client)
    uri = open_document(client, "HandWritten.smali")
    resp = client.request(
        "textDocument/documentSymbol", {"textDocument": {"uri": uri}}
    )
    assert "result" in resp, resp
    symbols = resp["result"]
    assert len(symbols) == 1
    assert symbols[0]["name"] == "LHandWritten;"
    names = {child["name"] for child in symbols[0]["children"]}
    assert names == {"myField", "helper", "test"}


def test_folding_range(client):
    initialize(client)
    uri = open_document(client, "HandWritten.smali")
    resp = client.request(
        "textDocument/foldingRange", {"textDocument": {"uri": uri}}
    )
    assert "result" in resp, resp
    spans = {(r["startLine"], r["endLine"]) for r in resp["result"]}
    assert (5, 8) in spans  # helper method
    assert (10, 23) in spans  # test method


def test_selection_range(client):
    initialize(client)
    uri = open_document(client, "HandWritten.smali")
    # Line 15: `    const/4 v0, 0x1`; char 13 is inside v0.
    resp = client.request(
        "textDocument/selectionRange",
        {
            "textDocument": {"uri": uri},
            "positions": [{"line": 15, "character": 13}],
        },
    )
    assert "result" in resp, resp
    innermost = resp["result"][0]
    assert innermost["range"]["start"]["line"] == 15
    # Parent chain walks outward and eventually covers the whole file.
    node = innermost
    while "parent" in node:
        node = node["parent"]
    assert node["range"]["start"]["line"] == 0


def test_label_completion(client):
    initialize(client)
    uri = open_document(client, "tz1.smali")
    # Char 18 is inside the `:cond_0` reference (after `:co`).
    resp = client.request(
        "textDocument/completion",
        {"textDocument": {"uri": uri}, "position": {"line": 10, "character": 18}},
    )
    assert "result" in resp, resp
    labels = [item["label"] for item in resp["result"]["items"]]
    assert labels == [":cond_0"]


def test_diagnostics_published_on_did_open(client):
    initialize(client)
    # Missing .super: the grammar errors the whole file.
    bad = (
        ".class public LBad;\n.method public a()V\n"
        "    .locals 0\n    return-void\n.end method\n"
    )
    uri = open_inline(client, "file:///inline-bad.smali", bad)
    msg = client.read_notification("textDocument/publishDiagnostics")
    assert msg["params"]["uri"] == uri
    diagnostics = msg["params"]["diagnostics"]
    assert len(diagnostics) >= 1
    assert diagnostics[0]["severity"] == 1  # Error
    assert diagnostics[0]["message"] == "Syntax error"


def test_diagnostics_clean_file_publishes_empty(client):
    initialize(client)
    uri = open_document(client, "HandWritten.smali")
    msg = client.read_notification("textDocument/publishDiagnostics")
    assert msg["params"]["uri"] == uri
    assert msg["params"]["diagnostics"] == []


def test_cross_file_definition(client):
    initialize(client)
    tz1_uri = open_document(client, "tz1.smali")
    vn0_uri = open_document(client, "vn0.smali")
    # tz1 line 18: `    invoke-static {}, Lvn0;->a()V`; char 29 is on `a`.
    resp = client.request(
        "textDocument/definition",
        {"textDocument": {"uri": tz1_uri}, "position": {"line": 18, "character": 29}},
    )
    assert "result" in resp, resp
    locations = resp["result"]
    assert len(locations) == 1
    assert locations[0]["uri"] == vn0_uri


def test_cross_file_references(client):
    initialize(client)
    open_document(client, "tz1.smali")
    vn0_uri = open_document(client, "vn0.smali")
    # vn0 line 6: `.method public static synthetic a()V`; char 32 is on `a`.
    resp = client.request(
        "textDocument/references",
        {
            "textDocument": {"uri": vn0_uri},
            "position": {"line": 6, "character": 32},
            "context": {"includeDeclaration": True},
        },
    )
    assert "result" in resp, resp
    uris = {loc["uri"] for loc in resp["result"]}
    assert any(uri.endswith("tz1.smali") for uri in uris)
    assert vn0_uri in uris


def test_rename_method_cross_file(client):
    initialize(client)
    tz1_uri = open_document(client, "tz1.smali")
    vn0_uri = open_document(client, "vn0.smali")
    resp = client.request(
        "textDocument/rename",
        {
            "textDocument": {"uri": vn0_uri},
            "position": {"line": 6, "character": 32},
            "newName": "renamed",
        },
    )
    assert "result" in resp, resp
    changes = resp["result"]["documentChanges"]
    uris = {change["textDocument"]["uri"] for change in changes}
    assert uris == {tz1_uri, vn0_uri}
    for change in changes:
        assert all(edit["newText"] == "renamed" for edit in change["edits"])


def test_rename_label(client):
    initialize(client)
    uri = open_document(client, "tz1.smali")
    resp = client.request(
        "textDocument/rename",
        {
            "textDocument": {"uri": uri},
            "position": {"line": 10, "character": 18},
            "newName": ":new_label",
        },
    )
    assert "result" in resp, resp
    changes = resp["result"]["documentChanges"]
    assert len(changes) == 1
    assert changes[0]["textDocument"]["uri"] == uri
    assert len(changes[0]["edits"]) == 2


def test_workspace_symbol(client):
    initialize(client)
    open_document(client, "HandWritten.smali")
    resp = client.request("workspace/symbol", {"query": "helper"})
    assert "result" in resp, resp
    names = {symbol["name"] for symbol in resp["result"]}
    assert "helper" in names


def test_class_reference_completion(client):
    initialize(client)
    uri = open_document(client, "HandWritten.smali")
    # Line 18: `    const-class v1, LHandWritten;`; char 22 is inside the
    # class token (prefix `LHa`).
    resp = client.request(
        "textDocument/completion",
        {"textDocument": {"uri": uri}, "position": {"line": 18, "character": 22}},
    )
    assert "result" in resp, resp
    labels = [item["label"] for item in resp["result"]["items"]]
    assert "LHandWritten;" in labels


def test_code_action_capability_advertised(client):
    resp = initialize(client)
    caps = resp["result"]["capabilities"]
    assert caps.get("codeActionProvider") is True


def test_code_action_missing_super(client):
    initialize(client)
    bad = (
        ".class public LBad;\n.method public a()V\n"
        "    .locals 0\n    return-void\n.end method\n"
    )
    uri = open_inline(client, "file:///inline-nosuper.smali", bad)
    client.read_notification("textDocument/publishDiagnostics")
    resp = client.request(
        "textDocument/codeAction",
        {
            "textDocument": {"uri": uri},
            "range": {
                "start": {"line": 0, "character": 0},
                "end": {"line": 0, "character": 0},
            },
            "context": {"diagnostics": []},
        },
    )
    assert "result" in resp, resp
    titles = [a["title"] for a in resp["result"]]
    assert "Add missing .super directive" in titles


def test_code_action_opcode_typo(client):
    initialize(client)
    typo = (
        ".class public LTest;\n.super Ljava/lang/Object;\n.method public a()V\n"
        "    .locals 0\n    retur-void\n.end method\n"
    )
    uri = open_inline(client, "file:///inline-typo.smali", typo)
    client.read_notification("textDocument/publishDiagnostics")
    resp = client.request(
        "textDocument/codeAction",
        {
            "textDocument": {"uri": uri},
            "range": {
                "start": {"line": 4, "character": 6},
                "end": {"line": 4, "character": 6},
            },
            "context": {"diagnostics": []},
        },
    )
    assert "result" in resp, resp
    titles = [a["title"] for a in resp["result"]]
    assert any("return-void" in t for t in titles), titles


def test_rename_label_without_colon(client):
    """Regression: renaming to 'cond_1' must keep the ':' prefix."""
    initialize(client)
    uri = open_document(client, "tz1.smali")
    resp = client.request(
        "textDocument/rename",
        {
            "textDocument": {"uri": uri},
            "position": {"line": 10, "character": 18},
            "newName": "cond_1",
        },
    )
    assert "result" in resp, resp
    changes = resp["result"]["documentChanges"]
    edits = changes[0]["edits"]
    assert len(edits) == 2
    assert all(e["newText"] == ":cond_1" for e in edits)


def test_typo_diagnostic_on_correct_line_and_code_action(client):
    """End-to-end regression for the reported bug: a cnst/4 typo must be
    diagnosed on its own line (not the .local line above it) and get a
    typo-fix code action."""
    initialize(client)
    source = (FIXTURES / "HandWritten.smali").read_text().replace("const/4", "cnst/4")
    uri = open_inline(client, "file:///inline-typo2.smali", source)
    msg = client.read_notification("textDocument/publishDiagnostics")
    diagnostics = msg["params"]["diagnostics"]
    error_lines = [d["range"]["start"]["line"] for d in diagnostics]
    assert error_lines == [15]  # exactly one error, on the typo line itself

    resp = client.request(
        "textDocument/codeAction",
        {
            "textDocument": {"uri": uri},
            "range": {
                "start": {"line": 15, "character": 6},
                "end": {"line": 15, "character": 6},
            },
            "context": {"diagnostics": []},
        },
    )
    assert "result" in resp, resp
    titles = [a["title"] for a in resp["result"]]
    assert "Fix opcode typo: 'cnst/4' -> 'const/4'" in titles
