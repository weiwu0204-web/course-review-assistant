from datetime import datetime, timezone
from io import BytesIO
import json
import os
import subprocess
import time

from pptx import Presentation
import pytest
from sqlalchemy import insert, update

from app.courses.service import ReviewService
from app.generation.queue import JobQueue
from app.infrastructure import object_store
from app.infrastructure.database import Database
from app.infrastructure.object_store import LocalObjects, ObjectStoreError, S3Objects
from app.study.service import StudyService
from app.worker.generator import Generated
from app.worker.runner import Worker
from migrations.v0001 import batches, jobs, metadata as v1_metadata, schema_revisions
import scripts.service_admin as service_admin


def _make_pptx(title: str) -> bytes:
    buf = BytesIO()
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[0]).shapes.title.text = title
    prs.save(buf)
    return buf.getvalue()


class _FakePaginatedS3Client:
    def __init__(self, pages: list[list[dict]]):
        self.pages = pages
        self.calls: list[dict] = []

    def list_objects_v2(self, **kwargs):
        self.calls.append(kwargs)
        idx = int(kwargs.get("ContinuationToken", "0"))
        items = self.pages[idx]
        has_more = idx + 1 < len(self.pages)
        resp = {"Contents": items, "IsTruncated": has_more}
        if has_more:
            resp["NextContinuationToken"] = str(idx + 1)
        return resp


def test_local_and_paginated_s3_list_objects_consistently(tmp_path):
    """AC-4: LocalObjects 与 S3Objects（含 ContinuationToken 分页）返回一致的对象元数据列表。"""
    assert hasattr(object_store, "StoredObject")
    store = LocalObjects(tmp_path / "objects")
    store.put("materials/m1/r1", BytesIO(b"alpha"), 5)
    store.put("results/j1/t1", BytesIO(b"bravo-data"), 10)
    store.put("knowledge/k1", BytesIO(b"charlie"), 7)

    os.utime(store.root / "materials/m1/r1", (1700000100, 1700000100))
    os.utime(store.root / "results/j1/t1", (1700000200, 1700000200))
    os.utime(store.root / "knowledge/k1", (1700000300, 1700000300))

    mat_items = store.list_objects("materials/")
    assert [(x.key, x.size, x.modified_at) for x in mat_items] == [
        ("materials/m1/r1", 5, 1700000100),
    ]
    assert [x.key for x in store.list_objects("materials/m")] == ["materials/m1/r1"]
    bad_case = store.root / "knowledge" / "BadCase"
    bad_case.mkdir(parents=True, exist_ok=True)
    (bad_case / "item1").write_bytes(b"ignore")
    try:
        assert [x.key for x in store.list_objects("knowledge/")] == ["knowledge/k1"]
        assert [x.key for x in store.list_objects("knowledge/b")] == []
    finally:
        (bad_case / "item1").unlink(missing_ok=True)
        bad_case.rmdir()
    all_local = store.list_objects()
    assert [x.key for x in all_local] == [
        "knowledge/k1",
        "materials/m1/r1",
        "results/j1/t1",
    ]

    if os.name == "nt":
        alias_dir = store.root / "materials" / "alias"
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(alias_dir), str(store.root / "results")],
            check=True, capture_output=True,
        )
        try:
            with pytest.raises(ObjectStoreError):
                store.list_objects("materials/")
            with pytest.raises(ObjectStoreError):
                store.remove("materials/alias/j1/t1")
            assert (store.root / "results/j1/t1").is_file()
        finally:
            os.rmdir(alias_dir)

    fake_client = _FakePaginatedS3Client([
        [
            {
                "Key": "materials/m2/r2",
                "Size": 12,
                "LastModified": datetime.fromtimestamp(1700000500, tz=timezone.utc),
            },
        ],
        [
            {
                "Key": "materials/m1/r1",
                "Size": 5,
                "LastModified": datetime.fromtimestamp(1700000100, tz=timezone.utc).replace(tzinfo=None),
            },
        ],
    ])
    s3_store = S3Objects(fake_client, "ppt-reviews")
    s3_items = s3_store.list_objects("materials/m")
    assert [(x.key, x.size, x.modified_at) for x in s3_items] == [
        ("materials/m1/r1", 5, 1700000100),
        ("materials/m2/r2", 12, 1700000500),
    ]
    assert len(fake_client.calls) == 2
    assert fake_client.calls[0]["Prefix"] == "materials/m"
    assert fake_client.calls[1]["ContinuationToken"] == "1"

    class _BrokenTokenS3Client:
        def list_objects_v2(self, **_):
            return {"Contents": [], "IsTruncated": True}

    with pytest.raises(ObjectStoreError):
        S3Objects(_BrokenTokenS3Client(), "ppt-reviews").list_objects("materials/")


