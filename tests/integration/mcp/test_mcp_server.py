"""MCP tool, resource, prompt and transport integration tests.

Tests use the in-process server API and the stdio/HTTP transports with the
``hello.hbc`` fixture.
"""

import asyncio
import contextlib
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

import hermit_mcp.session as session_mod
from hermit_mcp.server import build_server

REPO_ROOT = Path(__file__).resolve().parents[3]
HELLO = REPO_ROOT / "tests" / "fixtures" / "hello.hbc"

try:  # the not-found error the resources raise for an unknown hbc id
    from mcp.server.mcpserver.exceptions import ResourceNotFoundError
except ImportError:  # pragma: no cover - mcp < 2
    ResourceNotFoundError = Exception  # type: ignore[assignment, misc]

# Read tool names are also checked by test_mcp_read.py.
READ_TOOLS = {
    "open_hbc", "list_open_files", "close_hbc", "hbc_info", "section_map",
    "verify_roundtrip", "list_functions", "get_function", "function_ir",
    "list_strings", "get_string_xrefs", "list_literal_sites", "disassemble",
    "decompile", "get_cfg", "get_call_graph", "list_modules",
    "get_source_locations", "opcode_table",
}


def run(coro):
    """Run a coroutine from a synchronous test."""
    return asyncio.run(coro)


# In-process server: tools, resources, prompts

@pytest.fixture()
def server(tmp_path):
    """A fresh server with an isolated Session and a tmp write root."""
    session_mod._session = None
    srv = build_server(root=str(tmp_path))
    yield srv
    session_mod._session = None


@pytest.fixture()
def opened(server):
    """``(server, hbc_id)`` with the hello fixture opened in the session."""
    session = session_mod.get_session()
    hbc_id, _ = session.open(str(HELLO))
    return server, hbc_id


def _read_json(server, uri):
    """Read a resource and JSON-decode its single text part."""
    parts = run(server.read_resource(uri))
    item = next(iter(parts))
    assert item.mime_type == "application/json", item.mime_type
    return json.loads(item.content)


def test_list_tools_includes_read_tools(server):
    names = {t.name for t in run(server.list_tools())}
    assert READ_TOOLS <= names


def test_list_tools_includes_edit_tools_when_available(server):
    """Check the editing tools registered by ``tools_edit``."""
    try:
        from hermit_mcp._sdk import Server as _Server
        from hermit_mcp import tools_edit
    except Exception as exc:  # noqa: BLE001 - editing tools not built yet
        pytest.skip(f"tools_edit not importable: {exc}")

    probe = _Server(name="probe")
    tools_edit.register(probe)
    edit_names = {info.name for info in probe._tool_manager.list_tools()}
    assert edit_names, "tools_edit registered no tools"

    names = {t.name for t in run(server.list_tools())}
    assert edit_names <= names, f"missing from list_tools: {edit_names - names}"


def test_list_resource_templates(server):
    templates = {t.uri_template for t in run(server.list_resource_templates())}
    assert templates == {"hbc://{id}/info", "hbc://{id}/functions", "hbc://{id}/strings"}


def test_read_info_resource(opened):
    server, hbc_id = opened
    info = _read_json(server, f"hbc://{hbc_id}/info")
    assert info["id"] == hbc_id
    assert info["version"] == 96
    assert info["header"]["function_count"] == 2
    assert info["function_count"] == 2
    assert info["string_count"] == 8
    assert set(info["modules"]) >= {"metro", "cjs"}
    assert isinstance(info["source_files"], list)


def test_read_functions_resource(opened):
    server, hbc_id = opened
    data = _read_json(server, f"hbc://{hbc_id}/functions")
    assert data["id"] == hbc_id
    assert data["total"] == 2
    names = {f["name"] for f in data["functions"]}
    assert "global" in names
    assert all("index" in f and "frame_size" in f for f in data["functions"])


def test_read_strings_resource(opened):
    server, hbc_id = opened
    data = _read_json(server, f"hbc://{hbc_id}/strings")
    assert data["total"] == 8
    assert len(data["strings"]) == 8
    assert {s["kind"] for s in data["strings"]} <= {"String", "Identifier"}


def test_read_unknown_resource_id(server):
    with pytest.raises(ResourceNotFoundError) as excinfo:
        run(server.read_resource("hbc://hbc999/info"))
    assert "hbc999" in str(excinfo.value)


