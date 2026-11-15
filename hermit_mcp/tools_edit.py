"""MCP editing tools for instructions, strings and literals.

``HermitProject`` applies edits in memory and validates the result. Only
``write_hbc`` writes a file. The SDK requires runtime type annotations.
"""

from typing import Any, Optional

import _libhbc
from cli.editor.encoder import encode_new_string, encode_string_new_value
from cli.literals import (
    SLPTag, decode_slp, encode_slp_sequence, encode_slp_value, reencode_value_bytes,
    rebuild_site_bytes, slp_type_name,
)
from hermit_mcp import serde
from hermit_mcp.session import get_session
from hermit_mcp.tools_read import _guard, resolve_array, resolve_func, resolve_string

# IR operands use u32; these operand types need signed conversion.
_SIGNED_OPERANDS = ("Imm32", "Addr8", "Addr32")

_TAG_BY_NAME = {slp_type_name(t).lower(): t for t in SLPTag}
_TAG_BY_NAME.update({t.name.lower(): t for t in SLPTag})


def _resolve_tag(tag: Any) -> SLPTag:
    """Accept an SLP tag as an int or a name ("Integer", "short_string", ...)."""
    if isinstance(tag, bool):
        raise ValueError(f"invalid SLP tag: {tag!r}")
    if isinstance(tag, int):
        try:
            return SLPTag(tag)
        except ValueError:
            raise ValueError(f"unknown SLP tag number: {tag}")
    key = str(tag).strip().lower().replace("_", "").replace(" ", "")
    for name, value in _TAG_BY_NAME.items():
        if name.replace("_", "") == key:
            return value
    raise ValueError(f"unknown SLP tag name: {tag!r} "
                     f"(expected one of: {[slp_type_name(t) for t in SLPTag]})")


def _value_buffer(project, site) -> bytes:
    return project.hbc.obj_value_buffer() if site.is_object else project.hbc.array_buffer()


def _decode_site_values(project, site) -> list:
    buf = _value_buffer(project, site)
    return decode_slp(buf, site.buffer_idx, site.count)


def _encoded_items(elements) -> list:
    return [(e.tag, reencode_value_bytes(e.tag, e.value)) for e in elements]


