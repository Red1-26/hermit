# hermit MCP server

`hermit_mcp` provides a [Model Context Protocol](https://modelcontextprotocol.io)
server for Hermes bytecode (`.hbc`) inspection and editing. It uses the existing
`_libhbc` bindings and `HermitProject` and returns JSON rather than terminal
output.

- [Installation](#installation)
- [Running the server](#running-the-server)
- [Client configuration](#client-configuration)
- [Session model](#session-model)
- [Tool catalogue](#tool-catalogue)
- [Resources](#resources)
- [Prompts](#prompts)
- [Security](#security)
- [Known limitations](#known-limitations)
- [Testing](#testing)

## Installation

The server needs the compiled `_libhbc` extension, the Python CLI layer and the
official `mcp` SDK. From the repository root:

### 1. Build `_libhbc`

```bash
cmake -B build
cmake --build build --target _libhbc -j
```

This writes `build/bindings/_libhbc.<abi>.so`. Only the Python module is needed;
the command-line tools and the C++ tests can be skipped:

```bash
cmake -B build -DHERMIT_BUILD_TOOLS=OFF -DHERMIT_BUILD_TESTS=OFF
cmake --build build --target _libhbc -j
```

See the [Build](../README.md#build) section of the README for compiler and
pybind11 requirements.

### 2. Python environment

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install "mcp"
```

`requirements.txt` includes `mcp>=1.2`, so the second installation command
is only needed if the environment predates that dependency. SDK compatibility
is handled in `hermit_mcp/_sdk.py`.

### 3. Make `_libhbc` importable

`_libhbc` is **not** installed into the virtualenv. `hermit_mcp/__init__.py`
resolves it at import time, in this order:

1. `$HERMIT_LIBHBC` if set (a directory containing the compiled module);
2. `build/bindings/` relative to the repository;
3. whatever is already on `sys.path`.

The module can also be found via `PYTHONPATH`:

```bash
export PYTHONPATH="$PWD/build/bindings:$PYTHONPATH"
.venv/bin/python -c "import _libhbc; print('ok')"
```

If the module cannot be found, the server fails with a clear message:
`unable to import _libhbc - build it with cmake --build build --target _libhbc
(or set $HERMIT_LIBHBC to its directory)`.

## Running the server

Run the module directly:

```bash
export PYTHONPATH="$PWD/build/bindings:$PYTHONPATH"
.venv/bin/python -m hermit_mcp
```

The package also defines two command-line entry points:

```bash
.venv/bin/hermit-mcp          # console script from pyproject.toml
.venv/bin/hermit mcp          # subcommand of the main hermit CLI
```

All three accept the same options. `--help` and `--version` do not import
the server dependencies.

### Transport

The default transport is `stdio`. To use streamable HTTP, pass `--transport`
or set the environment variable:

```bash
.venv/bin/python -m hermit_mcp --transport http        # http://127.0.0.1:8765
HERMIT_MCP_TRANSPORT=http .venv/bin/python -m hermit_mcp
```

A remote client then points at `http://<host>:<port>/mcp`.

### Command-line options

| Option | Default | Description |
|---|---|---|
| `--version` | | Print `hermit-mcp <version>` and exit. |
| `--transport {stdio,http}` | `$HERMIT_MCP_TRANSPORT`, else `stdio` | `stdio` or streamable HTTP + SSE. |
| `--root ROOT` | `$HERMIT_MCP_ROOT`, else the working directory | Authorised write root; `write_hbc` refuses paths outside it. |
| `--host HOST` | `$HERMIT_MCP_HOST`, else `127.0.0.1` | HTTP bind host (only with `--transport http`). |
| `--port PORT` | `$HERMIT_MCP_PORT`, else `8765` | HTTP port (only with `--transport http`). |

Command-line arguments take precedence over the environment variables, which
provide the defaults.

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `HERMIT_LIBHBC` | unset | Directory holding the compiled `_libhbc` module; highest priority when resolving it. |
| `HERMIT_MCP_TRANSPORT` | `stdio` | Transport to use (`stdio` or `http`). |
| `HERMIT_MCP_ROOT` | the working directory | Authorised write root for `write_hbc`. |
| `HERMIT_MCP_HOST` | `127.0.0.1` | HTTP bind host. |
| `HERMIT_MCP_PORT` | `8765` | HTTP port. |

## Client configuration

Every example below assumes the server is launched with the virtualenv
interpreter of the repository and that `build/bindings` is on `PYTHONPATH`. Set
`HERMIT_MCP_ROOT` to the directory where patched `.hbc` files may be written.

### OpenCode

In `opencode.json` (or `opencode.jsonc`), under the `mcp` key:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "hermit": {
      "type": "local",
      "command": [
        "/absolute/path/to/hermit/.venv/bin/python",
        "-m",
        "hermit_mcp"
      ],
      "environment": {
        "PYTHONPATH": "/absolute/path/to/hermit/build/bindings",
        "HERMIT_MCP_ROOT": "/absolute/path/to/patched-output"
      },
      "enabled": true
    }
  }
}
```

### Claude Desktop (`claude_desktop_config.json`)

Claude Desktop uses an `mcpServers` object:

```json
{
  "mcpServers": {
    "hermit": {
      "command": "/absolute/path/to/hermit/.venv/bin/python",
      "args": ["-m", "hermit_mcp"],
      "env": {
        "PYTHONPATH": "/absolute/path/to/hermit/build/bindings",
        "HERMIT_MCP_ROOT": "/absolute/path/to/patched-output"
      }
    }
  }
}
```

### Remote HTTP client

If the server runs over HTTP (`--transport http`, default port `8765`), point a
remote MCP client at `http://127.0.0.1:8765/mcp`. In OpenCode:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "hermit": {
      "type": "remote",
      "url": "http://127.0.0.1:8765/mcp",
      "enabled": true
    }
  }
}
```

## Session model

The server keeps a `Session` singleton: a dictionary of open projects keyed by
absolute path, plus an active one. Each file gets a short, URI-safe id
(`hbc1`, `hbc2`, …) returned by `open_hbc`.

Any tool that takes an `hbc_id` accepts:

- the short id (`"hbc1"`);
- an absolute or relative path to an open file;
- a bare file name, if it uniquely identifies one open project;
- `null`/omitted — the active file is used.

Opening the same path again re-selects it and keeps its in-memory edits.
Only files with a `.hbc` extension can be opened. A single lock serialises
mutations: one editing thread per project at a time, because the C++ `Module` is
not reentrant.

Functions, strings and literal sites are addressed with the REPL syntax, or
with a plain index/name:

| Argument | Accepted forms |
|---|---|
| `func` | `12`, `"func:12"`, `"func:isPremium"`, `"isPremium"` |
| `string` | `42`, `"string:42"`, `"string:\"api.example.com\""`, `"api.example.com"` |
| `site` (literal) | `7`, `"array:7"` |

An ambiguous name (several matches) is an error; use an index.

Tools return JSON objects, including errors in the form
`{"error": "...", "error_type": "..."}`.

## Tool catalogue

There are 19 read tools and 11 editing tools. Changes remain in memory
until `write_hbc` is called.

### Read-only tools (`hermit_mcp/tools_read.py`)

| Tool | Parameters (defaults) | Description |
|---|---|---|
| `open_hbc` | `path` | Open an `.hbc` file (analysis + in-memory editing). Returns its `id`, path, name, version and header counts. Reopening the same file re-selects it and keeps its edits. |
| `list_open_files` | | List the open files with id, path and a short summary; also reports the active id. |
| `close_hbc` | `hbc_id=None` | Close an open file (active by default). Unsaved in-memory edits are discarded. |
| `hbc_info` | `hbc_id=None` | Header summary plus Metro/CJS modules, source file list and debug-info header. |
| `section_map` | `hbc_id=None` | Every section with its absolute offset, size and alignment. |
| `verify_roundtrip` | `hbc_id=None` | Re-serialize the current image and compare it with the in-memory bytes; reports both SHA-1s. Byte-identical for an unmodified file. |
| `list_functions` | `hbc_id=None, filter=None, limit=100, offset=0` | Functions with parameters, registers and flags, paginated. `filter` is a case-insensitive substring of the name. |
| `get_function` | `func, hbc_id=None` | Full metadata of one function (index or name), exception handlers included. |
| `function_ir` | `func, hbc_id=None` | Current body of a function as an editable IR list, ready to be modified and sent back to `assemble_function`. |
| `list_strings` | `hbc_id=None, kind=None, filter=None, limit=100, offset=0` | String-table entries (value, kind, encoding), paginated. `kind` is `"string"` or `"identifier"`; `filter` is a substring of the value. |
| `get_string_xrefs` | `string, hbc_id=None` | Every instruction that references a string (index or exact value). |
| `list_literal_sites` | `hbc_id=None, func=None, kind=None, filter=None, decode=True, limit=100, offset=0` | Array and object literal sites decoded from the SLP buffers. `kind` is `"array"` or `"object"`; `func` restricts to one function; `filter` is a substring of the rendered elements. |
| `disassemble` | `func, hbc_id=None` | Disassembly of a function (index or name). |
| `decompile` | `func, hbc_id=None` | JavaScript produced by the built-in decompiler for one function. |
| `get_cfg` | `func, dot=False, with_instructions=False, hbc_id=None` | Control-flow graph: basic blocks and edges. `dot=true` also returns Graphviz DOT. |
| `get_call_graph` | `func=None, direction=None, hbc_id=None` | Call graph. With `func`, the edges around it (`direction`: `"callers"`, `"callees"` or `"both"`); without it, a whole-graph summary. |
| `list_modules` | `hbc_id=None` | Metro modules (`__d` pattern) and native CJS modules. |
| `get_source_locations` | `func, hbc_id=None` | Debug source locations (address → line/column) of a function. |
| `opcode_table` | `version=None, hbc_id=None` | Complete opcode table for an HBC version (default: the active project's version, else 96). |

### Editing tools (`hermit_mcp/tools_edit.py`)

Edits go through `HermitProject`, which re-parses the modified file and
validates its structure. They remain in memory until `write_hbc`.

| Tool | Parameters (defaults) | Description |
|---|---|---|
| `patch_instruction` | `func, offset, opcode, operands=None, hbc_id=None` | Same-size, in-place re-encoding of one instruction. `offset` is the instruction's byte offset within the function (as reported by `disassemble`), `opcode` a number or mnemonic, `operands` the numeric operand values. The encoded length must equal the original. |
| `set_string_value` | `string, value, hbc_id=None` | Change a string's value (any length); the new bytes are appended and the entry re-pointed, detaching strings that share storage. **Identifiers are refused.** |
| `add_string` | `value, hbc_id=None` | Append a new string (kind String, ASCII only). Returns its index, for a later `LoadConstString`. |
| `set_literal_element` | `site, index, tag, value, hbc_id=None` | Change one element of an array/object literal site. `tag` is an SLP type (name or number: `Null`, `True`, `False`, `Number`, `LongString`, `ShortString`, `ByteString`, `Integer`); for string tags `value` is the string index. Type changes and shared buffers are handled by relocation. |
| `add_literal_element` | `site, tag="Integer", value="0", key_index=0, hbc_id=None` | Append one element (an object key-value pair for objects). `tag`/`value` describe the new value; for objects `key_index` is the string-table index of the new key. |
| `remove_literal_element` | `site, hbc_id=None` | Remove the LAST element of a literal site (last key-value pair for objects). |
| `assemble_function` | `func, ir, frame_size=0, edit_all=False, hbc_id=None` | Replace a function's body with a new instruction list (insert/delete, jump relocation, branch relaxation, exception-handler relocation). `ir` entries are the objects from `function_ir`, or the tuple `[opcode, operand_values, jump_target, addr_operand_pos, orig_offset]`. For shared bytecode, pass `edit_all=true`. |
| `add_function` | `ir, frame_size=1, hbc_id=None` | Add a new function at the end of the function table. Fixed metadata: one parameter (`this`), strict mode, no name, no exception handler or debug info. |
| `diff_image` | `hbc_id=None` | Compare the in-memory image with the file on disk (unsaved edits, changed-byte count, SHA-1s). |
| `write_hbc` | `out_path, hbc_id=None` | Write the current in-memory image to `out_path` (a faithful copy if unedited). The source file is never overwritten and the output must fall inside the authorised root. |
| `discard_edits` | `hbc_id=None` | Drop every in-memory edit and reload the file from disk. |

### `function_ir` ↔ `assemble_function`

`function_ir` returns each instruction as:

```
{opcode, mnemonic, operands, jump_target, addr_operand_pos, orig_offset}
```

`jump_target` is the index (within the same list) of the target instruction, or
`null` when the operand is not a branch displacement. To rebuild a body, edit
this list and pass it (or the equivalent tuples
`[opcode, operand_values, jump_target, addr_operand_pos, orig_offset]`) to
`assemble_function`.

### Typical workflow

```text
open_hbc("/path/to/app.hbc")        -> id "hbc1"
list_functions(filter="isPremium")
decompile(func="func:isPremium")
patch_instruction(func=12, offset=0x1a, opcode="LoadConstTrue")
diff_image()
write_hbc("/writable/out/app_patched.hbc")
```

## Resources

Resources provide complete file views. Their URIs contain the project id:

| URI | Content |
|---|---|
| `hbc://{id}/info` | Header summary, modules, source files (same payload as `hbc_info`). |
| `hbc://{id}/functions` | The function table. |
| `hbc://{id}/strings` | The string table with kinds. |

`{id}` is the id returned by `open_hbc` (e.g. `hbc://hbc1/functions`). Resources
are read-only.

## Prompts

The `analyze_function` prompt asks the client to explain a function from
its metadata, decompiled JavaScript and disassembly. The underlying data is
also available through the read tools.

## Security

`hermit_mcp/permissions.py` enforces these write restrictions:

- **Never overwrite the source.** `write_hbc` refuses an output path equal to the
  opened file. The source image is treated as read-only, exactly like the REPL's
  `patch` command.
- **Writes stay inside the authorised root.** The root is `$HERMIT_MCP_ROOT`, the
  `--root` argument, or the process working directory. A write outside it is
  denied with an explicit message. The output must also end in `.hbc`.

Reads are not restricted to the root — the server may inspect any `.hbc` the
client asks for — but they must exist and carry the `.hbc` extension. Every
write goes through `write_hbc`; no other tool touches the filesystem.

## Known limitations

See also the [core limitations](../README.md#limitations).

- **HBC 98 (Hermes V1) is not supported.** Only HBC 94, 95 and 96 are accepted.
- **One kind of edit per `Module`.** The C++ `Module` accepts a single edit per
  serialization; the server re-parses after each edit (via `HermitProject`), so
  chained structural edits are applied one at a time — this is transparent to the
  client.
- **Shared bytecode.** Identical function bodies are stored once, so several
  functions can point at the same bytes. `assemble_function` requires
  `edit_all=true` to edit the whole group; editing just one is not supported.
- **`SwitchImm` and generator state are not editable.** Functions containing
  `SwitchImm` or `SaveGenerator` cannot be edited, and those opcodes cannot be
  inserted.
- **Identifiers are read-only.** `set_string_value` refuses strings of kind
  `Identifier`, whose hash table would desynchronise.
- **Register count + exception handler.** Increasing the register count of a
  function with an exception handler is rejected: it crashes the Hermes runtime.
- **New strings are ASCII only.** A string cannot grow from the small to the
  overflow format, and non-BMP characters cannot be written into UTF-16 strings.
- **New functions have fixed metadata:** one parameter (`this`), strict mode, no
  name, no exception handler or debug info.
- **Debug source locations are not re-encoded** after a structural edit, so stack
  traces may show wrong lines. Compile with `-g0` to avoid that.
- **Large bundles.** Metro bundles can have tens of thousands of functions
  (e.g. ~37 000). `list_functions` and `list_strings` are paginated with
  `limit`/`offset`; fetch pages rather than everything at once.
- **No `decompile all`.** `decompile` handles one function at a time; there is no
  bulk decompilation tool.

## Testing

Integration tests use `tests/fixtures/hello.hbc`:

```bash
export PYTHONPATH="$PWD/build/bindings:$PYTHONPATH"
.venv/bin/python -m pytest tests/integration/mcp/ -v
```

The suite covers tool calls, reading, editing, round-trips, write restrictions
and the stdio/HTTP transports.