def test_reconcile_protects_referenced_and_recent_deletes_old_orphans_with_limit(
    tmp_path, monkeypatch, capsys
):
    """AC-1 & AC-2: 保护三表已引用历史版本与宽限期内在途对象，默认 Dry-run，显式 --delete 按 --limit 删除。"""
    from app.infrastructure.maintenance import reconcile_objects

    db_url = f"sqlite:///{(tmp_path / 'state.db').as_posix()}"
    db = Database(db_url)
    db.initialize()
    store = LocalObjects(tmp_path / "objects")
    review = ReviewService(db, store)
    study = StudyService(review)

    try:
        owner = db.create_user("alice", "alice-test-password")
        course_id = review.create_course(owner, "计算机网络")["id"]
        pptx_v1 = _make_pptx("第一章 v1")
        pptx_v2 = _make_pptx("第一章 v2")
        mat = review.publish(
            owner, course_id, material=None, kind="courseware", base=0,
            filename="ch1.pptx", source=BytesIO(pptx_v1), size=len(pptx_v1),
        )
        review.publish(
            owner, course_id, material=mat["id"], kind=None, base=1,
            filename="ch1.pptx", source=BytesIO(pptx_v2), size=len(pptx_v2),
        )
        kb = study.create(owner, course_id, [mat["id"]])
        batch = review.submit(owner, course_id, "idem-1", [mat["id"]], None, {
            "exam_mode": "direct", "template": "复习指南", "style": "详细", "use_vision": False,
        })
        worker = Worker(JobQueue(db), store, lambda src, exam, opts, wd: Generated("# 第一章复习\n正文", 1))
        assert worker.run_one() is True

        now = int(time.time())
        for p in store.root.rglob("*"):
            if p.is_file():
                os.utime(p, (now - 86400, now - 86400))

        old_orphans = [
            ("knowledge/orphan01", b"stale-kb"),
            ("materials/orphan02/rev01", b"stale-ppt"),
            ("results/orphan03/tok01", b"stale-md"),
        ]
        for key, payload in old_orphans:
            store.put(key, BytesIO(payload), len(payload))
            os.utime(store.root / key, (now - 7200, now - 7200))

        recent_key = "materials/inflight01/rev02"
        store.put(recent_key, BytesIO(b"uploading-now"), 13)
        os.utime(store.root / recent_key, (now - 3600, now - 3600))
        monkeypatch.setattr(Database, "now", lambda self, conn: now)

        dry = reconcile_objects(db, store, grace_seconds=3600, limit=2, delete=False, now=now)
        assert dry["mode"] == "dry_run"
        assert dry["scanned"] == 8
        assert dry["referenced"] == 4
        assert dry["skipped_recent"] == 1
        assert dry["orphan_candidates"] == 3
        assert dry["truncated"] is True
        assert dry["deleted"] == 0
        assert len(dry["keys"]) == 2
        assert all((store.root / k).is_file() for k, _ in old_orphans)

        monkeypatch.setenv("PPT_SERVICE_DATABASE_URL", db_url)
        monkeypatch.setenv("PPT_SERVICE_OBJECT_BACKEND", "local")
        monkeypatch.setenv("PPT_SERVICE_LOCAL_OBJECTS", str(store.root))

        assert service_admin.run(["reconcile-objects", "--grace-seconds", "0", "--delete"]) == 1
        assert service_admin.run(["reconcile-objects", "--limit", "abc"]) == 1

        capsys.readouterr()
        assert service_admin.run(["reconcile-objects", "--grace-seconds", "3600"]) == 0
        assert "orphan_bytes=" in capsys.readouterr().out

        rc1 = service_admin.run([
            "reconcile-objects", "--grace-seconds", "3600", "--limit", "2", "--delete", "--json",
        ])
        assert rc1 == 0
        out1 = json.loads(capsys.readouterr().out)
        assert out1["mode"] == "delete"
        assert out1["deleted"] == 2
        assert out1["truncated"] is True

        rc2 = service_admin.run([
            "reconcile-objects", "--grace-seconds", "3600", "--limit", "2", "--delete", "--json",
        ])
        assert rc2 == 0
        out2 = json.loads(capsys.readouterr().out)
        assert out2["deleted"] == 1
        assert out2["truncated"] is False

        assert all(not (store.root / k).exists() for k, _ in old_orphans)
        assert (store.root / recent_key).is_file()
        v1_row = review.revision(owner, course_id, mat["id"], 1)
        with store.open(v1_row["object_key"]) as src:
            assert src.read() == pptx_v1
        assert "# 第一章复习" in review.download(owner, batch["id"])
        assert study.load(owner, kb["id"]).n_pages == 1
    finally:
        db.close()


