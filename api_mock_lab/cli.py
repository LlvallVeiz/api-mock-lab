"""Command line interface.

    python -m api_mock_lab serve   --routes examples/routes.json [--port 8080] [--journal journal.json]
    python -m api_mock_lab verify  --journal journal.json --expect expectations.json
    python -m api_mock_lab journal --journal journal.json [--route get-user]

Exit codes: 0 = success / all expectations passed, 1 = verification
failed, 2 = usage or file error (argparse also uses 2).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .journal import Journal
from .routes import RouteSet
from .server import MockServer
from .verify import verify_expectations


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="api-mock-lab",
                                     description="Mock API server + contract-testing lab")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="load routes JSON and serve until Ctrl-C")
    serve.add_argument("--routes", required=True, help="path to routes JSON file")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8080)
    serve.add_argument("--journal", default=None,
                       help="optional path: persist the request journal to this JSON file")

    verify = sub.add_parser("verify", help="check a journal file against expectations JSON")
    verify.add_argument("--journal", required=True)
    verify.add_argument("--expect", required=True)

    journal = sub.add_parser("journal", help="print entries from a journal file")
    journal.add_argument("--journal", required=True)
    journal.add_argument("--route", default=None, help="only entries matched to this route id")
    journal.add_argument("--json", action="store_true", help="print full JSON instead of lines")
    return parser


def _cmd_serve(args: argparse.Namespace) -> int:
    route_set = RouteSet.from_json_file(args.routes)
    server = MockServer(route_set, host=args.host, port=args.port,
                        journal_path=args.journal)
    server.start()
    print(f"api-mock-lab serving {len(route_set.routes)} route(s) at {server.url} "
          f"(Ctrl-C to stop)", flush=True)
    try:
        while True:
            server._thread.join(timeout=0.5)  # type: ignore[union-attr]
            if not server._thread.is_alive():  # type: ignore[union-attr]
                break
    except KeyboardInterrupt:
        print("\nstopping…")
    finally:
        server.stop()
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    journal = Journal.load(args.journal)
    expectations = json.loads(Path(args.expect).read_text(encoding="utf-8"))
    if isinstance(expectations, dict):
        expectations = expectations.get("expectations", [])
    failures = verify_expectations(journal.entries, expectations)
    if failures:
        for failure in failures:
            print(f"FAIL: {failure}")
        print(f"{len(failures)} expectation(s) failed out of {len(expectations)}")
        return 1
    print(f"OK: all {len(expectations)} expectation(s) passed "
          f"({len(journal)} journal entries)")
    return 0


def _cmd_journal(args: argparse.Namespace) -> int:
    journal = Journal.load(args.journal)
    entries = journal.entries
    if args.route:
        entries = [e for e in entries if e.matched_route == args.route]
    if args.json:
        print(json.dumps([e.to_dict() for e in entries], indent=2))
        return 0
    if not entries:
        print("(journal is empty)")
        return 0
    for i, entry in enumerate(entries, 1):
        route = entry.matched_route or "-"
        status = "DROP" if entry.dropped else str(entry.status)
        print(f"{i:>3}  {entry.timestamp}  {entry.method:<6} {entry.path}  "
              f"-> {status}  route={route}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handlers = {"serve": _cmd_serve, "verify": _cmd_verify, "journal": _cmd_journal}
    try:
        return handlers[args.command](args)
    except FileNotFoundError as exc:
        print(f"error: file not found: {exc.filename}", file=sys.stderr)
        return 2
    except (ValueError, KeyError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
