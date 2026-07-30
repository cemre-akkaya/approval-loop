"""CLI: audit | cleanup | drain | queue-ls | undo | dry-run | export-types.

The CLI needs your registry, which lives in your code. Point it at a module
exposing `registry` (an ActionRegistry) and optionally `queue` via
--app "my_package.my_module".
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys

from . import audit as audit_mod
from .backends.sqlite import SqliteBackend
from .cleanup import cleanup as run_cleanup
from .dispatch import Dispatcher
from .proposal import ProposalStatus
from .registry import ActionRegistry, Context


def _load_app(spec: str):
    # Console scripts don't put the working directory on sys.path; the
    # caller's app module almost always lives there.
    if os.getcwd() not in sys.path:
        sys.path.insert(0, os.getcwd())
    module = importlib.import_module(spec)
    registry = getattr(module, "registry", None)
    if not isinstance(registry, ActionRegistry):
        raise SystemExit(
            f"--app module '{spec}' must expose `registry: ActionRegistry`"
        )
    queue = getattr(module, "queue", None)
    ctx = getattr(module, "ctx", None) or Context()
    return registry, queue, ctx


def _queue(args, fallback_queue):
    if fallback_queue is not None:
        return fallback_queue
    return SqliteBackend(args.db)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="approval-loop")
    parser.add_argument(
        "--app",
        help="import path of a module exposing `registry` (and optionally `queue`, `ctx`)",
    )
    parser.add_argument("--db", default="approval_loop.db", help="sqlite path (default backend)")
    sub = parser.add_subparsers(dest="command", required=True)

    p_audit = sub.add_parser("audit", help="coverage / honesty audit of the queue")
    p_audit.add_argument("--status", default="pending")
    p_audit.add_argument("--topic")
    p_audit.add_argument("--format", choices=["table", "json", "md"], default="table")
    p_audit.add_argument(
        "--fail-under",
        type=float,
        help="exit 1 if effective coverage is below this fraction (CI gate)",
    )

    p_cleanup = sub.add_parser("cleanup", help="reject queued proposals that no longer validate")
    p_cleanup.add_argument("--apply", action="store_true", help="actually reject (default: dry run)")

    sub.add_parser("drain", help="execute the approved queue once, then exit")

    p_ls = sub.add_parser("queue-ls", help="list proposals")
    p_ls.add_argument("--status")
    p_ls.add_argument("--topic")

    p_undo = sub.add_parser("undo", help="undo an executed proposal")
    p_undo.add_argument("proposal_id")

    p_dry = sub.add_parser("dry-run", help="validate a proposal without executing")
    p_dry.add_argument("proposal_id")

    p_export = sub.add_parser("export-types", help="dump registry snapshot JSON for UI/TS use")
    p_export.add_argument("--out", default="-")

    args = parser.parse_args(argv)

    if not args.app:
        raise SystemExit("--app is required (module exposing your ActionRegistry)")
    registry, app_queue, ctx = _load_app(args.app)

    if args.command == "export-types":
        payload = json.dumps(registry.export_snapshot(), indent=2)
        if args.out == "-":
            print(payload)
        else:
            with open(args.out, "w") as f:
                f.write(payload)
        return 0

    queue = _queue(args, app_queue)

    if args.command == "audit":
        report = audit_mod.run(
            queue, registry, status=ProposalStatus(args.status), topic=args.topic
        )
        renderer = {
            "table": audit_mod.render_table,
            "json": audit_mod.render_json,
            "md": audit_mod.render_markdown,
        }[args.format]
        print(renderer(report))
        if args.fail_under is not None and report.effective_coverage < args.fail_under:
            print(
                f"FAIL: effective coverage {report.effective_coverage:.1%} "
                f"< --fail-under {args.fail_under:.1%}",
                file=sys.stderr,
            )
            return 1
        return 0

    if args.command == "cleanup":
        print(run_cleanup(queue, registry, apply=args.apply).render())
        return 0

    if args.command == "drain":
        dispatcher = Dispatcher(registry, queue, ctx)
        succeeded, failed = dispatcher.drain_once()
        print(f"drained: {len(succeeded)} executed, {len(failed)} failed")
        return 0 if not failed else 1

    if args.command == "queue-ls":
        status = ProposalStatus(args.status) if args.status else None
        for p in queue.list(status=status, topic=args.topic):
            print(
                f"{p.id}  [{p.status.value:>8}]  {p.topic:<12} "
                f"score={p.self_eval_score}  {p.title}"
            )
        return 0

    if args.command == "undo":
        dispatcher = Dispatcher(registry, queue, ctx)
        log = dispatcher.undo(args.proposal_id)
        for e in log.entries:
            print(f"  [{e.status}] {e.type}" + (f"  ({e.error})" if e.error else ""))
        return 0

    if args.command == "dry-run":
        dispatcher = Dispatcher(registry, queue, ctx)
        log = dispatcher.execute(args.proposal_id, dry_run=True)
        for e in log.entries:
            print(f"  [{e.status}] {e.type}" + (f"  ({e.error})" if e.error else ""))
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
