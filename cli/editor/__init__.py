"""Lazy exports for the interactive editors and their encoding helpers.

The encoders can be imported without loading the terminal UI dependencies.
"""

from __future__ import annotations

import importlib

_LAZY_EXPORTS = {
    # Non-interactive encoders
    "assemble_committed_function": "cli.editor.encoder",
    "encode_committed_lines": "cli.editor.encoder",
    # Array editor
    "ArrayEditState": "cli.editor.arrays",
    "_SLP_TAG_ORDER": "cli.editor.arrays",
    "run_array_editor": "cli.editor.arrays",
    # Instruction editor
    "EditorState": "cli.editor.instructions",
    "new_function_seed_instrs": "cli.editor.instructions",
    "new_function_stub": "cli.editor.instructions",
    "run_editor": "cli.editor.instructions",
    # String editor
    "StringEditState": "cli.editor.strings",
    "_StrEditError": "cli.editor.strings",
    "encode_new_string": "cli.editor.strings",
    "encode_string_commit": "cli.editor.strings",
    "encode_string_new_value": "cli.editor.strings",
    "encode_string_relocation_commit": "cli.editor.strings",
    "encode_string_value": "cli.editor.strings",
    "run_string_editor": "cli.editor.strings",
}

__all__ = sorted(_LAZY_EXPORTS)


def __getattr__(name: str):
    module_name = _LAZY_EXPORTS.get(name)
    if module_name is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(importlib.import_module(module_name), name)
    globals()[name] = value
    return value


def __dir__() -> list:
    return sorted(set(globals()) | set(_LAZY_EXPORTS))
