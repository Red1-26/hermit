"""Path checks for reading HBC files and writing patched copies.

Reads accept existing ``.hbc`` files anywhere. Writes must stay within the
configured root and cannot overwrite the opened source.
"""

from __future__ import annotations

import os
from pathlib import Path


class PermissionDenied(Exception):
    """The output path violates the write policy."""


def _resolve(path: str | os.PathLike[str]) -> Path:
    """Resolve a path, including symlinks and non-existent targets."""
    return Path(os.path.expanduser(str(path))).resolve()


class Permissions:
    """Validate source and output paths against the write root."""

    def __init__(self, root: str | None = None) -> None:
        self._root = _resolve(root) if root else Path.cwd()

    @property
    def root(self) -> Path:
        return self._root

    def set_root(self, root: str | None) -> None:
        self._root = _resolve(root) if root else Path.cwd()

    def check_read(self, path: str | os.PathLike[str]) -> Path:
        """Check that the input is an existing ``.hbc`` file."""
        p = _resolve(path)
        if not p.exists():
            raise FileNotFoundError(f"file not found: {p}")
        if not p.is_file():
            raise ValueError(f"not a regular file: {p}")
        if p.suffix.lower() != ".hbc":
            raise ValueError(f"unknown extension {p.suffix!r} - expected .hbc")
        return p

    def check_write(self, out_path: str | os.PathLike[str],
                    source_path: str | os.PathLike[str]) -> Path:
        """Check the output extension, root and source path."""
        out = _resolve(out_path)
        src = _resolve(source_path)

        if out == src:
            raise PermissionDenied(
                f"refusing to overwrite the source file {src} - choose another output path"
            )
        if not out.is_relative_to(self._root):
            raise PermissionDenied(
                f"write path {out} is outside the authorised root {self._root} "
                f"(set HERMIT_MCP_ROOT or --root to allow it)"
            )
        if out.suffix.lower() != ".hbc":
            raise ValueError(f"output extension {out.suffix!r} - expected .hbc")
        return out
