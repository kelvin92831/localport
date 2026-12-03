"""Command line interface for localport."""

import argparse
from contextlib import ExitStack
from dataclasses import asdict
from functools import partial
import json
import os
import sys

from . import backends


class Parser(argparse.ArgumentParser):
    def __init__(self, *args, json_errors=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.json_errors = json_errors

    def error(self, message):
        if self.json_errors:
            print(json.dumps({"error": message}))
            raise SystemExit(2)
        super().error(message)


def integer_in_range(label, maximum):
    def parse(value):
        try:
            number = int(value)
        except ValueError:
            number = 0
        if not 1 <= number <= maximum:
            raise argparse.ArgumentTypeError(f"{label} must be an integer from 1 to {maximum}")
        return number

    return parse


def make_parser(json_errors):
    parser_type = partial(Parser, json_errors=json_errors)
    parser = parser_type(prog="localport", description="Inspect and clean up local TCP listeners.")
    parser.add_argument("--json", action="store_true", help="emit JSON")
    commands = parser.add_subparsers(dest="command", required=True, parser_class=parser_type)
    listing = commands.add_parser("list", help="list listening TCP sockets")
    check = commands.add_parser("check", help="check for listeners on a TCP port")
    stop = commands.add_parser("stop", help="request a cooperative shutdown")
    for command in (listing, check, stop):
        command.add_argument("--json", action="store_true", default=argparse.SUPPRESS, help="emit JSON")
    port = integer_in_range("port", 65535)
    check.add_argument("port", type=port)
    target = stop.add_mutually_exclusive_group(required=True)
    target.add_argument("port", nargs="?", type=port)
    target.add_argument("--pid", type=integer_in_range("PID", 2**31 - 1))
    stop.add_argument("--yes", action="store_true", help="approve the shutdown without prompting")
    stop.add_argument("--dry-run", action="store_true", help="show targets without requesting shutdown")
    return parser


def on_port(port):
    return [row for row in backends.listeners() if row.port == port]


def port_pids(port):
    rows = on_port(port)
    if any(row.pid is None for row in rows):
        raise backends.LocalportError(
            f"TCP port {port} has a listener whose PID is unavailable. "
            "Use --pid if you can identify the process independently."
        )
    return sorted({row.pid for row in rows})


def print_list(rows):
    if not rows:
        print("No matching TCP listeners found.")
        return
    print(f"{'PORT':>5}  {'LOCAL ADDRESS':<26}  {'PID':>8}  PROCESS")
    for row in rows:
        pid = row.pid if row.pid is not None else "?"
        print(f"{row.port:>5}  {row.address:<26}  {pid:>8}  {row.process or '?'}")


def error_text(exc):
    if isinstance(exc, PermissionError) or getattr(exc, "winerror", None) == 5:
        return f"Permission denied: {exc}"
    return str(exc)


def stop(args):
    if not args.dry_run and not args.yes and not sys.stdin.isatty():
        raise backends.LocalportError("Non-interactive stop requires --yes. Use --dry-run to preview targets.")
    pids = [args.pid] if args.pid is not None else port_pids(args.port)
    if not pids:
        raise backends.LocalportError(f"No TCP listener found on port {args.port}.")
    protected = {1, os.getpid()}
    if sys.platform == "win32":
        protected.add(4)  # Windows System process.
    blocked = protected.intersection(pids)
    if blocked:
        raise backends.LocalportError(f"Refusing to stop protected PID(s): {', '.join(map(str, sorted(blocked)))}.")

    result = {"port": args.port, "pids": pids}
    if args.dry_run:
        return {**result, "status": "dry-run"}, 0

    with ExitStack() as stack:
        requests = []
        for pid in pids:
            try:
                requests.append(stack.enter_context(backends.stop_request(pid)))
            except (OSError, backends.LocalportError) as exc:
                raise backends.LocalportError(f"PID {pid}: {error_text(exc)}") from exc
        if not args.yes:
            print(f"Request shutdown of PID(s) {', '.join(map(str, pids))}? [y/N] ",
                  end="", file=sys.stderr, flush=True)
            if sys.stdin.readline().strip().lower() not in {"y", "yes"}:
                return {**result, "status": "cancelled"}, 1
        if args.port is not None and pids != port_pids(args.port):
            raise backends.LocalportError(f"Listeners on port {args.port} changed. Run the command again.")
        outcomes = []
        for pid, request in zip(pids, requests):
            try:
                request()
            except (OSError, backends.LocalportError) as exc:
                outcomes.append({"pid": pid, "error": error_text(exc)})
            else:
                outcomes.append({"pid": pid, "status": "requested"})

    failed = any("error" in outcome for outcome in outcomes)
    return {**result, "status": "failed" if failed else "requested", "results": outcomes}, int(failed)


def print_stop(result):
    if result["status"] == "dry-run":
        print(f"Dry run. Would request shutdown of PID(s) {', '.join(map(str, result['pids']))}.")
    elif result["status"] == "cancelled":
        print("Cancelled.")
    else:
        for outcome in result["results"]:
            pid = outcome["pid"]
            if "error" in outcome:
                print(f"localport: PID {pid}: {outcome['error']}", file=sys.stderr)
            else:
                print(f"Shutdown requested for PID {pid}.")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    args = make_parser(json_errors="--json" in argv).parse_args(argv)
    try:
        if args.command == "stop":
            result, status = stop(args)
            if args.json:
                print(json.dumps(result))
            else:
                print_stop(result)
            return status
        if args.command == "list":
            rows = backends.listeners()
            result = {"listeners": [asdict(row) for row in rows]}
        else:
            rows = on_port(args.port)
            result = {"port": args.port, "listening": bool(rows), "listeners": [asdict(row) for row in rows]}
        if args.json:
            print(json.dumps(result))
        else:
            print_list(rows)
        return int(args.command == "check" and not rows)
    except (OSError, backends.LocalportError) as exc:
        if args.json:
            print(json.dumps({"error": error_text(exc)}))
        else:
            print(f"localport: {error_text(exc)}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        if args.json:
            print(json.dumps({"error": "Interrupted."}))
        else:
            print("\nInterrupted.", file=sys.stderr)
        return 130