def test_reconcile_rejects_uninitialized_db_and_ignores_unmanaged_prefixes(tmp_path, monkeypatch):
    """AC-3: 未初始化或迁移不全的数据库触发熔断报错（0 删除），非受管前缀文件不被扫描或删除。"""
    from app.infrastructure.maintenance import MaintenanceError, reconcile_objects

    store = LocalObjects(tmp_path / "objects")
    store.put("materials/m1/r1", BytesIO(b"important-courseware"), 20)
    old_ts = int(time.time()) - 86400
    os.utime(store.root / "materials/m1/r1", (old_ts, old_ts))

    empty_url = f"sqlite:///{(tmp_path / 'empty.db').as_posix()}"
    empty_db = Database(empty_url)
    try:
        with pytest.raises(MaintenanceError):
            reconcile_objects(empty_db, store, grace_seconds=60, delete=True)
        assert (store.root / "materials/m1/r1").is_file()

        monkeypatch.setenv("PPT_SERVICE_DATABASE_URL", empty_url)
        monkeypatch.setenv("PPT_SERVICE_OBJECT_BACKEND", "local")
        monkeypatch.setenv("PPT_SERVICE_LOCAL_OBJECTS", str(store.root))
        assert service_admin.run(["reconcile-objects", "--delete"]) == 1
        assert (store.root / "materials/m1/r1").is_file()
    finally:
        empty_db.close()

    partial_url = f"sqlite:///{(tmp_path / 'partial.db').as_posix()}"
    partial_db = Database(partial_url)
    try:
        with partial_db.engine.begin() as conn:
            v1_metadata.create_all(conn)
            conn.execute(insert(schema_revisions).values(version=1))
        with pytest.raises(MaintenanceError):
            reconcile_objects(partial_db, store, grace_seconds=60, delete=True)
        assert (store.root / "materials/m1/r1").is_file()
    finally:
        partial_db.close()

    ready_url = f"sqlite:///{(tmp_path / 'ready.db').as_posix()}"
    ready_db = Database(ready_url)
    ready_db.initialize()
    try:
        unmanaged = store.root / "backups" / "snapshot01"
        unmanaged.parent.mkdir(parents=True, exist_ok=True)
        unmanaged.write_bytes(b"keep-me")
        os.utime(unmanaged, (old_ts, old_ts))

        # 已完成迁移但与当前桶零引用匹配的异库/新空库，默认必须拒绝物理删除以防配错库误删整桶
        with pytest.raises(MaintenanceError):
            reconcile_objects(ready_db, store, grace_seconds=60, delete=True)
        assert (store.root / "materials/m1/r1").is_file()
        monkeypatch.setenv("PPT_SERVICE_DATABASE_URL", ready_url)
        assert service_admin.run(["reconcile-objects", "--delete", "--allow"]) == 1
        assert (store.root / "materials/m1/r1").is_file()

        res = reconcile_objects(
            ready_db, store, grace_seconds=60, delete=True, allow_unreferenced_store=True,
        )
        assert res["deleted"] == 1
        assert not (store.root / "materials/m1/r1").exists()
        assert unmanaged.is_file()
    finally:
        ready_db.close()


