"""Read-only MCP tools for HBC inspection.

Tool errors are returned as JSON dictionaries. Keep runtime annotations for
the SDK's argument schemas; postponed annotations are not used here.
"""

import functools
import os
from typing import Any, Optional

from hermit_mcp import serde
from hermit_mcp.session import get_session


# Argument resolution (mirrors cli/repl._resolve_*_arg)

def _strip_prefix(spec: str, prefix: str) -> str:
    return spec[len(prefix):] if spec.startswith(prefix) else spec


def _as_index(spec: Any) -> Optional[int]:
    """Return an index if ``spec`` is an int or a decimal/0x string, else None."""
    if isinstance(spec, bool):
        return None
    if isinstance(spec, int):
        return spec
    s = str(spec).strip()
    try:
        return int(s, 0)
    except ValueError:
        return None


def resolve_func(project, spec: Any):
    """``func`` argument -> ``FunctionInfo``. Accepts an index or a name."""
    funcs = project.hbc.functions()
    if isinstance(spec, int) or (isinstance(spec, str) and _strip_prefix(spec, "func:").isdigit()):
        idx = _as_index(_strip_prefix(str(spec), "func:"))
        if idx is None or not (0 <= idx < len(funcs)):
            raise ValueError(f"function index {spec!r} out of range (0-{len(funcs) - 1})")
        return funcs[idx]

    name = _strip_prefix(str(spec), "func:")
    matches = [f for f in funcs if f.name == name]
    if not matches:
        raise ValueError(f"no function named {name!r}")
    if len(matches) > 1:
        raise ValueError(f"{len(matches)} functions named {name!r} - use an index "
                         f"(indices: {[m.index for m in matches[:20]]})")
    return matches[0]


def resolve_string(project, spec: Any) -> int:
    """``string`` argument -> string index. Accepts an index or an exact value."""
    strings = project.hbc.strings()
    raw = str(spec)
    idx = _as_index(_strip_prefix(raw, "string:"))
    if idx is not None:
        if not (0 <= idx < len(strings)):
            raise ValueError(f"string index {idx} out of range (0-{len(strings) - 1})")
        return idx

    value = _strip_prefix(raw, "string:")
    matches = [i for i, s in enumerate(strings) if s == value]
    if not matches:
        raise ValueError(f"no string equal to {value!r}")
    if len(matches) > 1:
        raise ValueError(f"{len(matches)} strings equal {value!r} - use an index "
                         f"(indices: {matches[:20]})")
    return matches[0]


def resolve_array(project, spec: Any) -> int:
    """``array`` argument -> literal-site index. Numeric only."""
    sites = project.hbc.literal_sites()
    idx = _as_index(_strip_prefix(str(spec), "array:"))
    if idx is None or not (0 <= idx < len(sites)):
        raise ValueError(f"literal site index {spec!r} out of range (0-{len(sites) - 1})")
    return idx


# Registration

