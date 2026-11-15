"""Register MCP tools, resources and prompts, then run the server.

Keep runtime annotations for the SDK's argument schemas; do not enable
postponed annotation evaluation in this module.
"""

from typing import Any, Optional

from cli._version import __version__
from hermit_mcp._sdk import SDK_VARIANT, Server
from hermit_mcp.session import get_session

_INSTRUCTIONS = (
    "hermit inspects, decompiles and structurally patches Hermes bytecode (HBC) "
    "from React Native bundles. Start with open_hbc(path); the returned id is "
    "used by every other tool (it defaults to the active file). Writes are "
    "in-memory until write_hbc, which never overwrites the source. Read tools "
    "return structured JSON; errors come back as {\"error\": ...}. Open files "
    "are also exposed read-only as hbc://<id>/info, /functions and /strings."
)

try:  # MCP SDK 2.x
    from mcp.server.mcpserver.exceptions import ResourceNotFoundError as _ResourceNotFound
except ImportError:  # MCP SDK 1.x
    _ResourceNotFound = ValueError  # type: ignore[assignment, misc]


def _project_or_404(session, ref: Optional[str]):
    """Resolve a project for a resource request."""
    try:
        return session.get(ref)
    except Exception as exc:  # noqa: BLE001 - re-raised as a resource-specific error
        raise _ResourceNotFound(str(exc)) from exc


def _register_resources(server: "Server", session) -> None:
    """Register unpaginated ``hbc://<id>/...`` resources."""
    from hermit_mcp import serde

    @server.resource(
        "hbc://{id}/info",
        name="hbc_info",
        title="HBC file info",
        description="Header summary, Metro/CJS modules and source files of an open file.",
        mime_type="application/json",
    )
    def hbc_info_resource(id: str) -> dict:
        """Header summary, Metro/CJS modules and source files."""
        project = _project_or_404(session, id)
        f = project.hbc
        header = f.header()

        modules: dict[str, Any] = {"metro": [], "cjs": []}
        try:
            modules["metro"] = [serde.module_to_dict(m) for m in f.recover_modules()]
        except Exception as exc:  # noqa: BLE001 - a broken module table must not fail the read
            modules["metro_error"] = str(exc)
        try:
            modules["cjs"] = [serde.cjs_module_to_dict(m) for m in f.cjs_modules()]
        except Exception as exc:  # noqa: BLE001
            modules["cjs_error"] = str(exc)

        info: dict[str, Any] = {
            "id": session.id_of(id),
            "path": project.hbc_path,
            "version": f.version(),
            "header": serde.header_to_dict(header),
            "function_count": header.function_count,
            "string_count": header.string_count,
            "modules": modules,
            "source_files": list(f.source_files()),
            "is_patched": project.is_patched,
        }
        try:
            info["debug_info"] = serde.debug_header_to_dict(f.debug_info_header())
        except Exception:  # noqa: BLE001 - no debug section
            info["debug_info"] = None
        return info

    @server.resource(
        "hbc://{id}/functions",
        name="hbc_functions",
        title="HBC functions",
        description="Every function of an open file (index, name, flags, handlers). "
                    "Use list_functions for a paginated/searchable view.",
        mime_type="application/json",
    )
    def hbc_functions_resource(id: str) -> dict:
        """The complete function table of an open file."""
        project = _project_or_404(session, id)
        funcs = list(project.hbc.functions())

        module_ids: dict = {}
        try:
            for m in project.hbc.recover_modules():
                module_ids[m.function_index] = m.module_id
        except Exception:  # noqa: BLE001 - modules are opt-in annotations
            pass

        return {
            "id": session.id_of(id),
            "total": len(funcs),
            "functions": [serde.func_to_dict(x, module_id=module_ids.get(x.index))
                          for x in funcs],
        }

    @server.resource(
        "hbc://{id}/strings",
        name="hbc_strings",
        title="HBC strings",
        description="Every string table entry of an open file (value, kind, encoding). "
                    "Use list_strings for a paginated/filtered view.",
        mime_type="application/json",
    )
    def hbc_strings_resource(id: str) -> dict:
        """The complete string table of an open file."""
        project = _project_or_404(session, id)
        f = project.hbc
        strings = list(f.strings())
        kinds = list(f.string_kinds())
        entries = list(f.string_entries())
        rows = [
            {
                "index": i,
                "value": value,
                "kind": getattr(kinds[i], "name", str(kinds[i])),
                **serde.string_entry_to_dict(entries[i]),
            }
            for i, value in enumerate(strings)
        ]
        return {"id": session.id_of(id), "total": len(rows), "strings": rows}


def _register_prompts(server: "Server", session) -> None:
    """Register the ``analyze_function`` prompt template."""
    from hermit_mcp.tools_read import resolve_func

    @server.prompt(
        name="analyze_function",
        title="Analyse a function",
        description="Ask the model to explain what a function of an open HBC file does, "
                    "using its metadata, decompiled JavaScript and disassembly. "
                    "Arguments: func (index or name), hbc_id (defaults to the active file).",
    )
    def analyze_function(func: str, hbc_id: Optional[str] = None) -> str:
        """Render the analysis prompt for one function."""
        project = session.get(hbc_id)
        f = resolve_func(project, func)

        try:
            javascript = project.hbc.decompile(f.index)
        except Exception as exc:  # noqa: BLE001 - still give the model the disassembly
            javascript = f"<decompilation failed: {exc}>"

        disasm = project.hbc.disasm(f.index)
        disasm_text = "\n".join(
            f"  {ins.offset:#06x}  {ins.mnemonic}" for ins in disasm
        )

        header = (
            f"function #{f.index} {f.name!r} "
            f"(params={f.paramCount}, frame={f.frameSize}, "
            f"strict={bool(f.isStrictMode)}, async={bool(f.isAsync)}, "
            f"generator={bool(f.isGenerator)})"
        )

        return (
            "You are analysing a Hermes bytecode (HBC) function from a React Native "
            "bundle. Explain what it does, its arguments and return value, any notable "
            "control flow, and the strings/global APIs it touches.\n\n"
            f"{header}\n\n"
            "Decompiled JavaScript:\n"
            "```javascript\n"
            f"{javascript}\n"
            "```\n\n"
            "Disassembly:\n"
            "```\n"
            f"{disasm_text}\n"
            "```\n"
        )


def build_server(root: Optional[str] = None) -> "Server":
    """Create the server with its tools, resources and prompts."""
    session = get_session(root)
    if root is not None:
        session.set_root(root)

    server = Server(name="hermit", version=__version__, instructions=_INSTRUCTIONS)

    from hermit_mcp import tools_read
    tools_read.register(server)

    try:
        from hermit_mcp import tools_edit
    except ImportError:  # editing tools not built yet
        tools_edit = None
    if tools_edit is not None:
        tools_edit.register(server)

    _register_resources(server, session)
    _register_prompts(server, session)

    return server


def run_server(transport: str = "stdio", root: Optional[str] = None,
               host: str = "127.0.0.1", port: int = 8765) -> None:
    """Build and run the server. ``transport`` is ``"stdio"``, ``"http"`` or ``"sse"``."""
    server = build_server(root)

    if transport in ("http", "streamable-http"):
        try:
            server.run(transport="streamable-http", host=host, port=port)
        except TypeError:
            server.run(transport="streamable-http")
    elif transport == "sse":
        try:
            server.run(transport="sse", host=host, port=port)
        except TypeError:  # pragma: no cover - older SDK
            server.run(transport="sse")
    else:
        server.run(transport="stdio")


__all__ = ["build_server", "run_server", "SDK_VARIANT", "__version__"]
