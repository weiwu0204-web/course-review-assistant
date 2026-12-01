"""存储孤儿宽限期对账清理与队列只读健康巡检。"""

from sqlalchemy import and_, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.infrastructure.database import Database
from app.infrastructure.object_store import Objects, StoredObject
from migrations.v0001 import batches, jobs, revisions
from migrations.v0002 import knowledge_bases

MANAGED_PREFIXES: tuple[str, ...] = ("materials/", "results/", "knowledge/")
JOB_STATUSES: tuple[str, ...] = ("queued", "running", "done", "failed", "cancelled")


class MaintenanceError(RuntimeError):
    pass


def _ensure_ready(db: Database) -> None:
    # 先校验数据库结构就绪，防止误连未初始化空库把正常对象桶误判为孤儿删空。
    try:
        is_ready = db.ready()
    except SQLAlchemyError as exc:
        raise MaintenanceError("数据库尚未初始化或不可用，已拒绝执行运维巡检") from exc
    if not is_ready:
        raise MaintenanceError("数据库迁移版本不完整，已拒绝执行运维巡检")


def reconcile_objects(
    db: Database,
    objects: Objects,
    *,
    grace_seconds: int = 3600,
    limit: int = 200,
    delete: bool = False,
    now: int | None = None,
) -> dict:
    if grace_seconds < 0 or limit < 1:
        raise ValueError("grace_seconds must be >= 0 and limit >= 1")
    _ensure_ready(db)

    # 先列举对象存储快照，再读取数据库引用集：凡在列举完成前已提交入库的引用必定可见，
    # 而列举时刚落盘尚未提交事务的在途写入对象则由 grace_seconds 宽限期兜底保护。
    scanned: list[StoredObject] = []
    for prefix in MANAGED_PREFIXES:
        scanned.extend(objects.list_objects(prefix))
    scanned.sort(key=lambda item: item.key)

    with db.engine.connect() as conn:
        current_now = db.now(conn) if now is None else int(now)
        referenced: set[str] = set(conn.scalars(select(revisions.c.object_key)).all())
        referenced.update(conn.scalars(select(jobs.c.result_key).where(jobs.c.result_key.is_not(None))).all())
        referenced.update(conn.scalars(select(knowledge_bases.c.object_key)).all())

    referenced_count = 0
    skipped_recent = 0
    orphans: list[StoredObject] = []
    for item in scanned:
        if item.key in referenced:
            referenced_count += 1
        elif current_now - item.modified_at < grace_seconds:
            skipped_recent += 1
        else:
            orphans.append(item)

    selected = orphans[:limit]
    deleted_count = 0
    deleted_bytes = 0
    if delete:
        for item in selected:
            objects.remove(item.key)
            deleted_count += 1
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
        "keys": [item.key for item in selected],
        "deleted": deleted_count,
        "deleted_bytes": deleted_bytes,
    }


def inspect_jobs(
    db: Database,
    *,
    queued_stale_seconds: int = 600,
    limit: int = 50,
    now: int | None = None,
) -> dict:
    if queued_stale_seconds < 1 or limit < 1:
        raise ValueError("queued_stale_seconds and limit must be >= 1")
    _ensure_ready(db)

    # 纯只读连接，不加 FOR UPDATE 锁，避免与在线 Worker 争抢任务行锁；不查询课件名或课程标题防敏感信息外泄。
    with db.engine.connect() as conn:
        current_now = db.now(conn) if now is None else int(now)
        counts = {status: 0 for status in JOB_STATUSES}
        for status, count in conn.execute(select(jobs.c.status, func.count()).group_by(jobs.c.status)).all():
            counts[status] = int(count)

        failed_errors: dict[str, int] = {}
        for err, count in conn.execute(
            select(jobs.c.error, func.count()).where(jobs.c.status == "failed").group_by(jobs.c.error)
        ).all():
            failed_errors[err or "unknown"] = int(count)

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
