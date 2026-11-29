"""Dependency-gated container entry point; imports only the standard library."""

import sys
from pathlib import Path
from typing import NoReturn

from jailbee import cli_context, container_deps

PACKAGE_DIR = Path("/opt/jailbee/app/current/jailbee")


def main() -> NoReturn:
    if sys.argv[1:] == ["hook", "statusline"]:
        # Runs on every statusline refresh: skip the dependency check and the
        # Typer tree. Standard library only, and never an error on screen.
        from jailbee.claude_statusline import main as statusline_main

        raise SystemExit(statusline_main())
    error = container_deps.check()
    if error:
        print(error, file=sys.stderr)
        raise SystemExit(cli_context.EXIT_DEPS)
    if not PACKAGE_DIR.exists():
        print("jailbee code is not mounted — run `jb apply` on the host", file=sys.stderr)
        raise SystemExit(cli_context.EXIT_NOT_MOUNTED)
    if len(sys.argv) > 1:
        error = cli_context.wrong_side_message(sys.argv[1], "container")
        if error:
            print(error, file=sys.stderr)
            raise SystemExit(2)
    if sys.argv[1:2] == ["_agent-snapshot"]:
        from jailbee.agent_snapshot import main as snapshot_main

        raise SystemExit(snapshot_main(sys.argv[2:]))
    from jailbee.container_cli import container_app

    container_app(prog_name="jailbee")
    raise SystemExit(0)


if __name__ == "__main__":
    main()