def test_inspect_jobs_reports_stalled_and_cli_exit_codes_without_leaking_content(
    tmp_path, monkeypatch, capsys
):
    """AC-5: 只读统计状态分布、错误码聚合、过期 running 与滞留 queued 任务，支持 --fail-on-stalled 且不泄露用户内容。"""
    from app.infrastructure.maintenance import inspect_jobs

    db_url = f"sqlite:///{(tmp_path / 'jobs.db').as_posix()}"
    db = Database(db_url)
    db.initialize()
    store = LocalObjects(tmp_path / "objects")
    review = ReviewService(db, store)

    secret_course = "绝密课程_DO_NOT_LEAK"
    secret_file = "绝密讲义_SECRET.pptx"
    try:
        owner = db.create_user("alice", "alice-test-password")
        course_id = review.create_course(owner, secret_course)["id"]
        raw_pptx = _make_pptx("内部敏感正文_NEVER_PRINT")
        mat = review.publish(
            owner, course_id, material=None, kind="courseware", base=0,
            filename=secret_file, source=BytesIO(raw_pptx), size=len(raw_pptx),
        )
        b_old = review.submit(owner, course_id, "b-old", [mat["id"]], None, {
            "exam_mode": "direct", "template": "复习指南", "style": "详细", "use_vision": False,
        })
        b_fresh = review.submit(owner, course_id, "b-fresh", [mat["id"]], None, {
            "exam_mode": "direct", "template": "重点总结", "style": "精简", "use_vision": False,
        })

        now = int(time.time())
        stale_queued_id = b_old["jobs"][0]["id"]
        fresh_queued_id = b_fresh["jobs"][0]["id"]
        with db.engine.begin() as conn:
            conn.execute(update(batches).where(batches.c.id == b_old["id"]).values(created_at=now - 900))
            conn.execute(update(batches).where(batches.c.id == b_fresh["id"]).values(created_at=now - 20))
            rev_id = conn.execute(
                jobs.select().where(jobs.c.id == stale_queued_id)
            ).mappings().one()["revision_id"]
            conn.execute(insert(jobs), [
                {
                    "id": "job_done_01".ljust(32, "0"),
                    "batch_id": b_old["id"], "position": 2, "revision_id": rev_id,
                    "status": "done", "attempts": 1, "claims": 1,
                    "lease_token": None, "lease_until": None, "error": None,
                },
                {
                    "id": "job_fail_lease".ljust(32, "0"),
                    "batch_id": b_old["id"], "position": 3, "revision_id": rev_id,
                    "status": "failed", "attempts": 3, "claims": 3,
                    "lease_token": None, "lease_until": None, "error": "lease_exhausted",
                },
                {
                    "id": "job_fail_key".ljust(32, "0"),
                    "batch_id": b_old["id"], "position": 4, "revision_id": rev_id,
                    "status": "failed", "attempts": 1, "claims": 1,
                    "lease_token": None, "lease_until": None, "error": "missing_api_key",
                },
                {
                    "id": "job_run_active".ljust(32, "0"),
                    "batch_id": b_old["id"], "position": 5, "revision_id": rev_id,
                    "status": "running", "attempts": 1, "claims": 1,
                    "lease_token": "tok_ok", "lease_until": now + 45, "error": None,
                },
                {
                    "id": "job_run_expired".ljust(32, "0"),
                    "batch_id": b_old["id"], "position": 6, "revision_id": rev_id,
                    "status": "running", "attempts": 2, "claims": 2,
                    "lease_token": "tok_dead", "lease_until": now - 150, "error": None,
                },
                {
                    "id": "job_fail_null".ljust(32, "0"),
                    "batch_id": b_old["id"], "position": 7, "revision_id": rev_id,
                    "status": "failed", "attempts": 1, "claims": 1,
                    "lease_token": None, "lease_until": None, "error": None,
                },
                {
                    "id": "job_fail_empty".ljust(32, "0"),
                    "batch_id": b_old["id"], "position": 8, "revision_id": rev_id,
                    "status": "failed", "attempts": 1, "claims": 1,
                    "lease_token": None, "lease_until": None, "error": "",
                },
                {
                    "id": "job_fail_raw".ljust(32, "0"),
                    "batch_id": b_old["id"], "position": 9, "revision_id": rev_id,
                    "status": "failed", "attempts": 1, "claims": 1,
                    "lease_token": None, "lease_until": None, "error": f"secret:{secret_file}",
                },
            ])

        report = inspect_jobs(db, queued_stale_seconds=600, now=now)
        assert report["stalled"] is True
        assert report["status_counts"] == {
            "queued": 2, "running": 2, "done": 1, "failed": 5, "cancelled": 0,
        }
        assert report["failed_errors"] == {
            "lease_exhausted": 1, "missing_api_key": 1, "unknown": 3,
        }
        assert report["expired_running_count"] == 1
        assert report["expired_running"][0]["job_id"] == "job_run_expired".ljust(32, "0")
        assert report["expired_running"][0]["overdue_seconds"] == 150
        assert report["stale_queued_count"] == 1
        assert report["stale_queued"][0]["job_id"] == stale_queued_id
        assert fresh_queued_id not in {x["job_id"] for x in report["stale_queued"]}

        monkeypatch.setenv("PPT_SERVICE_DATABASE_URL", db_url)
        monkeypatch.setenv("PPT_SERVICE_OBJECT_BACKEND", "local")
        monkeypatch.setenv("PPT_SERVICE_LOCAL_OBJECTS", str(store.root))
        monkeypatch.setattr(Database, "now", lambda self, conn: now)

        capsys.readouterr()
        assert service_admin.run(["inspect-jobs", "--limit", "SECRET_BAD_ARG"]) == 1
        assert "SECRET_BAD_ARG" not in capsys.readouterr().err
        assert service_admin.run(["inspect-jobs", "--limit", "0"]) == 1

        capsys.readouterr()
        assert service_admin.run(["inspect-jobs", "--queued-stale-seconds", "600", "--json"]) == 0
        raw_json = capsys.readouterr().out
        assert secret_course not in raw_json
        assert secret_file not in raw_json
        assert "内部敏感正文" not in raw_json

        assert service_admin.run(["inspect-jobs", "--queued-stale-seconds", "600", "--fail-on-stalled"]) == 2
        text_out = capsys.readouterr().out
        assert "lease_exhausted" in text_out
        assert "job_run_expired".ljust(32, "0") in text_out
        assert "overdue=150s" in text_out
        assert secret_course not in text_out
        assert secret_file not in text_out

        with db.engine.begin() as conn:
            conn.execute(update(jobs).where(jobs.c.status.in_(("queued", "running"))).values(
                status="cancelled", lease_token=None, lease_until=None,
            ))
        assert service_admin.run(["inspect-jobs", "--queued-stale-seconds", "600", "--fail-on-stalled"]) == 0
    finally:
        db.close()
