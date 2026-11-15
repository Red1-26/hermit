"""CLI entry point for the interactive shell and ``hermit mcp``.

The MCP subcommand is dispatched before parsing to retain the optional HBC
file argument of the original CLI.
"""

from __future__ import annotations

import argparse
import sys

from cli._version import __version__


def cmd_mcp(argv: list[str]) -> int:
    """Run the MCP server with its own argument parser."""
    from hermit_mcp.__main__ import main as mcp_main

    return mcp_main(argv)


def main(argv: list[str] | None = None) -> None:
    argv = list(sys.argv[1:]) if argv is None else list(argv)

    if argv and argv[0] == "mcp":
        raise SystemExit(cmd_mcp(argv[1:]))

    parser = argparse.ArgumentParser(
        prog="hermit",
        description="Hermes Reverse Engineering & Manipulation Interactive Toolkit.",
    )
    parser.add_argument("file", nargs="?", help="HBC file to open (.hbc)")
    parser.add_argument("--version", action="version", version=f"hermit {__version__}")
    args = parser.parse_args(argv)

    from cli.repl import HermitREPL  # imported late: --version/--help don't need the C++ module
    HermitREPL().run(args.file)


if __name__ == "__main__":
    main()
