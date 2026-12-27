"""Command line: ``python -m homeroster <command>``.

  check     Load the configuration and test the connection to every service (exit code 1 on failure).
  serve     Start the web server (what the Docker image runs).
  apply-language APP
            Apply each person's language settings again to their existing account in one app, e.g. jellyfin.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from . import __version__
from .config import ConfigError, load_config


def _check(args: argparse.Namespace) -> int:
    from .core.roster import Roster
    from .i18n import set_language

    try:
        config = load_config(args.config)
        roster = Roster(config)
    except (ConfigError, LookupError, ValueError) as e:
        print(f"✗ {e}")
        return 1
    set_language(config.language)
    print(f"HomeRoster {__version__} · {len(roster.apps)} app(s)\n")
    results = asyncio.run(roster.health_all())
    for item in results:
        mark = "✓" if item["ok"] else "✗"
        version = f" ({item['version']})" if item["version"] else ""
        print(f"  {mark} {item['label']:<24} {item['message']}{version}")
    return 0 if all(item["ok"] for item in results) else 1


def _apply_language(args: argparse.Namespace) -> int:
    from . import db
    from .core.roster import Roster
    from .i18n import set_language
    from .providers.base import ServiceError

    try:
        config = load_config(args.config)
        if not os.path.isfile(config.db_path):  # connecting would create an empty one
            raise ConfigError(f"database not found: {config.db_path} (check HOMEROSTER_DATA)")
        roster = Roster(config)
        set_language(config.language)
        db.connect(config.db_path)
        results = asyncio.run(roster.apply_language_to_all(args.app))
    except (ConfigError, LookupError, ValueError, ServiceError) as e:
        print(f"✗ {e}")
        return 1
    for login, error in results:
        print(f"  ✗ {login}: {error}" if error else f"  ✓ {login}")
    failed = sum(1 for _, error in results if error)
    print(f"{len(results) - failed} account(s) updated, {failed} failed")
    return 1 if failed else 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("homeroster.web.app:create_app", factory=True, host=args.host, port=args.port,
                proxy_headers=False, server_header=False, log_level="info")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="homeroster", description="Manage the people you share your homelab with.")
    parser.add_argument("--version", action="version", version=f"HomeRoster {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="test the connection to every configured service")
    check.add_argument("--config", default=os.environ.get("HOMEROSTER_CONFIG"))
    check.set_defaults(func=_check)
    language = sub.add_parser("apply-language", help="apply each person's language to their existing accounts in one app")
    language.add_argument("app", help="app id in the configuration, e.g. jellyfin")
    language.add_argument("--config", default=os.environ.get("HOMEROSTER_CONFIG"))
    language.set_defaults(func=_apply_language)
    serve = sub.add_parser("serve", help="start the web server")
    serve.add_argument("--host", default="0.0.0.0")
    serve.add_argument("--port", type=int, default=int(os.environ.get("HOMEROSTER_PORT", "8000")))
    serve.set_defaults(func=_serve)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
