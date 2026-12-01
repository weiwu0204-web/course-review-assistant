"""Initialize the service DB, provision preview accounts, or run storage/queue maintenance."""

import argparse
from getpass import getpass
import json
import os
import re
import sys

from sqlalchemy.exc import IntegrityError

from app.infrastructure.maintenance import MaintenanceError, inspect_jobs, reconcile_objects
from app.infrastructure.object_store import ObjectStoreError
from app.infrastructure.service_config import ServiceSettings
from app.infrastructure.service_runtime import make_database, make_objects


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="cmd", required=True)
    cmds.add_parser("migrate")
    user = cmds.add_parser("create-user")
    user.add_argument("username")

    rec = cmds.add_parser("reconcile-objects")
    rec.add_argument("--grace-seconds", type=int, default=3600)
    rec.add_argument("--limit", type=int, default=200)
    rec.add_argument("--delete", action="store_true")
    rec.add_argument("--json", action="store_true", dest="as_json")

    patrol = cmds.add_parser("inspect-jobs")
    patrol.add_argument("--queued-stale-seconds", type=int, default=600)
    patrol.add_argument("--limit", type=int, default=50)
    patrol.add_argument("--fail-on-stalled", action="store_true")
    patrol.add_argument("--json", action="store_true", dest="as_json")
    return parser


def run(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = ServiceSettings()
    db = make_database(settings)
    try:
        if args.cmd == "migrate":
            db.initialize()
            print("Service schema ready.")
            return 0
        if args.cmd == "create-user":
            if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", args.username):
                raise SystemExit("Invalid username")
            password = os.environ.get("PPT_SERVICE_NEW_PASSWORD") or getpass("Password: ")
            if not 12 <= len(password) <= 256:
                raise SystemExit("Password length must be 12–256")
            try:
                db.create_user(args.username, password)
            except IntegrityError:
                raise SystemExit("Account already exists.") from None
            print("Account created.")
            return 0
        if args.cmd == "reconcile-objects":
            report = reconcile_objects(
                db,
                make_objects(settings),
                grace_seconds=args.grace_seconds,
                limit=args.limit,
                delete=args.delete,
            )
            if args.as_json:
                print(json.dumps(report, ensure_ascii=False))
            else:
                print(
                    f"[{report['mode']}] scanned={report['scanned']} referenced={report['referenced']} "
                    f"skipped_recent={report['skipped_recent']} orphans={report['orphan_candidates']} "
                    f"deleted={report['deleted']} truncated={report['truncated']}"
                )
            return 0

        report = inspect_jobs(db, queued_stale_seconds=args.queued_stale_seconds, limit=args.limit)
        if args.as_json:
            print(json.dumps(report, ensure_ascii=False))
        else:
            c = report["status_counts"]
            print(
                f"stalled={report['stalled']} queued={c['queued']} running={c['running']} "
                f"done={c['done']} failed={c['failed']} cancelled={c['cancelled']} "
                f"expired_running={report['expired_running_count']} stale_queued={report['stale_queued_count']}"
            )
        return 2 if (args.fail_on_stalled and report["stalled"]) else 0
    except (MaintenanceError, ObjectStoreError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    finally:
        db.close()


def main() -> None:
    code = run()
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    main()