def _guard(fn):
    """Wrap a tool so any exception becomes a structured ``{"error": ...}``."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:  # noqa: BLE001 - surfaced to the client, not raised
            return {"error": str(exc), "error_type": type(exc).__name__}
    return wrapper


def register(server) -> None:
    """Declare the read-only tools on ``server``."""
    session = get_session()

    def tool(fn):
        return server.tool(description=fn.__doc__)(_guard(fn))

    # session management

    @tool
    def open_hbc(path: str) -> dict[str, Any]:
        """Open an HBC file (read-only analysis + in-memory editing). Returns its
        id (an absolute path) and a header summary. Files are keyed by absolute
        path, so reopening the same file re-selects it and keeps its edits."""
        hbc_id, project = session.open(path)
        h = project.hbc.header()
        return {
            "id": hbc_id,
            "path": project.hbc_path,
            "name": os.path.splitext(os.path.basename(project.hbc_path))[0],
            "version": project.hbc.version(),
            "function_count": h.function_count,
            "string_count": h.string_count,
            "identifier_count": h.identifier_count,
            "is_patched": project.is_patched,
        }

    @tool
    def list_open_files() -> dict[str, Any]:
        """List the open HBC files with their id, path and a short summary."""
        return {"files": session.list(), "active": session.active_id}

    @tool
    def close_hbc(hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Close an open HBC file (the active one by default). Unsaved in-memory
        edits are discarded."""
        closed = session.close(hbc_id)
        return {"closed": closed, "active": session.active_id}

    # whole-file views

    @tool
    def hbc_info(hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Header summary plus Metro/CJS modules and source file list."""
        project = session.get(hbc_id)
        f = project.hbc

        modules = {"metro": [], "cjs": []}
        try:
            modules["metro"] = [serde.module_to_dict(m) for m in f.recover_modules()]
        except Exception as exc:  # noqa: BLE001
            modules["metro_error"] = str(exc)
        try:
            modules["cjs"] = [serde.cjs_module_to_dict(m) for m in f.cjs_modules()]
        except Exception as exc:  # noqa: BLE001
            modules["cjs_error"] = str(exc)

        info = {
            "id": session.id_of(hbc_id),
            "path": project.hbc_path,
            "header": serde.header_to_dict(f.header()),
            "modules": modules,
            "source_files": list(f.source_files()),
            "is_patched": project.is_patched,
        }
        try:
            info["debug_info"] = serde.debug_header_to_dict(f.debug_info_header())
        except Exception:  # noqa: BLE001 - no debug section
            info["debug_info"] = None
        return info

    @tool
    def section_map(hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Every section with its absolute offset, size and alignment."""
        project = session.get(hbc_id)
        return {"sections": [serde.section_to_dict(s) for s in project.hbc.section_map()]}

    @tool
    def verify_roundtrip(hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Re-serialize the current image and compare it with the in-memory bytes.
        Byte-identical for an unmodified file; reports the SHA-1 of both."""
        import hashlib

        project = session.get(hbc_id)
        image = project.image_bytes
        out = bytes(project.hbc.serialize())
        return {
            "byte_identical": out == image,
            "is_patched": project.is_patched,
            "image_size": len(image),
            "serialized_size": len(out),
            "image_sha1": hashlib.sha1(image).hexdigest(),
            "serialized_sha1": hashlib.sha1(out).hexdigest(),
        }

    # functions

    @tool
    def list_functions(hbc_id: Optional[str] = None, filter: Optional[str] = None,
                       limit: int = 100, offset: int = 0) -> dict[str, Any]:
        """Functions with parameters, registers and flags, paginated with
        ``limit``/``offset`` (big bundles have tens of thousands). ``filter`` is
        a case-insensitive substring of the name."""
        project = session.get(hbc_id)
        f = project.hbc
        funcs = list(f.functions())

        module_ids: dict = {}
        try:
            for m in f.recover_modules():
                module_ids[m.function_index] = m.module_id
        except Exception:  # noqa: BLE001
            pass

        if filter:
            needle = filter.lower()
            funcs = [x for x in funcs if needle in x.name.lower()]

        page, total = serde.paginate(funcs, limit, offset)
        return {
            "total": total,
            "offset": max(0, offset or 0),
            "limit": limit,
            "functions": [serde.func_to_dict(x, module_id=module_ids.get(x.index))
                          for x in page],
        }

    @tool
    def get_function(func: Any, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Full metadata of one function (index or name), exception handlers included."""
        project = session.get(hbc_id)
        return {"function": serde.func_to_dict(resolve_func(project, func))}

    @tool
    def function_ir(func: Any, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Current body of a function as an editable IR list, ready to be
        modified and sent back to assemble_function.

        Each entry is ``{opcode, mnemonic, operands, jump_target, addr_operand_pos,
        orig_offset}``: pass ``[opcode, operands, jump_target, addr_operand_pos,
        orig_offset]`` (the values, in that order) to assemble_function.
        ``jump_target`` is the index (in this same list) of the target
        instruction, or null when the operand is not a branch displacement."""
        project = session.get(hbc_id)
        f = resolve_func(project, func)
        instrs = project.hbc.disasm(f.index)

        # Branch targets refer to instruction indices, not byte offsets.
        offset_to_idx = {ins.offset: i for i, ins in enumerate(instrs)}
        out = []
        for i, ins in enumerate(instrs):
            addr_pos = -1
            jump_target = None
            for pos, op in enumerate(ins.operands):
                tname = getattr(op.type, "name", str(op.type))
                if tname in ("Addr8", "Addr32"):
                    addr_pos = pos
                    tgt = ins.offset + op.i32
                    jump_target = offset_to_idx.get(tgt)
                    break
            out.append({
                "index": i,
                "opcode": ins.opcode,
                "mnemonic": ins.mnemonic,
                "operands": [serde.operand_to_dict(o) for o in ins.operands],
                "operand_values": [
                    (o.f64 if getattr(o.type, "name", "") == "Double" else o.u32)
                    for o in ins.operands
                ],
                "jump_target": jump_target,
                "addr_operand_pos": addr_pos,
                "orig_offset": ins.offset,
            })
        return {"function_index": f.index, "name": f.name, "frame_size": f.frameSize,
                "shared": f.shared, "overflowed": f.overflowed,
                "instructions": out}

    # strings

    @tool
    def list_strings(hbc_id: Optional[str] = None, kind: Optional[str] = None,
                     filter: Optional[str] = None, limit: int = 100,
                     offset: int = 0) -> dict[str, Any]:
        """String table entries (value, kind, encoding), paginated. ``kind`` is
        "string" or "identifier"; ``filter`` is a substring of the value."""
        project = session.get(hbc_id)
        f = project.hbc
        strings = list(f.strings())
        kinds = list(f.string_kinds())
        entries = list(f.string_entries())

        want = None
        if kind:
            k = kind.lower().rstrip("s")
            if k not in ("string", "identifier"):
                raise ValueError('kind must be "string" or "identifier"')
            want = k

        rows = []
        for i, value in enumerate(strings):
            kname = getattr(kinds[i], "name", str(kinds[i])).lower()
            if want and kname != want:
                continue
            if filter and filter not in value:
                continue
            e = entries[i]
            rows.append({
                "index": i,
                "value": value,
                "kind": getattr(kinds[i], "name", str(kinds[i])),
                **serde.string_entry_to_dict(e),
            })

        page, total = serde.paginate(rows, limit, offset)
        return {"total": total, "offset": max(0, offset or 0), "limit": limit,
                "strings": page}

    @tool
    def get_string_xrefs(string: Any, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Every instruction that references a string (index or exact value)."""
        project = session.get(hbc_id)
        idx = resolve_string(project, string)
        for x in project.hbc.string_xrefs():
            if x.string_index == idx:
                return serde.string_xref_to_dict(x)
        return {
            "string_index": idx,
            "string_value": project.hbc.strings()[idx],
            "sites": [],
        }

    # literals

    @tool
    def list_literal_sites(hbc_id: Optional[str] = None, func: Any = None,
                           kind: Optional[str] = None, filter: Optional[str] = None,
                           decode: bool = True, limit: int = 100,
                           offset: int = 0) -> dict[str, Any]:
        """Array and object literal sites (NewArrayWithBuffer/NewObjectWithBuffer),
        decoded from the SLP buffers. ``kind`` is "array" or "object"; ``func``
        restricts to one function; ``filter`` is a substring of the rendered
        elements."""
        project = session.get(hbc_id)
        f = project.hbc
        sites = list(f.literal_sites())

        func_filter = None
        if func is not None:
            func_filter = resolve_func(project, func).index

        kind_filter = None
        if kind:
            k = kind.lower().rstrip("s")
            if k not in ("array", "object"):
                raise ValueError('kind must be "array" or "object"')
            kind_filter = (k == "object")

        strings = f.strings()
        array_buf, obj_key_buf, obj_value_buf = (
            f.array_buffer(), f.obj_key_buffer(), f.obj_value_buffer())

        rows = []
        for site in sites:
            if func_filter is not None and site.function_index != func_filter:
                continue
            if kind_filter is not None and site.is_object != kind_filter:
                continue
            d = serde.literal_site_to_dict(
                site, array_buf=array_buf, obj_key_buf=obj_key_buf,
                obj_value_buf=obj_value_buf, strings=strings, decode=decode)
            if filter:
                text = " ".join(str(e.get("string", e.get("value"))) for e in d.get("elements", []))
                if filter not in text:
                    continue
            rows.append(d)

        page, total = serde.paginate(rows, limit, offset)
        return {"total": total, "offset": max(0, offset or 0), "limit": limit,
                "sites": page}

    # disassembly / decompilation / CFG

    @tool
    def disassemble(func: Any, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Disassembly of a function (index or name)."""
        project = session.get(hbc_id)
        f = resolve_func(project, func)
        instrs = project.hbc.disasm(f.index)
        return {
            "function": serde.func_to_dict(f),
            "instructions": [serde.instruction_to_dict(i) for i in instrs],
        }

    @tool
    def decompile(func: Any, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Decompiled JavaScript of one function (deterministic, no AI)."""
        project = session.get(hbc_id)
        f = resolve_func(project, func)
        return {"function_index": f.index, "name": f.name,
                "javascript": project.hbc.decompile(f.index)}

    @tool
    def get_cfg(func: Any, dot: bool = False, with_instructions: bool = False,
                hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Control-flow graph of a function: basic blocks and edges. ``dot=true``
        also returns the graph in Graphviz DOT format."""
        project = session.get(hbc_id)
        f = resolve_func(project, func)
        cfg = project.hbc.cfg(f.index)
        out = serde.cfg_to_dict(cfg, with_instructions=with_instructions)
        out["function_index"] = f.index
        out["name"] = f.name
        if dot:
            from cli.cfg_dot import cfg_to_dot
            out["dot"] = cfg_to_dot(cfg, f)
        return out

    @tool
    def get_call_graph(func: Any = None, direction: Optional[str] = None,
                       hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Call graph. With ``func``, returns the edges around it (``direction``:
        "callers", "callees" or "both"); without it, a summary of the whole graph."""
        project = session.get(hbc_id)
        edges = list(project.hbc.call_graph())
        if func is None:
            return {
                "total": len(edges),
                "resolved": sum(1 for e in edges if e.is_resolved),
                "unresolved": sum(1 for e in edges if not e.is_resolved),
            }

        f = resolve_func(project, func)
        direction = (direction or "both").lower()
        if direction not in ("callers", "callees", "both"):
            raise ValueError('direction must be "callers", "callees" or "both"')
        selected = []
        for e in edges:
            is_caller = e.callee_index == f.index
            is_callee = e.caller_index == f.index
            if (direction in ("callers", "both") and is_caller) or \
               (direction in ("callees", "both") and is_callee):
                selected.append(serde.call_site_to_dict(e))
        return {"function_index": f.index, "name": f.name,
                "direction": direction, "edges": selected}

    # modules, sources, opcodes

    @tool
    def list_modules(hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Metro modules (``__d`` pattern) and native CJS modules."""
        project = session.get(hbc_id)
        f = project.hbc
        out = {"metro": [], "cjs": []}
        try:
            out["metro"] = [serde.module_to_dict(m) for m in f.recover_modules()]
        except Exception as exc:  # noqa: BLE001
            out["metro_error"] = str(exc)
        try:
            out["cjs"] = [serde.cjs_module_to_dict(m) for m in f.cjs_modules()]
        except Exception as exc:  # noqa: BLE001
            out["cjs_error"] = str(exc)
        return out

    @tool
    def get_source_locations(func: Any, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Debug source locations (address -> line/column) of a function."""
        project = session.get(hbc_id)
        f = resolve_func(project, func)
        locs = [serde.source_location_to_dict(l)
                for l in project.hbc.source_locations(f.index)]
        return {"function_index": f.index, "locations": locs}

    @tool
    def opcode_table(version: Optional[int] = None, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """The complete opcode table for an HBC version (default: the active
        project's version, else 96)."""
        import _libhbc

        if version is None:
            project = session.active
            version = project.hbc.version() if project is not None else 96
        table = _libhbc.opcode_table(version)
        if not table:
            return {"error": f"unsupported HBC version: {version}",
                    "error_type": "UnsupportedVersionError"}
        return {"version": version,
                "opcodes": [serde.opcode_desc_to_dict(d) for d in table]}
