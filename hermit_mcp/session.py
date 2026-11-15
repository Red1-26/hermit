"""Manage open HBC projects and the active file.

Projects are keyed by absolute path and assigned ``hbc1``, ``hbc2``, etc.
The shared session uses an ``RLock`` because the C++ module is not reentrant.
"""

from __future__ import annotations

import os
import threading
from typing import Optional

from hermit_mcp.permissions import Permissions, PermissionDenied

import _libhbc  # noqa: E402
from cli.project import HermitProject  # noqa: E402

_LIBHBC_HINT = (
    "unable to import _libhbc - build it with "
    "`cmake --build build --target _libhbc` (or set $HERMIT_LIBHBC to its directory)"
)


class Session:
    """Holds open projects; resolves tool arguments to a project or an object."""

    def __init__(self, root: Optional[str] = None) -> None:
        self.permissions = Permissions(root)
        self._projects: dict[str, HermitProject] = {}
        self._paths: dict[str, str] = {}
        self._ids: dict[str, str] = {}
        self._active: Optional[str] = None
        self._counter = 0
        self._lock = threading.RLock()

    # Lifecycle

    def open(self, path: str) -> tuple[str, HermitProject]:
        """Open (or re-select) a file; returns ``(hbc_id, project)``."""
        with self._lock:
            key = str(self.permissions.check_read(path))
            project = self._projects.get(key)
            if project is None:
                project = HermitProject.from_hbc(key)
                self._projects[key] = project
                self._counter += 1
                hbc_id = f"hbc{self._counter}"
                self._ids[key] = hbc_id
                self._paths[hbc_id] = key
            self._active = key
            return self._ids[key], project

    def close(self, ref: Optional[str] = None) -> str:
        """Close a project (the active one by default); returns the closed id."""
        with self._lock:
            key = self._key(ref)
            hbc_id = self._ids.pop(key, key)
            self._paths.pop(hbc_id, None)
            self._projects.pop(key, None)
            if self._active == key:
                self._active = next(iter(self._projects), None)
            return hbc_id

    def close_all(self) -> None:
        with self._lock:
            self._projects.clear()
            self._paths.clear()
            self._ids.clear()
            self._active = None

    def discard(self, ref: Optional[str] = None) -> str:
        """Reload a project from disk, dropping its in-memory edits."""
        with self._lock:
            key = self._key(ref)
            self._projects[key] = HermitProject.from_hbc(key)
            return self._ids[key]

    # Resolution

    @property
    def active(self) -> Optional[HermitProject]:
        if self._active is None:
            return None
        return self._projects.get(self._active)

    @property
    def active_id(self) -> Optional[str]:
        return self._ids.get(self._active) if self._active else None

    def get(self, ref: Optional[str] = None) -> HermitProject:
        """Project for ``ref``: an id/path/name, or None for the active one."""
        with self._lock:
            return self._projects[self._key(ref)]

    def id_of(self, ref: Optional[str] = None) -> str:
        with self._lock:
            return self._ids[self._key(ref)]

    def _key(self, ref: Optional[str]) -> str:
        if ref is None:
            if self._active is None:
                raise ValueError("no file is open - call open_hbc(path) first")
            return self._active

        ref = str(ref)
        if ref in self._paths:          # short id
            return self._paths[ref]
        if ref in self._projects:       # absolute path
            return ref

        cand = os.path.abspath(os.path.expanduser(ref))
        if cand in self._projects:
            return cand

        matches = [k for k in self._projects
                   if os.path.basename(k) == ref or
                   os.path.splitext(os.path.basename(k))[0] == ref]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise ValueError(f"{ref!r} matches several open files: {sorted(matches)}")
        raise ValueError(f"no open file {ref!r} - open files: {self.list_ids()}")

    def list_ids(self) -> list[str]:
        with self._lock:
            return list(self._paths)

    def list(self) -> list[dict]:
        with self._lock:
            out = []
            for key, project in self._projects.items():
                hdr = project.hbc.header()
                out.append({
                    "id": self._ids[key],
                    "path": key,
                    "name": os.path.splitext(os.path.basename(key))[0],
                    "active": key == self._active,
                    "is_patched": project.is_patched,
                    "version": project.hbc.version(),
                    "function_count": hdr.function_count,
                    "string_count": hdr.string_count,
                })
            return out

    # Root

    def set_root(self, root: Optional[str]) -> None:
        self.permissions.set_root(root)


_session: Optional[Session] = None
_session_lock = threading.Lock()


def get_session(root: Optional[str] = None) -> Session:
    """The process-wide :class:`Session` singleton (created on first use)."""
    global _session
    with _session_lock:
        if _session is None:
            _session = Session(root or os.environ.get("HERMIT_MCP_ROOT"))
        elif root is not None:
            _session.set_root(root)
        return _session


__all__ = ["Session", "get_session", "PermissionDenied", "_LIBHBC_HINT"]