def register(server) -> None:
    """Declare the editing tools on ``server``."""
    session = get_session()

    def tool(fn):
        return server.tool(description=fn.__doc__)(_guard(fn))

    # instructions

    @tool
    def patch_instruction(func: Any, offset: int, opcode: Any,
                          operands: Optional[list] = None,
                          hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Same-size, in-place re-encoding of one instruction.

        ``offset`` is the instruction's byte offset within the function (as
        reported by disassemble), ``opcode`` an opcode number or mnemonic, and
        ``operands`` the numeric operand values (jump displacements included).
        The encoded instruction must have exactly the original length - use
        assemble_function for edits that change sizes."""
        project = session.get(hbc_id)
        f = resolve_func(project, func)
        version = project.hbc.version()

        instrs = project.hbc.disasm(f.index)
        pos = next((i for i, x in enumerate(instrs) if x.offset == offset), None)
        if pos is None:
            raise ValueError(
                f"no instruction at offset {offset:#x} in func[{f.index}] {f.name} "
                f"(valid offsets: {[hex(x.offset) for x in instrs[:20]]}"
                f"{'...' if len(instrs) > 20 else ''})")
        orig = instrs[pos]
        next_off = instrs[pos + 1].offset if pos + 1 < len(instrs) else f.bytecodeSizeInBytes
        orig_len = next_off - orig.offset

        if isinstance(opcode, str):
            table = _libhbc.opcode_table(version)
            match = next((d for d in table if d.mnemonic == opcode), None)
            if match is None:
                raise ValueError(f"unknown opcode mnemonic {opcode!r}")
            opcode_num = match.opcode
        else:
            opcode_num = int(opcode)

        enc = _libhbc.encode_instruction(version, opcode_num, [float(x) for x in (operands or [])])
        if len(enc) != orig_len:
            raise ValueError(
                f"encoded {len(enc)} B ≠ {orig_len} B original at {offset:#x} - "
                f"this is not a same-size edit (use assemble_function)")

        abs_off = f.offset + orig.offset
        project.apply_patch(f.index, {abs_off: enc})

        new_ins = project.hbc.disasm(f.index)[pos]
        return {
            "function_index": f.index,
            "offset": orig.offset,
            "old_mnemonic": orig.mnemonic,
            "mnemonic": new_ins.mnemonic,
            "opcode": new_ins.opcode,
            "bytes": enc.hex(),
            "instruction": serde.instruction_to_dict(new_ins),
            "is_patched": project.is_patched,
        }

    # strings

    @tool
    def set_string_value(string: Any, value: str, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Change a string's value (any length). The new bytes are appended to
        the string storage and the entry is re-pointed, which detaches strings
        that share storage. Identifiers are refused (their hash table would
        desync). ``string`` is an index or the exact current value."""
        project = session.get(hbc_id)
        idx = resolve_string(project, string)
        entries = project.hbc.string_entries()
        kinds = project.hbc.string_kinds()
        if kinds[idx] == _libhbc.StringKind.Identifier:
            raise ValueError("Identifier string: editing it would desync the "
                             "Identifier Hash Table")

        old_value = project.hbc.strings()[idx]
        enc = encode_string_new_value(value, entries[idx])
        # Pass the replacement value for the relocated entry.
        project.apply_string_relocation(idx, enc, value)
        return {
            "index": idx,
            "old_value": old_value,
            "new_value": value,
            "byte_length": len(enc),
            "is_patched": project.is_patched,
        }

    @tool
    def add_string(value: str, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Append a new string (kind String, ASCII only) to the string table.
        Returns its index; reference it later from a LoadConstString."""
        project = session.get(hbc_id)
        encode_new_string(value)  # validate ASCII/non-empty before touching the image
        idx = project.apply_add_string(value)
        return {"index": idx, "value": value, "is_patched": project.is_patched}

    # literals

    @tool
    def set_literal_element(site: Any, index: int, tag: Any, value: str,
                            hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Change one element of an array/object literal site. ``tag`` is an SLP
        type (name or number: Null, True, False, Number, LongString,
        ShortString, ByteString, Integer); ``value`` is the text form (ignored
        for Null/True/False). For a string tag, ``value`` is the string index.
        Type changes and shared buffers are handled by relocation."""
        project = session.get(hbc_id)
        site_idx = resolve_array(project, site)
        s = project.hbc.literal_sites()[site_idx]
        if not (0 <= index < s.count):
            raise ValueError(f"element index {index} out of range (0-{s.count - 1})")

        elements = _decode_site_values(project, s)
        tag_enum = _resolve_tag(tag)
        new_value_bytes = encode_slp_value(
            tag_enum, value, string_count=len(project.hbc.strings()))
        payload = rebuild_site_bytes(elements, index, tag_enum, new_value_bytes)

        project.apply_array_relocation(
            func_idx=s.function_index, instr_offset=s.instruction_offset,
            is_object=s.is_object, new_buffer_bytes=payload, site_idx=site_idx,
            changed_indices={index})

        new_site = project.hbc.literal_sites()[site_idx]
        return {
            "site": serde.literal_site_to_dict(
                new_site, array_buf=project.hbc.array_buffer(),
                obj_key_buf=project.hbc.obj_key_buffer(),
                obj_value_buf=project.hbc.obj_value_buffer(),
                strings=project.hbc.strings()),
            "is_patched": project.is_patched,
        }

    @tool
    def add_literal_element(site: Any, tag: Any = "Integer", value: str = "0",
                            key_index: int = 0, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Append one element to a literal site (object key-value pair for
        objects). ``tag``/``value`` describe the new value; for objects
        ``key_index`` is the string-table index of the new key."""
        project = session.get(hbc_id)
        site_idx = resolve_array(project, site)
        s = project.hbc.literal_sites()[site_idx]

        elements = _decode_site_values(project, s)
        tag_enum = _resolve_tag(tag)
        new_bytes = encode_slp_value(tag_enum, value,
                                     string_count=len(project.hbc.strings()))
        payload = encode_slp_sequence(_encoded_items(elements) + [(tag_enum, new_bytes)])

        key_payload = b""
        if s.is_object:
            old_keys = decode_slp(project.hbc.obj_key_buffer(), s.key_buffer_idx, s.count)
            key_payload = encode_slp_sequence(
                _encoded_items(old_keys) +
                [(SLPTag.SHORT_STRING if 0 <= key_index <= 0xFFFF else SLPTag.LONG_STRING,
                  encode_slp_value(
                      SLPTag.SHORT_STRING if 0 <= key_index <= 0xFFFF else SLPTag.LONG_STRING,
                      str(key_index), string_count=len(project.hbc.strings())))])

        project.apply_array_resize(
            func_idx=s.function_index, instr_offset=s.instruction_offset,
            is_object=s.is_object, is_add=True, new_buffer_bytes=payload,
            new_key_buffer_bytes=key_payload, site_idx=site_idx)

        new_site = project.hbc.literal_sites()[site_idx]
        return {
            "site": serde.literal_site_to_dict(
                new_site, array_buf=project.hbc.array_buffer(),
                obj_key_buf=project.hbc.obj_key_buffer(),
                obj_value_buf=project.hbc.obj_value_buffer(),
                strings=project.hbc.strings()),
            "is_patched": project.is_patched,
        }

    @tool
    def remove_literal_element(site: Any, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Remove the LAST element of a literal site (last key-value pair for
        objects)."""
        project = session.get(hbc_id)
        site_idx = resolve_array(project, site)
        s = project.hbc.literal_sites()[site_idx]
        if s.count == 0:
            raise ValueError(f"literal site {site_idx} has no elements to remove")

        elements = _decode_site_values(project, s)
        payload = encode_slp_sequence(_encoded_items(elements[:-1]))

        key_payload = b""
        if s.is_object:
            keys = decode_slp(project.hbc.obj_key_buffer(), s.key_buffer_idx, s.count)
            key_payload = encode_slp_sequence(_encoded_items(keys[:-1]))

        project.apply_array_resize(
            func_idx=s.function_index, instr_offset=s.instruction_offset,
            is_object=s.is_object, is_add=False, new_buffer_bytes=payload,
            new_key_buffer_bytes=key_payload, site_idx=site_idx)

        new_site = project.hbc.literal_sites()[site_idx]
        return {
            "site": serde.literal_site_to_dict(
                new_site, array_buf=project.hbc.array_buffer(),
                obj_key_buf=project.hbc.obj_key_buffer(),
                obj_value_buf=project.hbc.obj_value_buffer(),
                strings=project.hbc.strings()),
            "is_patched": project.is_patched,
        }

    # Function structure

    @tool
    def assemble_function(func: Any, ir: list, frame_size: int = 0,
                          edit_all: bool = False, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Replace a function's body with a new instruction list (insert/delete,
        jump relocation, branch relaxation, exception-handler relocation).

        ``ir`` is a list of entries, each either the object produced by
        function_ir or the tuple ``[opcode, operand_values, jump_target,
        addr_operand_pos, orig_offset]``. ``jump_target`` is the index (in this
        list) of the target instruction, or null/-1 for a non-branch. For a
        function with shared bytecode, pass ``edit_all=true`` to apply to the
        whole group (editing only one is not supported)."""
        project = session.get(hbc_id)
        f = resolve_func(project, func)
        asm = _to_asm(ir, project.hbc.version())
        size = frame_size or f.frameSize
        warnings = project.apply_insertion(f.index, asm, size, edit_all)
        return {
            "function_index": f.index,
            "name": f.name,
            "instruction_count": len(asm),
            "frame_size": size,
            "warnings": warnings,
            "is_patched": project.is_patched,
        }

    @tool
    def add_function(ir: list, frame_size: int = 1,
                     hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Add a NEW function at the end of the function table. ``ir`` has the
        shape accepted by assemble_function. Fixed metadata: one parameter
        (``this``), strict mode, no name, no exception handler or debug info."""
        project = session.get(hbc_id)
        asm = _to_asm(ir, project.hbc.version())
        idx = project.apply_add_function(asm, frame_size)
        return {"function_index": idx, "is_patched": project.is_patched}

    # image lifecycle

    @tool
    def diff_image(hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Compare the in-memory image with the file on disk: whether there are
        unsaved edits, and by how much they differ."""
        import hashlib
        import os

        project = session.get(hbc_id)
        image = project.image_bytes
        with open(project.hbc_path, "rb") as fh:
            disk = fh.read()
        changed = sum(1 for a, b in zip(image, disk) if a != b) + abs(len(image) - len(disk))
        return {
            "id": session.id_of(hbc_id),
            "path": project.hbc_path,
            "is_patched": project.is_patched,
            "byte_identical": image == disk,
            "image_size": len(image),
            "disk_size": len(disk),
            "changed_bytes": changed,
            "image_sha1": hashlib.sha1(image).hexdigest(),
            "disk_sha1": hashlib.sha1(disk).hexdigest(),
        }

    @tool
    def write_hbc(out_path: str, hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Write the current in-memory image to ``out_path`` (a faithful copy if
        there are no edits). The source file is never overwritten, and the
        output must fall inside the authorised write root."""
        project = session.get(hbc_id)
        out = session.permissions.check_write(out_path, project.hbc_path)
        written = project.write_patched(str(out))
        return {"written": written, "path": str(out), "is_patched": project.is_patched}

    @tool
    def discard_edits(hbc_id: Optional[str] = None) -> dict[str, Any]:
        """Drop every in-memory edit and reload the file from disk."""
        hbc_id_out = session.discard(hbc_id)
        project = session.get(hbc_id_out)
        return {"id": hbc_id_out, "is_patched": project.is_patched, "discarded": True}


def _to_asm(ir: list, version: int) -> list:
    """Normalize function_ir output / tuples to AsmInstr tuples:
    ``(opcode, operands, jump_target_idx, addr_operand_pos, orig_byte_offset)``.

    ``version`` selects the opcode table, used to know which operand positions
    are signed: function_ir reports raw ``u32`` values, so a negative ``Imm32``
    comes back as e.g. ``4294967291`` and must be wrapped back to ``-5`` before
    the assembler re-encodes it."""
    if not ir:
        raise ValueError("ir is empty")
    table = {d.opcode: d for d in _libhbc.opcode_table(version)}
    asm = []
    for k, entry in enumerate(ir):
        if isinstance(entry, dict):
            opcode = entry["opcode"]
            operands = [float(v) for v in entry.get("operand_values", [])]
            jt = entry.get("jump_target")
            ap = entry.get("addr_operand_pos", -1)
            orig = entry.get("orig_offset", -1)
        else:
            seq = list(entry)
            if len(seq) < 4:
                raise ValueError(f"ir[{k}] must have at least 4 fields, got {len(seq)}")
            opcode = seq[0]
            operands = [float(v) for v in (seq[1] or [])]
            jt = seq[2]
            ap = seq[3]
            orig = seq[4] if len(seq) > 4 else -1
        opcode = int(opcode)

        desc = table.get(opcode)
        if desc is not None:
            for pos, otype in enumerate(desc.operands):
                if pos >= len(operands):
                    break
                if getattr(otype, "name", str(otype)) in _SIGNED_OPERANDS:
                    iv = int(operands[pos])
                    if iv >= 2**31:            # u32 two's complement -> signed
                        iv -= 2**32
                    operands[pos] = float(iv)

        asm.append((opcode, operands, -1 if jt is None else int(jt),
                    int(ap), int(orig)))
    return asm
