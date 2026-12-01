"""存储孤儿宽限期对账清理与队列只读健康巡检。"""

from contextlib import contextmanager
import time

from sqlalchemy import LargeBinary, and_, cast, func, inspect, select
from sqlalchemy.exc import SQLAlchemyError

from app.infrastructure.database import Database
from app.infrastructure.object_store import Objects, StoredObject
from migrations.v0001 import batches, jobs, revisions
from migrations.v0002 import knowledge_bases

MANAGED_PREFIXES: tuple[str, ...] = ("materials/", "results/", "knowledge/")
JOB_STATUSES: tuple[str, ...] = ("queued", "running", "done", "failed", "cancelled")
KNOWN_JOB_ERRORS: frozenset[str] = frozenset({"lease_exhausted", "generation_failed", "missing_api_key"})
MIN_DELETE_GRACE_SECONDS = 60
MAX_LIMIT = 10_000
MAX_SECONDS = 365 * 86_400
REQUIRED_TABLES: frozenset[str] = frozenset({
    revisions.name, jobs.name, batches.name, knowledge_bases.name,
})


class MaintenanceError(RuntimeError):
    pass


def validate_reconcile_params(*, grace_seconds: int, limit: int, delete: bool) -> None:
    if not (0 <= grace_seconds <= MAX_SECONDS) or not (1 <= limit <= MAX_LIMIT):
        raise ValueError("grace_seconds or limit out of allowed bounds")
    if delete and grace_seconds < MIN_DELETE_GRACE_SECONDS:
        raise MaintenanceError(f"启用物理删除时宽限期不得小于 {MIN_DELETE_GRACE_SECONDS} 秒")


def validate_inspect_params(*, queued_stale_seconds: int, limit: int) -> None:
    if not (1 <= queued_stale_seconds <= MAX_SECONDS) or not (1 <= limit <= MAX_LIMIT):
        raise ValueError("queued_stale_seconds or limit out of allowed bounds")


def ensure_db_ready(db: Database) -> None:
    # 先校验迁移版本与核心业务表齐全，防止误连未初始化或残缺库误删正常对象。
    try:
        if not db.ready():
            raise MaintenanceError("数据库迁移版本不完整，已拒绝执行运维巡检")
        with db.engine.connect() as conn:
            existing = set(inspect(conn).get_table_names())
        if not REQUIRED_TABLES <= existing:
            raise MaintenanceError("数据库缺少必需业务表，已拒绝执行运维巡检")
    except SQLAlchemyError as exc:
        raise MaintenanceError("数据库尚未初始化或不可用，已拒绝执行运维巡检") from exc


@contextmanager
def _readonly_snapshot(db: Database):
    # 使用单事务级（非 SESSION 级）一致性只读快照，不污染连接池会话隔离级别，且不阻塞 Worker 领任务。
    with db.engine.connect() as conn:
        if db.sqlite:
            conn.exec_driver_sql("BEGIN DEFERRED")
        else:
            conn.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            conn.exec_driver_sql("START TRANSACTION READ ONLY")
        try:
            yield conn
        finally:
            conn.rollback()


def _query_referenced_subset(db: Database, candidate_keys: list[str]) -> set[str]:
    if not candidate_keys:
        return set()
    with db.engine.connect() as conn:
        found: set[str] = set(
            conn.scalars(select(revisions.c.object_key).where(revisions.c.object_key.in_(candidate_keys))).all()
        )
        found.update(
            conn.scalars(select(jobs.c.result_key).where(jobs.c.result_key.in_(candidate_keys))).all()
        )
        found.update(
            conn.scalars(
                select(knowledge_bases.c.object_key).where(knowledge_bases.c.object_key.in_(candidate_keys))
            ).all()
        )
    return found


def reconcile_objects(
    db: Database,
    objects: Objects,
    *,
    grace_seconds: int = 3600,
    limit: int = 200,
    delete: bool = False,
    allow_unreferenced_store: bool = False,
    now: int | None = None,
) -> dict:
    validate_reconcile_params(grace_seconds=grace_seconds, limit=limit, delete=delete)
    ensure_db_ready(db)

    # 先列举对象存储快照，再读取数据库引用集；整数秒差使用 <= grace_seconds 补偿亚秒截断，避免提前 0.9s 判定到期。
    scanned: list[StoredObject] = []
    for prefix in MANAGED_PREFIXES:
        scanned.extend(objects.list_objects(prefix))

    with _readonly_snapshot(db) as conn:
        db_now = db.now(conn)
        current_now = min(db_now, int(time.time())) if now is None else int(now)
        referenced: set[str] = set(conn.scalars(select(revisions.c.object_key)).all())
        referenced.update(conn.scalars(select(jobs.c.result_key).where(jobs.c.result_key.is_not(None))).all())
        referenced.update(conn.scalars(select(knowledge_bases.c.object_key)).all())

    referenced_count = 0
    skipped_recent = 0
    orphans: list[StoredObject] = []
    for item in scanned:
        if item.key in referenced:
            referenced_count += 1
        elif current_now - item.modified_at <= grace_seconds:
            skipped_recent += 1
        else:
            orphans.append(item)

    if delete and orphans and referenced_count == 0 and not allow_unreferenced_store:
        raise MaintenanceError(
            "当前数据库与对象存储无任何匹配引用，疑似连错空库或异库，已拦截删除（如确需清理请传 --allow-unreferenced-store）"
        )

    orphans.sort(key=lambda item: item.key)
    selected = orphans[:limit]
    deleted_keys: list[str] = []
    deleted_bytes = 0
    if delete and selected:
        late_referenced = _query_referenced_subset(db, [item.key for item in selected])
        if late_referenced:
            referenced_count += len(late_referenced)
            orphans = [item for item in orphans if item.key not in late_referenced]
            selected = [item for item in selected if item.key not in late_referenced]
        for item in selected:
            objects.remove(item.key)
            deleted_keys.append(item.key)
            deleted_bytes += item.size

    return {
        "mode": "delete" if delete else "dry_run",
        "now": current_now,
        "grace_seconds": grace_seconds,
        "limit": limit,
        "scanned": len(scanned),
        "referenced": referenced_count,
        "skipped_recent": skipped_recent,
        "orphan_candidates": len(orphans),
        "orphan_bytes": sum(item.size for item in orphans),
        "truncated": len(orphans) > limit,
        "keys": deleted_keys if delete else [item.key for item in selected],
        "deleted": len(deleted_keys),
        "deleted_bytes": deleted_bytes,
    }


