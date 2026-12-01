"""Initialize the service DB, provision preview accounts, or run storage/queue maintenance."""

import argparse
from getpass import getpass
import json
import os
import re
import sys

from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.infrastructure.maintenance import (
    MaintenanceError,
    ensure_db_ready,
    inspect_jobs,
    reconcile_objects,
    validate_inspect_params,
    validate_reconcile_params,
)
from app.infrastructure.object_store import ObjectStoreError
from app.infrastructure.service_config import ServiceSettings
from app.infrastructure.service_runtime import make_database, make_objects


class _AdminParserError(Exception):
    pass


class _AdminArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:
        # 退出码 2 专用于 inspect-jobs --fail-on-stalled 告警；不回显原始命令行值以防误传敏感串入日志。
        self.print_usage(sys.stderr)
        raise _AdminParserError("invalid CLI arguments")


def _build_parser() -> argparse.ArgumentParser:
    parser = _AdminArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="cmd", required=True, parser_class=_AdminArgumentParser)
    cmds.add_parser("migrate")
    user = cmds.add_parser("create-user")
    user.add_argument("username")

    rec = cmds.add_parser("reconcile-objects")
    rec.add_argument("--grace-seconds", type=int, default=3600)
    rec.add_argument("--limit", type=int, default=200)
    rec.add_argument("--delete", action="store_true")
    rec.add_argument("--allow-unreferenced-store", action="store_true")
    rec.add_argument("--json", action="store_true", dest="as_json")

    patrol = cmds.add_parser("inspect-jobs")
    patrol.add_argument("--queued-stale-seconds", type=int, default=600)
    patrol.add_argument("--limit", type=int, default=50)
    patrol.add_argument("--fail-on-stalled", action="store_true")
    patrol.add_argument("--json", action="store_true", dest="as_json")
    return parser


def _print_reconcile(report: dict) -> None:
    print(
        f"[{report['mode']}] scanned={report['scanned']} referenced={report['referenced']} "
        f"skipped_recent={report['skipped_recent']} orphans={report['orphan_candidates']} "
        f"orphan_bytes={report['orphan_bytes']} deleted={report['deleted']} "
        f"deleted_bytes={report['deleted_bytes']} truncated={report['truncated']}"
    )
    for key in report["keys"]:
        print(f"key={key}")


def _print_inspect(report: dict) -> None:
    c = report["status_counts"]
    print(
        f"stalled={report['stalled']} queued={c['queued']} running={c['running']} "
        f"done={c['done']} failed={c['failed']} cancelled={c['cancelled']} "
        f"expired_running={report['expired_running_count']} stale_queued={report['stale_queued_count']}"
    )
    if report["failed_errors"]:
        summary = ",".join(f"{k}:{v}" for k, v in report["failed_errors"].items())
        print(f"failed_errors={summary}")
    for item in report["expired_running"]:
        print(
            f"expired_running job={item['job_id']} batch={item['batch_id']} "
            f"pos={item['position']} claims={item['claims']} overdue={item['overdue_seconds']}s"
        )
    for item in report["stale_queued"]:
        print(
            f"stale_queued job={item['job_id']} batch={item['batch_id']} "
            f"pos={item['position']} claims={item['claims']} queued={item['queued_seconds']}s"
        )


def run(argv: list[str] | None = None) -> int:
    try:
        args = _build_parser().parse_args(argv)
    except _AdminParserError:
        print("Error: 命令行参数无效", file=sys.stderr)
        return 1
    except SystemExit as exc:
        return 0 if exc.code in (None, 0) else 1

    db = None
    try:
        if args.cmd == "reconcile-objects":
            validate_reconcile_params(
                grace_seconds=args.grace_seconds, limit=args.limit, delete=args.delete,
            )
        elif args.cmd == "inspect-jobs":
            validate_inspect_params(
                queued_stale_seconds=args.queued_stale_seconds, limit=args.limit,
            )

        settings = ServiceSettings()
        db = make_database(settings)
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
            # 先确认参数与数据库就绪再实例化存储后端，避免在异常时创建本地目录或访问错误桶。
            ensure_db_ready(db)
            report = reconcile_objects(
                db,
                make_objects(settings),
                grace_seconds=args.grace_seconds,
                limit=args.limit,
                delete=args.delete,
                allow_unreferenced_store=args.allow_unreferenced_store,
            )
            if args.as_json:
                print(json.dumps(report, ensure_ascii=False))
            else:
                _print_reconcile(report)
            return 0

        report = inspect_jobs(db, queued_stale_seconds=args.queued_stale_seconds, limit=args.limit)
        if args.as_json:
            print(json.dumps(report, ensure_ascii=False))
        else:
            _print_inspect(report)
        return 2 if (args.fail_on_stalled and report["stalled"]) else 0
    except MaintenanceError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except (ObjectStoreError, BotoCoreError, ClientError):
        print("Error: 对象存储暂不可用或响应异常", file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print("Error: 数据库查询失败或连接不可用", file=sys.stderr)
        return 1
    except (ValidationError, ValueError):
        print("Error: 服务配置或参数超出合法范围", file=sys.stderr)
        return 1
    finally:
        if db is not None:
            db.close()


def main() -> None:
    code = run()
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    main()