def test_list_prompts(server):
    names = {p.name for p in run(server.list_prompts())}
    assert "analyze_function" in names


def test_get_prompt_analyze_function(opened):
    server, hbc_id = opened
    result = run(server.get_prompt("analyze_function",
                                   {"func": "global", "hbc_id": hbc_id}))
    assert result.messages
    message = result.messages[0]
    assert message.role == "user"
    text = message.content.text
    assert "global" in text
    assert "```javascript" in text
    assert "Disassembly" in text


def test_get_prompt_unknown_name(server):
    with pytest.raises(Exception):
        run(server.get_prompt("does_not_exist", {}))


# Real transports: stdio subprocess, streamable HTTP (arg + env)

def _server_env(extra=None):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO_ROOT / "build" / "bindings")
    if extra:
        env.update(extra)
    return env


def _free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def _spawn(args, extra_env=None):
    """Start ``python -m hermit_mcp`` in a subprocess; always tear it down."""
    proc = subprocess.Popen(
        [sys.executable, "-m", "hermit_mcp", *args],
        env=_server_env(extra_env), cwd=str(REPO_ROOT),
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    try:
        yield proc
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def _wait_port(port, timeout=30.0):
    """Block until the HTTP server accepts a TCP connection."""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.1)
    raise AssertionError(f"HTTP port {port} never opened")


def test_stdio_transport_end_to_end():
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(
        command=sys.executable, args=["-m", "hermit_mcp"],
        env=_server_env(), cwd=str(REPO_ROOT),
    )

    async def scenario():
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                init = await client.initialize()
                assert init.server_info.name == "hermit"

                tools = {t.name for t in (await client.list_tools()).tools}
                assert READ_TOOLS <= tools

                templates = {t.uri_template
                             for t in (await client.list_resource_templates()).resource_templates}
                assert "hbc://{id}/info" in templates

                prompts = {p.name for p in (await client.list_prompts()).prompts}
                assert "analyze_function" in prompts

                call = await client.call_tool("open_hbc", {"path": str(HELLO)})
                hbc_id = call.structured_content["id"]

                info = await client.read_resource(f"hbc://{hbc_id}/info")
                assert json.loads(info.contents[0].text)["version"] == 96

                prompt = await client.get_prompt("analyze_function", {"func": "0"})
                assert prompt.messages

    run(scenario())


@pytest.mark.parametrize("via_env", [False, True], ids=["by-argument", "by-env"])
def test_http_transport_startup(via_env):
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    port = _free_port()
    if via_env:
        args = []
        extra_env = {"HERMIT_MCP_TRANSPORT": "http", "HERMIT_MCP_PORT": str(port)}
    else:
        args = ["--transport", "http", "--port", str(port)]
        extra_env = None

    async def scenario():
        url = f"http://127.0.0.1:{port}/mcp"
        async with streamable_http_client(url) as (read, write):
            async with ClientSession(read, write) as client:
                init = await client.initialize()
                assert init.server_info.name == "hermit"
                tools = {t.name for t in (await client.list_tools()).tools}
                assert READ_TOOLS <= tools
                return tools

    with _spawn(args, extra_env):
        _wait_port(port)
        tools = run(scenario())
    assert "open_hbc" in tools


def test_sse_transport_startup():
    from mcp import ClientSession
    from mcp.client.sse import sse_client

    port = _free_port()

    async def scenario():
        async with sse_client(f"http://127.0.0.1:{port}/sse") as (read, write):
            async with ClientSession(read, write) as client:
                init = await client.initialize()
                assert init.server_info.name == "hermit"
                return {t.name for t in (await client.list_tools()).tools}

    with _spawn(["--transport", "sse", "--port", str(port)]):
        _wait_port(port)
        tools = run(scenario())
    assert "open_hbc" in tools


def test_module_help_and_version_are_dependency_light():
    """``--version``/``--help`` must work without loading the SDK or terminal stack."""
    for flag, needle in (("--version", "hermit-mcp"), ("--help", "--transport")):
        out = subprocess.run(
            [sys.executable, "-m", "hermit_mcp", flag],
            env=_server_env(), cwd=str(REPO_ROOT),
            capture_output=True, text=True, timeout=30,
        )
        assert out.returncode == 0, out.stderr
        assert needle in (out.stdout + out.stderr)
