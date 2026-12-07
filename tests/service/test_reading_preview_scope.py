"""009 在线 Markdown 渲染、手册预览与知识库范围筛选（AC-1 ~ AC-5）测试。"""

from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import update

from app.api.service_routes import create_service_app
from app.courses.service import ReviewService
from app.infrastructure.database import Database
from app.infrastructure.object_store import LocalObjects
from migrations.v0001 import jobs


def _setup(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = Database(f"sqlite:///{(tmp_path / 'state.db').as_posix()}")
    db.initialize()
    db.create_user("alice", "alice-test-password")
    db.create_user("bob", "bob-test-password")
    store = LocalObjects(tmp_path / "objects")
    service = ReviewService(db, store)
    app = create_service_app(service)
    return app, db, service, store


def _login(client, username):
    res = client.post("/api/v1/sessions", json={
        "username": username, "password": f"{username}-test-password",
    })
    assert res.status_code == 201
    return {"Authorization": f"Bearer {res.json()['token']}"}


def test_same_origin_vendor_whitelist_and_csp(tmp_path):
    app, db, _, _ = _setup(tmp_path / "vendor")
    try:
        with TestClient(app) as client:
            home = client.get("/")
            assert home.status_code == 200
            csp = home.headers.get("content-security-policy", "")
            directives = {
                part.split()[0]: " ".join(part.split()[1:])
                for part in (p.strip() for p in csp.split(";")) if part
            }
            assert directives.get("script-src") == "'self'"
            assert "/assets/vendor/marked.min.js" in home.text
            assert "/assets/vendor/purify.min.js" in home.text

            for name in ("marked.min.js", "purify.min.js"):
                res = client.get(f"/assets/vendor/{name}")
                assert res.status_code == 200
                assert "javascript" in res.headers.get("content-type", "")
                assert "no-store" in res.headers.get("cache-control", "")
                assert res.headers.get("x-content-type-options") == "nosniff"
                assert len(res.content) > 1000

            assert client.get("/assets/vendor/not-allowed.js").status_code == 404
            assert client.get("/assets/vendor/sub/marked.min.js").status_code == 404
            assert client.get("/assets/vendor/..%2Fdesktop%2Fui.js").status_code == 404
    finally:
        db.close()


def test_workspace_exposes_markdown_preview_scope_and_citation_split(tmp_path):
    app, db, _, _ = _setup(tmp_path / "ui")
    try:
        with TestClient(app) as client:
            html = client.get("/").text
            assert 'id="kb-scope"' in html
            assert 'id="citation-status"' in html
            assert 'id="preview-batch"' in html
            assert 'id="handbook-preview-box"' in html
            assert 'id="handbook-preview"' in html
            assert 'class="answer md-body top-gap"' in html

            md_res = client.get("/assets/markdown.js")
            assert md_res.status_code == 200
            assert "sanitizeMarkdownHtml" in md_res.text
            assert "renderMarkdown" in md_res.text
            assert '"id"' in md_res.text
            assert '"name"' in md_res.text
            assert '"img"' in md_res.text

            study_js = client.get("/assets/study.js").text
            handbook_js = client.get("/assets/handbook.js").text
            assert "kb-scope" in study_js
            assert "scopeBaseId" in study_js
            assert "citation-status" in study_js
            assert "renderMarkdown" in study_js
            assert "previewBatch" in handbook_js
            assert "currentBatchReady" in handbook_js
            assert "renderMarkdown" in handbook_js
    finally:
        db.close()


def test_partial_batch_markdown_download_for_online_preview(tmp_path):
    app, db, _, store = _setup(tmp_path / "preview")
    try:
        with TestClient(app) as client:
            alice_h = _login(client, "alice")
            bob_h = _login(client, "bob")
            cid = client.post("/api/v1/courses", headers=alice_h, json={"title": "操作系统"}).json()["id"]
            m1 = client.post(
                f"/api/v1/courses/{cid}/materials", headers=alice_h,
                data={"base_revision": 0, "kind": "courseware"},
                files={"file": ("ch1.pptx", b"fake-1")},
            ).json()["id"]
            m2 = client.post(
                f"/api/v1/courses/{cid}/materials", headers=alice_h,
                data={"base_revision": 0, "kind": "courseware"},
                files={"file": ("ch2.pptx", b"fake-2")},
            ).json()["id"]
            batch = client.post(
                f"/api/v1/courses/{cid}/batches",
                headers={**alice_h, "Idempotency-Key": "p-1"},
                json={"materials": [m1, m2]},
            ).json()

            # 第 1 节完成并写入对象存储，第 2 节失败 -> 部分完成仍可在线预览
            md_bytes = "## 第一章 进程与线程\n\n- 进程是资源分配的基本单位\n".encode("utf-8")
            job1_id = batch["jobs"][0]["id"]
            result_key = f"results/{batch['id']}/{job1_id}"
            store.put(result_key, BytesIO(md_bytes), len(md_bytes))
            with db.engine.begin() as conn:
                conn.execute(update(jobs).where(jobs.c.batch_id == batch["id"], jobs.c.position == 1).values(
                    status="done", result_key=result_key, pages=5,
                ))
                conn.execute(update(jobs).where(jobs.c.batch_id == batch["id"], jobs.c.position == 2).values(
                    status="failed", error="timeout",
                ))

            ok = client.get(f"/api/v1/batches/{batch['id']}/download", headers=alice_h)
            assert ok.status_code == 200
            assert "进程是资源分配的基本单位" in ok.text
            assert client.get(f"/api/v1/batches/{batch['id']}/download", headers=bob_h).status_code == 404
    finally:
        db.close()


def test_readme_contains_90s_demo_and_readiness_checks():
    readme = Path(__file__).resolve().parents[2].joinpath("README.md").read_text(encoding="utf-8")
    assert "90 秒" in readme
    assert "/health/ready" in readme
    assert "inspect-jobs" in readme
