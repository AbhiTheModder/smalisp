<img src="extensions/vscode/images/icon.png" alt="smalisp icon" width="128px" align="left" />

# smalisp
[![VSCode Extension](https://github.com/AbhiTheModder/smalisp/actions/workflows/package-vscode.yml/badge.svg)](https://github.com/AbhiTheModder/smalisp/actions/workflows/package-vscode.yml) [![Python Package](https://github.com/AbhiTheModder/smalisp/actions/workflows/python-publish.yml/badge.svg)](https://github.com/AbhiTheModder/smalisp/actions/workflows/python-publish.yml) [![PyPI](https://img.shields.io/pypi/v/smalisp.svg)](https://pypi.org/project/smalisp/) [![Python Version](https://img.shields.io/pypi/pyversions/smalisp.svg)](https://pypi.org/project/smalisp/)

A language server for smali built on pygls and tree-sitter.

## Features

- Go to definition for labels, registers, method, field and class references,
  within the file and across the workspace
- Find references and rename, file-local and cross-file
- Hover: opcode documentation from the vendored grammar, plus registers,
  methods, fields, labels and classes
- Completion: opcodes in opcode position, labels on branches, and
  class/method/field names from the workspace index
- Document and workspace symbols, folding ranges, selection ranges
- Diagnostics: syntax errors with "did you mean" suggestions, unknown
  opcodes, incomplete statements
- Code actions: add missing `.super`/`.locals`, fix opcode and directive typos
- The workspace index builds in the background, in parallel; a 22k-file
  workspace indexes in about 22 seconds and lookups are instant

| Code completion | Docs |
| :---: | :---: |
| <img width="898" height="626" alt="image" src="https://github.com/user-attachments/assets/b9eb0a27-5dc8-4a93-ba81-1edc7e6aeee1" /> | <img width="930" height="805" alt="image" src="https://github.com/user-attachments/assets/8dee501a-45b2-42ce-9371-1a2eae4e3193" /> |
| **References** | **Suggestions** |
| <img width="629" height="612" alt="image" src="https://github.com/user-attachments/assets/d4a94550-1bc2-4f8b-8e53-b66e4119a470" /> | <img width="571" height="600" alt="image" src="https://github.com/user-attachments/assets/af352a73-d704-4219-9724-2e4f6e0f0016" /> |
| **Diagnostics** | **Symbols**
| <img width="735" height="620" alt="image" src="https://github.com/user-attachments/assets/1af14a80-2a5b-46bf-bb7b-7350e324a274" /> | <img width="933" height="593" alt="image" src="https://github.com/user-attachments/assets/a45e043e-2d0b-4364-97bb-74a8ed1aa74c" /> |

# Installation

## pip
```shell
pip install -U smalisp
```

## From source
```shell
pip install -U git+https://github.com/AbhiTheModder/smalisp.git
```

## Extensions & Setup

### Zed Extension
Prerequisites: Zed editor installed.

- Extension path: `extensions/zed`.

**Option 1: Install from Zed Extensions**
1. Open the Extensions page in Zed.
2. Search for "smalisp".
3. Click Install.

**Option 2: Local Development**
1. Open the Extensions page in Zed.
2. Click the "**Install Dev Extension**" button (or run the `zed: Install Dev Extension` command).
3. Select the directory containing your Zed extension (the folder that contains the manifest and source).

Reference: https://zed.dev/docs/extensions/developing-extensions#developing-an-extension-locally

### VSCode Extension
Prerequisites: VSCode installed.

- Extension path: `extensions/vscode`.
- [Marketplace](https://marketplace.visualstudio.com/items?itemName=qbtaumai.smalisp)

**Option 1: Install from Marketplace**
1. Open VSCode Extensions view (Ctrl+Shift+X)
2. Search for "smalisp"
3. Click Install

OR,
Launch VS Code Quick Open (`Ctrl+P`), paste the following command, and press enter.
```
ext install qbtaumai.smalisp
```

Alternatively, run `code --install-extension qbtaumai.smalisp` from the terminal.

**Option 2: Local Development**
1. Build or obtain the VSIX package for the extension from the releases page of this repository.
2. In VSCode, go to Extensions view, click the three-dot menu, choose Install from VSIX..., and select the downloaded `.vsix` file.
3. Alternatively, run `code --install-extension path/to/extension.vsix` from the terminal.


### Helix
- Prerequisites: Helix installed.

Install/ensure `smalisp` is installed in your Python environment (e.g. `pip install -U smalisp`). For older Helix versions, edit `~/.config/helix/languages.toml` and add the following:

```toml
[language-server.smalisp]
command = "smalisp" # Or path to smalisp binary

[[language]]
name = "smali"
language-servers = [ "smalisp" ]
```

- The PR has been merged and Smalisp is now supported directly by Helix if installed from source or in upcoming Helix versions.

### Vim/NeoVim
- Associate smali filetype with file extensions:

```vim
autocmd BufNewFile,BufRead *.smali setlocal filetype=smali
```

- In order to install syntax highlighting declare it with your plugin manager (for example vim-plug):

```vim
Plug 'Snape3058/vim-smali'
```

- [coc.vim](https://github.com/neoclide/coc.nvim)

```vim
Plug 'neoclide/coc.nvim', {'branch': 'release'}
```

```json
{
 "languageserver": {
  "smalisp": {
   "command": "smalisp",
   "filetypes": ["smali"]
  }
 }
}
```

- [vim-lsp](https://github.com/prabirshrestha/vim-lsp)

```vim
Plug 'prabirshrestha/vim-lsp'

autocmd User lsp_setup call lsp#register_server({
    \ 'name': 'smalisp',
    \ 'cmd': {server_info->['smalisp']},
    \ 'whitelist': ['smali'],
})
```

### Emacs (lsp-mode)
- Prerequisites: Emacs with lsp-mode and eglot options.
- Setup: enable lsp for `smali-mode` and configure the server to run `smalisp`.
- See lsp-mode docs for exact config syntax.

## Development

pip, uv and nix all work. Pick the one you already use:

```shell
# pip
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest
ruff check smalisp tests scripts

# uv
uv sync
uv run pytest
uv run ruff check smalisp tests scripts

# nix
nix-shell   # python with the runtime deps, uv, and the rust wasm32-wasip2 target
pip install -e .
```

The nix shell puts the runtime dependencies on `PYTHONPATH`, so any interpreter
sees them; install smalisp itself into the one you use.

The opcode grammar is vendored at `smalisp/grammar.yaml`; refresh it from the
smalig repo with `python scripts/sync-grammar.py`. The tree-sitter-smali parser
is vendored at `smalisp/_vendor/` and compiled into the wheel at build time;
refresh it with `python scripts/sync-tree-sitter-smali.py` (bumps the pinned rev).
