"""008 课程工作台界面重组与按课程任务查询（AC-1 ~ AC-5）测试。"""

from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import insert, update

from app.api.service_routes import create_service_app
from app.courses.service import ReviewService
from app.infrastructure.database import Database
from app.infrastructure.object_store import LocalObjects
from migrations.v0001 import batches, jobs


def _setup(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = Database(f"sqlite:///{(tmp_path / 'state.db').as_posix()}")
    db.initialize()
    alice_id = db.create_user("alice", "alice-test-password")
    db.create_user("bob", "bob-test-password")
    service = ReviewService(db, LocalObjects(tmp_path / "objects"))
    app = create_service_app(service)
    return app, db, service, alice_id


def _login(client, username):
    res = client.post("/api/v1/sessions", json={
        "username": username, "password": f"{username}-test-password",
    })
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['token']}"}


def _create_course(client, headers, title):
    res = client.post("/api/v1/courses", headers=headers, json={"title": title})
    assert res.status_code == 201
    return res.json()["id"]


def _upload(client, headers, course, name):
    res = client.post(
        f"/api/v1/courses/{course}/materials",
        headers=headers,
        data={"base_revision": 0, "kind": "courseware"},
        files={"file": (name, b"fake-pptx-bytes")},
    )
    assert res.status_code == 201
    return res.json()["id"]


def test_course_batches_not_crowded_out_by_other_courses_and_aggregates_status(tmp_path):
    app, db, service, alice_id = _setup(tmp_path / "crowd")
    try:
        with TestClient(app) as client:
            headers = _login(client, "alice")
            old_course = _create_course(client, headers, "操作系统")
            busy_course = _create_course(client, headers, "计算机网络")
            m1 = _upload(client, headers, old_course, "ch1.pptx")
            m2 = _upload(client, headers, old_course, "ch2.pptx")
            mb = _upload(client, headers, busy_course, "net.pptx")

            # 在旧课程中创建 2 个批次
            b1 = client.post(
                f"/api/v1/courses/{old_course}/batches",
                headers={**headers, "Idempotency-Key": "old-1"},
                json={"materials": [m1]},
            ).json()["id"]
            b2 = client.post(
                f"/api/v1/courses/{old_course}/batches",
                headers={**headers, "Idempotency-Key": "old-2"},
                json={"materials": [m1, m2]},
            ).json()["id"]

            # 设置 b1=done, b2=partial (1 done + 1 failed)
            with db.engine.begin() as conn:
                conn.execute(update(jobs).where(jobs.c.batch_id == b1).values(status="done"))
                conn.execute(update(jobs).where(jobs.c.batch_id == b2, jobs.c.position == 1).values(status="done"))
                conn.execute(update(jobs).where(jobs.c.batch_id == b2, jobs.c.position == 2).values(status="failed"))
                conn.execute(update(batches).where(batches.c.id == b1).values(created_at=1000))
                conn.execute(update(batches).where(batches.c.id == b2).values(created_at=1001))

                # 在另一门课中制造 105 条更新的批次，挤爆全账号 limit=100
                rev_id = service.revision(alice_id, busy_course, mb, 1)["id"]
                batch_rows = []
                job_rows = []
                for i in range(105):
                    bid = uuid4().hex
                    batch_rows.append({
                        "id": bid, "owner_id": alice_id, "course_id": busy_course,
                        "course_title": "计算机网络", "request_key": f"rk-{i}",
                        "request_hash": f"rh-{i}", "options": {},
                        "exam_revision_id": None, "created_at": 2000 + i,
                    })
                    job_rows.append({
                        "id": uuid4().hex, "batch_id": bid, "position": 1,
                        "revision_id": rev_id, "status": "done",
                        "attempts": 1, "claims": 1, "lease_token": None,
                        "lease_until": None, "result_key": None,
                        "pages": 1, "truncated": 0, "error": None,
                    })
                conn.execute(insert(batches), batch_rows)
                conn.execute(insert(jobs), job_rows)

            # 旧全账号列表 limit=100 已被挤掉 old_course
            legacy = client.get("/api/v1/batches?limit=100", headers=headers).json()
            assert all(row["course_id"] == busy_course for row in legacy)

            # 新按课程查询接口必须完整返回 old_course 的 2 个批次及聚合状态
            res = client.get(f"/api/v1/courses/{old_course}/batches", headers=headers)
            assert res.status_code == 200
            rows = res.json()
            assert [r["id"] for r in rows] == [b2, b1]
            assert rows[0]["status"] == "partial"
            assert rows[0]["job_count"] == 2
            assert rows[0]["done_count"] == 1
            assert rows[0]["failed_count"] == 1
            assert rows[1]["status"] == "done"
            assert rows[1]["job_count"] == 1
            assert rows[1]["done_count"] == 1
            assert rows[1]["failed_count"] == 0
    finally:
        db.close()


def test_course_batches_enforces_owner_isolation_and_keeps_legacy_list(tmp_path):
    app, db, _, _ = _setup(tmp_path / "iso")
    try:
        with TestClient(app) as client:
            alice_h = _login(client, "alice")
            bob_h = _login(client, "bob")
            course = _create_course(client, alice_h, "编译原理")

            # 跨账号与不存在课程统一 404
            assert client.get(f"/api/v1/courses/{course}/batches", headers=bob_h).status_code == 404
            assert client.get(f"/api/v1/courses/{'0' * 32}/batches", headers=alice_h).status_code == 404

            # 空课程返回空列表；既有 /batches 保持兼容
            ok = client.get(f"/api/v1/courses/{course}/batches", headers=alice_h)
            assert ok.status_code == 200
            assert ok.json() == []
            assert client.get("/api/v1/batches", headers=alice_h).status_code == 200
    finally:
        db.close()


def test_static_workspace_exposes_three_tabs_dialog_and_lifecycle_hooks(tmp_path):
    app, db, _, _ = _setup(tmp_path / "ui")
    try:
        with TestClient(app) as client:
            html = client.get("/").text
            handbook_js = client.get("/assets/handbook.js").text
            api_js = client.get("/assets/api.js").text
            assert 'id="settings-dialog"' in html
            assert 'id="workspace-tabs"' in html
            assert 'id="panel-materials"' in html
            assert 'id="panel-handbook"' in html
            assert 'id="panel-study"' in html
            assert 'id="selection-bar"' in html
            assert 'id="stop-ask"' in html
            assert "/courses/${courseId}/batches?limit=100" in handbook_js
            assert "visibilitychange" in handbook_js
            assert "listSeq" in handbook_js
            assert "Retry-After" in api_js
            assert "Date.parse" in api_js
            ws_js = client.get("/assets/workspace.js").text
            assert 'addEventListener("close"' in ws_js
    finally:
        db.close()
