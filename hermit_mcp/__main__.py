"""Command-line entry point for ``python -m hermit_mcp``.

The server is imported after parsing arguments, so help and version work
without its runtime dependencies.
"""

from __future__ import annotations

import argparse
import os
import sys

from cli._version import __version__


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hermit-mcp",
        description="MCP server exposing hermit's Hermes bytecode (HBC) "
                    "analysis and patching tools.",
    )
    parser.add_argument(
        "--version", action="version", version=f"hermit-mcp {__version__}",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "http", "sse"),
        default=os.environ.get("HERMIT_MCP_TRANSPORT", "stdio"),
        help="transport to use (default: stdio, or $HERMIT_MCP_TRANSPORT). "
             "'http' runs streamable HTTP + SSE; 'sse' runs the legacy "
             "HTTP + SSE transport.",
    )
    parser.add_argument(
        "--root",
        default=os.environ.get("HERMIT_MCP_ROOT"),
        help="authorised write root; write_hbc refuses paths outside it "
             "(default: $HERMIT_MCP_ROOT, else the working directory).",
    )
    parser.add_argument(
        "--host", default=os.environ.get("HERMIT_MCP_HOST", "127.0.0.1"),
        help="HTTP host (only with --transport http or sse).",
    )
    parser.add_argument(
        "--port", type=int,
        default=int(os.environ.get("HERMIT_MCP_PORT", "8765")),
        help="HTTP port (only with --transport http or sse, default 8765).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    from hermit_mcp.server import run_server

    try:
        run_server(
            transport=args.transport, root=args.root,
            host=args.host, port=args.port,
        )
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