def inspect_jobs(
    db: Database,
    *,
    queued_stale_seconds: int = 600,
    limit: int = 50,
    now: int | None = None,
) -> dict:
    validate_inspect_params(queued_stale_seconds=queued_stale_seconds, limit=limit)
    ensure_db_ready(db)

    with _readonly_snapshot(db) as conn:
        current_now = db.now(conn) if now is None else int(now)
        counts = {status: 0 for status in JOB_STATUSES}
        for status, count in conn.execute(select(jobs.c.status, func.count()).group_by(jobs.c.status)).all():
            if status in counts:
                counts[status] = int(count)

        # 按字节级表达式分组，防止 MySQL 大小写不敏感排序规则把非法大写字符串合并进合法错误码。
        raw_err_col = cast(jobs.c.error, LargeBinary)
        failed_errors: dict[str, int] = {}
        for raw_err, count in conn.execute(
            select(raw_err_col, func.count()).where(jobs.c.status == "failed").group_by(raw_err_col)
        ).all():
            if isinstance(raw_err, (bytes, bytearray)):
                decoded = raw_err.decode("utf-8", errors="replace")
            elif isinstance(raw_err, str):
                decoded = raw_err
            else:
                decoded = ""
            bucket = decoded if decoded in KNOWN_JOB_ERRORS else "unknown"
            failed_errors[bucket] = failed_errors.get(bucket, 0) + int(count)

        expired_cond = and_(
            jobs.c.status == "running",
            jobs.c.lease_until.is_not(None),
            jobs.c.lease_until <= current_now,
        )
        expired_count = int(conn.scalar(select(func.count()).select_from(jobs).where(expired_cond)) or 0)
        expired_rows = conn.execute(
            select(
                jobs.c.id, jobs.c.batch_id, jobs.c.position,
                jobs.c.claims, jobs.c.attempts, jobs.c.lease_until,
            )
            .where(expired_cond)
            .order_by(jobs.c.lease_until.asc(), jobs.c.id.asc())
            .limit(limit)
        ).mappings().all()

        stale_cutoff = current_now - queued_stale_seconds
        stale_cond = and_(jobs.c.status == "queued", batches.c.created_at <= stale_cutoff)
        stale_count = int(
            conn.scalar(
                select(func.count()).select_from(jobs.join(batches, jobs.c.batch_id == batches.c.id)).where(stale_cond)
            ) or 0
        )
        stale_rows = conn.execute(
            select(
                jobs.c.id, jobs.c.batch_id, jobs.c.position,
                jobs.c.claims, jobs.c.attempts, batches.c.created_at,
            )
            .select_from(jobs.join(batches, jobs.c.batch_id == batches.c.id))
            .where(stale_cond)
            .order_by(batches.c.created_at.asc(), jobs.c.position.asc(), jobs.c.id.asc())
            .limit(limit)
        ).mappings().all()

    expired_items = [
        {
            "job_id": row["id"],
            "batch_id": row["batch_id"],
            "position": row["position"],
            "claims": row["claims"],
            "attempts": row["attempts"],
            "lease_until": int(row["lease_until"]),
            "overdue_seconds": current_now - int(row["lease_until"]),
        }
        for row in expired_rows
    ]
    stale_items = [
        {
            "job_id": row["id"],
            "batch_id": row["batch_id"],
            "position": row["position"],
            "claims": row["claims"],
            "attempts": row["attempts"],
            "created_at": int(row["created_at"]),
            "queued_seconds": current_now - int(row["created_at"]),
        }
        for row in stale_rows
    ]
    return {
        "now": current_now,
        "queued_stale_seconds": queued_stale_seconds,
        "stalled": expired_count > 0 or stale_count > 0,
        "status_counts": counts,
        "failed_errors": dict(sorted(failed_errors.items())),
        "expired_running_count": expired_count,
        "stale_queued_count": stale_count,
        "expired_running": expired_items,
        "stale_queued": stale_items,
    }
