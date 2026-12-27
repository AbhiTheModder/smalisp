# Changelog

## [0.2.1] - 2026-12-27

### Fixed
- Opcode completion for partially typed words, including suffixes (`const/`,
  `const-s`) and statements swallowed by error recovery

## [0.2.0] - 2026-12-25

Full language server rewrite on tree-sitter.

### Added
- Tree-sitter-based parsing (vendored tree-sitter-smali @ `cdf4fd7`, compiled
  into the wheel — no C compiler needed to install)
- Go to definition: labels, registers (`.locals`/`.param`/method signature),
  same-file and cross-file method/field/class references
- Find references (file-local and cross-file via the workspace index)
- Rename (labels file-local; methods/fields/classes cross-file)
- Document symbols (class, methods, fields, enum members, constructors)
- Workspace symbols (`workspace/symbol`)
- Diagnostics: syntax errors (one per recovery container, reported at its
  first statement-position region, clamped to one line), missing-node errors
  for structural omissions ("Expected '.end method'"), unknown-opcode
  warnings, and incomplete-statement errors for operand-less statements
  ("Incomplete statement: 'const' expects 'const vAA, ...'"). Recovery
  artifacts are suppressed (missing-opcode guesses, zero-width opcode
  wrappers); mistyped opcodes/directives get "Did you mean ...?" messages
  via Damerau-Levenshtein matching
- Hover for registers, methods, fields, labels (with reference counts), classes
- Folding ranges and selection ranges
- Label completion on branch instructions; class/method/field name completion
  from the workspace index
- Workspace index: background parallel build over all `.smali` files
  (22k-file Telegram decode indexes in ~22s on 8 cores; lookups are instant)
- Code actions (quick fixes): add missing `.super`, add missing `.locals`,
  opcode and directive typo suggestions via Damerau-Levenshtein fuzzy
  matching ("cons/4" -> "const/4", ".supr" -> ".super"); syntax-error
  diagnostics name the closest match ("Did you mean ...?")
- Helix runtime queries for smali under `editors/helix/` (text objects,
  symbol tags, rainbow brackets) — validated against the grammar
- Test suite: 96 tests including end-to-end LSP tests over stdio, with real
  apktool-decoded fixtures

### Changed
- pygls 3.0 (was unpinned/v1-style code); capabilities are now auto-generated
  from registered features — hover is finally advertised correctly
- Python >= 3.11 required
- `grammar.yaml` is vendored instead of downloaded at runtime
  (`scripts/sync-grammar.py` to update)
- Dependencies pinned; dev deps in `[dependency-groups]`; PEP 639 license
- One canonical uv-managed `.venv`; `shell.nix` provides tooling only
- Zed extension: grammar rev bumped to `cdf4fd7`, `highlights.scm` synced to
  upstream at that rev
- VSCode extension: "Programming Languages" category, MIT license field,
  generated icon (`scripts/generate-icon.py`)
- `shell.nix`: Rust toolchain gains the `wasm32-wasip2` target required to
  build the Zed extension locally (per Zed's docs for Nix users)

### Fixed
- `.gitignore` no longer ignores all `*.smali` (test fixtures are committable)
- Stale `uv.lock` (wrong project name, missing PyYAML) regenerated
- Completion no longer fires on registers/arguments; empty-line completion
  only on manual invoke
- Label rename now preserves the leading `:` — renaming `:cond_0` to `cond_1`
  yields `:cond_1` instead of producing invalid smali

## [0.1.0] - 2026-01-24

- Initial release: opcode completion and hover from grammar.yaml
