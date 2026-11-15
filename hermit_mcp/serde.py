"""Convert ``_libhbc`` objects to JSON-compatible values.

Binary fields, including hashes and literal buffers, use hex encoding.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from cli.literals import SLPTag, decode_slp, slp_type_name

_STRING_TAGS = (SLPTag.LONG_STRING, SLPTag.SHORT_STRING, SLPTag.BYTE_STRING)

# Signed operand types.
_SIGNED_OPERANDS = ("Imm32", "Addr8", "Addr32")


def _enum_name(value: Any) -> str:
    return getattr(value, "name", str(value))


# Strip the kind added by the disassembler, without importing the terminal UI.
def _strip_kind_suffix(s: str) -> str:
    for suffix in (" [identifier]", " [string]"):
        if s.endswith(suffix):
            return s[: -len(suffix)]
    return s


# Header and strings

def header_to_dict(h) -> dict:
    return {
        "version": h.version,
        "file_length": h.file_length,
        "global_code_index": h.global_code_index,
        "function_count": h.function_count,
        "string_kind_count": h.string_kind_count,
        "identifier_count": h.identifier_count,
        "string_count": h.string_count,
        "overflow_string_count": h.overflow_string_count,
        "string_storage_size": h.string_storage_size,
        "array_buffer_size": h.array_buffer_size,
        "obj_key_buffer_size": h.obj_key_buffer_size,
        "obj_value_buffer_size": h.obj_value_buffer_size,
        "reg_exp_count": h.reg_exp_count,
        "debug_info_offset": h.debug_info_offset,
        "source_hash": bytes(h.source_hash).hex(),
    }


def string_entry_to_dict(e) -> dict:
    return {
        "storage_offset": e.storage_offset,
        "byte_length": e.byte_length,
        "char_length": e.char_length,
        "is_utf16": e.is_utf16,
        "is_overflow": e.is_overflow,
        "kind": _enum_name(e.kind),
    }


# Functions, instructions, operands

def exception_handler_to_dict(eh) -> dict:
    return {"start": eh.start, "end": eh.end, "target": eh.target}


def func_to_dict(f, *, module_id: Optional[int] = None) -> dict:
    d = {
        "index": f.index,
        "name": f.name,
        "offset": f.offset,
        "size": f.bytecodeSizeInBytes,
        "param_count": f.paramCount,
        "frame_size": f.frameSize,
        "info_offset": f.infoOffset,
        "is_strict": f.isStrictMode,
        "is_async": f.isAsync,
        "is_generator": f.isGenerator,
        "has_exception_handler": f.hasExceptionHandler,
        "has_debug_info": f.hasDebugInfo,
        "prohibit_call": f.prohibitCall,
        "prohibit_construct": f.prohibitConstruct,
        "shared": f.shared,
        "share_count": f.shareCount,
        "overflowed": f.overflowed,
        "has_preserved_source": f.hasPreservedSource,
        "source_is_hidden": f.sourceIsHidden,
        "exception_handlers": [exception_handler_to_dict(x) for x in f.exceptionHandlers],
    }
    if module_id is not None:
        d["module_id"] = module_id
    if f.preservedSource:
        d["preserved_source"] = f.preservedSource
    return d


def operand_to_dict(op) -> dict:
    t = _enum_name(op.type)
    d: dict = {"type": t}
    if t == "Double":
        d["value"] = op.f64
    elif t in _SIGNED_OPERANDS:
        d["value"] = op.i32
    else:
        d["value"] = op.u32
    if t == "StringID":
        d["string"] = _strip_kind_suffix(op.resolved_string)
    return d


def instruction_to_dict(ins) -> dict:
    d = {
        "offset": ins.offset,
        "opcode": ins.opcode,
        "mnemonic": ins.mnemonic,
        "operands": [operand_to_dict(o) for o in ins.operands],
    }
    if ins.switch_targets:
        d["switch_targets"] = list(ins.switch_targets)
    return d


# CFG

def cfg_edge_to_dict(e) -> dict:
    return {"target_id": e.target_id, "kind": _enum_name(e.kind)}


def basic_block_to_dict(b, *, with_instructions: bool = False) -> dict:
    d = {
        "id": b.id,
        "start_offset": b.start_offset,
        "end_offset": b.end_offset,
        "is_loop_header": b.is_loop_header,
        "successors": [cfg_edge_to_dict(e) for e in b.successors],
        "predecessors": list(b.predecessors),
    }
    if with_instructions:
        d["instructions"] = [instruction_to_dict(i) for i in b.instructions]
    return d


def cfg_to_dict(cfg, *, with_instructions: bool = False) -> dict:
    return {
        "entry_id": cfg.entry_id,
        "has_loops": cfg.has_loops,
        "blocks": [basic_block_to_dict(b, with_instructions=with_instructions)
                   for b in cfg.blocks],
    }


# XREFs, call graph, modules

def xref_site_to_dict(s) -> dict:
    return {
        "function_index": s.function_index,
        "instruction_offset": s.instruction_offset,
        "mnemonic": s.mnemonic,
    }


def string_xref_to_dict(x) -> dict:
    return {
        "string_index": x.string_index,
        "string_value": x.string_value,
        "sites": [xref_site_to_dict(s) for s in x.sites],
    }


def call_site_to_dict(c) -> dict:
    return {
        "caller_index": c.caller_index,
        "callee_index": c.callee_index if c.is_resolved else None,
        "offset": c.offset,
        "is_direct": c.is_direct,
        "mnemonic": c.mnemonic,
        "is_resolved": c.is_resolved,
    }


def module_to_dict(m) -> dict:
    return {"function_index": m.function_index, "module_id": m.module_id}


def cjs_module_to_dict(m) -> dict:
    return {
        "function_index": m.function_index,
        "is_statically_resolved": m.is_statically_resolved,
        "module_id": m.module_id,
        "module_path": m.module_path,
    }


# Sections, source locations, debug info

def section_to_dict(s) -> dict:
    return {"name": s.name, "offset": s.offset, "size": s.size, "align": s.align}


def source_location_to_dict(loc) -> dict:
    return {"address": loc.address, "line": loc.line, "column": loc.column}


def debug_header_to_dict(h) -> dict:
    return {
        "filename_count": h.filename_count,
        "filename_storage_size": h.filename_storage_size,
        "file_region_count": h.file_region_count,
        "source_loc_data_end": h.source_loc_data_end,
        "scope_desc_data_end": h.scope_desc_data_end,
        "textified_callees_end": h.textified_callees_end,
        "string_table_end": h.string_table_end,
    }


# Opcode table

def opcode_desc_to_dict(d) -> dict:
    return {
        "opcode": d.opcode,
        "mnemonic": d.mnemonic,
        "operands": [_enum_name(t) for t in d.operands],
        "string_ref_mask": d.string_ref_mask,
        "jump_kind": d.jump_kind,
    }


# Literals (SLP buffers)

def slp_element_to_dict(item, strings: list) -> dict:
    d: dict = {"tag": slp_type_name(item.tag), "value": item.value,
               "byte_off": item.byte_off, "byte_len": item.byte_len}
    if item.tag in _STRING_TAGS and isinstance(item.value, int) \
            and 0 <= item.value < len(strings):
        d["string"] = strings[item.value]
    return d


def _decode_elements(buf: bytes, start: int, count: int, strings: list) -> list:
    return [slp_element_to_dict(e, strings) for e in decode_slp(buf, start, count)]


def literal_site_to_dict(site, *, array_buf: bytes = b"",
                         obj_key_buf: bytes = b"", obj_value_buf: bytes = b"",
                         strings: Optional[list] = None, decode: bool = True) -> dict:
    strings = strings or []
    d = {
        "function_index": site.function_index,
        "instruction_offset": site.instruction_offset,
        "mnemonic": site.mnemonic,
        "is_object": site.is_object,
        "count": site.count,
        "buffer_idx": site.buffer_idx,
        "key_buffer_idx": site.key_buffer_idx,
    }
    if not decode or site.count == 0:
        return d

    value_buf = obj_value_buf if site.is_object else array_buf
    try:
        d["elements"] = _decode_elements(value_buf, site.buffer_idx, site.count, strings)
    except Exception as exc:  # truncated/garbled buffer: report, don't crash
        d["decode_error"] = str(exc)
    if site.is_object:
        try:
            d["keys"] = _decode_elements(obj_key_buf, site.key_buffer_idx, site.count, strings)
        except Exception as exc:
            d["key_decode_error"] = str(exc)
    return d


# Small helpers

def paginate(items: Iterable, limit: Optional[int], offset: int) -> tuple[list, int]:
    """Return ``(page, total)`` for a listing: ``offset`` then ``limit`` items."""
    seq = list(items)
    total = len(seq)
    offset = max(0, offset or 0)
    if limit is None or limit < 0:
        return seq[offset:], total
    return seq[offset:offset + limit], total
