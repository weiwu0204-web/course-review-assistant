from io import BytesIO
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
from pptx import Presentation
from sqlalchemy import insert, select

from app.api.service_routes import create_service_app
from app.courses.service import ReviewService
from app.generation.queue import JobQueue
from app.infrastructure.credentials import CredentialBox, CredentialStore
from app.infrastructure.database import Database
from app.infrastructure.object_store import LocalObjects
from app.infrastructure.service_config import ServiceSettings
from app.infrastructure.service_runtime import make_credentials
from app.study.service import StudyService
from app.worker.generator import make_generator
from app.worker.runner import Worker
from migrations.v0001 import schema_revisions, users
from migrations.v0002 import applied
from migrations.v0003 import account_credentials
from test_courseware import create_course, login, publish, submit

TEST_SECRET = "unit-test-master-secret-key-32bytes!"


def make_pptx(text: str) -> bytes:
    buf = BytesIO()
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[0]).shapes.title.text = text
    prs.save(buf)
    return buf.getvalue()


def setup_env(tmp_path, *, generator: str = "demo", with_secret: bool = True):
    tmp_path.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{(tmp_path / 'state.db').as_posix()}"
    db = Database(url)
    db.initialize()
    db.create_user("alice", "alice-test-password")
    db.create_user("bob", "bob-test-password")
    store = LocalObjects(tmp_path / "objects")
    box = CredentialBox(TEST_SECRET) if with_secret else None
    creds = CredentialStore(db, box)
    review = ReviewService(db, store)
    study = StudyService(review, credentials=creds, generator_mode=generator)
    app = create_service_app(
        review,
        study=study,
        credentials=creds,
        generator_mode=generator,
        repair_allowed=False,
    )
    return app, db, store, creds


def test_api_key_encrypted_at_rest_masked_in_api_and_bound_to_owner(tmp_path):
    """AC-1 & AC-2: 密文入库不含明文，API 只返回掩码，跨账号复制密文因 AAD 不匹配被拒绝。"""
    app, db, _, _ = setup_env(tmp_path)
    raw_key = "sk-alice-private-key-9f2a"
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/model-settings").status_code == 401
            assert client.put("/api/v1/model-settings",
                              json={"provider_id": "deepseek", "api_key": raw_key}).status_code == 401

            alice = login(client, "alice")
            bob = login(client, "bob")

            providers = client.get("/api/v1/model-providers", headers=alice)
            assert providers.status_code == 200
            ids = {p["id"] for p in providers.json()["providers"]}
            assert {"deepseek", "zhipu", "moonshot", "qwen"} <= ids

            assert client.put("/api/v1/model-settings", headers=alice,
                              json={"provider_id": "unknown", "api_key": raw_key}).status_code == 422
            assert client.put("/api/v1/model-settings", headers=alice,
                              json={"provider_id": "deepseek", "api_key": "short"}).status_code == 422

            saved = client.put("/api/v1/model-settings", headers=alice,
                               json={"provider_id": "zhipu", "tier": "free", "api_key": raw_key})
            assert saved.status_code == 200
            assert raw_key not in saved.text
            body = saved.json()
            assert body["configured"] is True
            assert body["provider_id"] == "zhipu"
            assert body["tier"] == "free"
            assert body["key_tail"] == "****9f2a"

            status_alice = client.get("/api/v1/model-settings", headers=alice)
            assert raw_key not in status_alice.text
            assert status_alice.json()["key_tail"] == "****9f2a"

            # 数据库底层核查：密文带 v1: 前缀，绝不含明文片段
            with db.engine.connect() as conn:
                alice_id = conn.scalar(select(users.c.id).where(users.c.username == "alice"))
                bob_id = conn.scalar(select(users.c.id).where(users.c.username == "bob"))
                row = conn.execute(select(account_credentials).where(
                    account_credentials.c.owner_id == alice_id
                )).mappings().one()
                assert row["ciphertext"].startswith("v1:")
                assert "alice-private" not in row["ciphertext"]
                assert raw_key not in row["ciphertext"]

            # Bob 查询仍是未配置状态
            assert client.get("/api/v1/model-settings", headers=bob).json()["configured"] is False

            # AC-2 跨账号密文移植攻击：把 Alice 的密文硬拷进 Bob 名下，解密必须因 AAD 不一致报 503
            course = create_course(client, bob)
            mat = publish(client, bob, course, make_pptx("Security slide"), 0).json()["id"]
            kb_id = client.post(f"/api/v1/courses/{course}/knowledge-bases", headers=bob,
                                json={"materials": [mat]}).json()["id"]
            with db.engine.begin() as conn:
                conn.execute(insert(account_credentials).values(
                    owner_id=bob_id,
                    provider_id="zhipu",
                    tier="free",
                    key_tail="****9f2a",
                    ciphertext=row["ciphertext"],
                    updated_at=1,
                ))
            res = client.post(f"/api/v1/knowledge-bases/{kb_id}/ask", headers=bob,
                              json={"question": "Security"})
            assert res.status_code == 503
    finally:
        db.close()


def test_per_user_key_drives_study_and_worker_and_clear_stops_queued_jobs(tmp_path, monkeypatch):
    """AC-3 & AC-4: 个人 Key 驱动问答与 Worker（含补漏计价），清除即止损，byok 模式拦截未配 Key 请求。"""
    seen_qa: list[tuple[bool, str | None]] = []
    seen_gen: list[tuple[str, dict | None]] = []

    def fake_answer_stream(question, kb, *, topk=5, scope=None, settings_override=None,
                           history_sink=None, demo=False, **_kwargs):
        seen_qa.append((demo, settings_override.ai_api_key if settings_override else None))
        yield {"type": "sources", "hits": [{"file": "lecture.pptx", "page": 1, "excerpt": question}]}
        yield {"type": "delta", "text": "ok"}
        yield {"type": "done", "empty": False}

    def fake_run_single(parsed, request, exam_text, *, repair_workdir=None,
                        settings_override=None, pricing_override=None):
        seen_gen.append((settings_override.ai_api_key, pricing_override))
        return SimpleNamespace(
            markdown="# 生成章节\n\n内容",
            truncated=False,
            repair=None,
            coverage_dict=lambda: {"percent": 100, "reliable": True},
        )

    monkeypatch.setattr("app.study.service.answer_stream", fake_answer_stream)
    monkeypatch.setattr("app.worker.generator.run_single", fake_run_single)

    # 1) demo 模式：Alice 配了 Key 走真模型与单价，Bob 未配走零成本 demo
    app_demo, db_demo, store_demo, creds_demo = setup_env(tmp_path / "demo", generator="demo")
    try:
        with TestClient(app_demo) as client:
            alice = login(client, "alice")
            bob = login(client, "bob")
            assert client.get("/api/v1/capabilities", headers=alice).json()["auto_repair"] is False

            assert client.put("/api/v1/model-settings", headers=alice,
                              json={"provider_id": "deepseek", "api_key": "sk-alice-live-key-8888"}).status_code == 200
            assert client.get("/api/v1/capabilities", headers=alice).json()["auto_repair"] is True
            assert client.get("/api/v1/capabilities", headers=bob).json()["auto_repair"] is False

            c_alice = create_course(client, alice)
            m_alice = publish(client, alice, c_alice, make_pptx("Alice slide"), 0).json()["id"]
            kb_alice = client.post(f"/api/v1/courses/{c_alice}/knowledge-bases", headers=alice,
                                   json={"materials": [m_alice]}).json()["id"]

            c_bob = create_course(client, bob)
            m_bob = publish(client, bob, c_bob, make_pptx("Bob slide"), 0).json()["id"]
            kb_bob = client.post(f"/api/v1/courses/{c_bob}/knowledge-bases", headers=bob,
                                 json={"materials": [m_bob]}).json()["id"]

            assert client.post(f"/api/v1/knowledge-bases/{kb_alice}/ask", headers=alice,
                               json={"question": "Alice"}).status_code == 200
            assert client.post(f"/api/v1/knowledge-bases/{kb_bob}/ask", headers=bob,
                               json={"question": "Bob"}).status_code == 200
            assert seen_qa == [(False, "sk-alice-live-key-8888"), (True, None)]

            # Alice 可启用 enable_repair 提交批次，Worker 收到 Alice 的 Key 与 DeepSeek 定价
            batch_res = submit(client, alice, c_alice, [m_alice], key="a-b1", enable_repair=True)
            assert batch_res.status_code == 202
            cfg_demo = ServiceSettings(
                _env_file=None,
                database_url=f"sqlite:///{(tmp_path / 'demo' / 'state.db').as_posix()}",
                generator="demo",
                credential_secret=TEST_SECRET,
            )
            worker_demo = Worker(JobQueue(db_demo), store_demo, make_generator(cfg_demo, credentials=creds_demo))
            assert worker_demo.run_one() is True
            assert seen_gen == [("sk-alice-live-key-8888", {"price_in": 3.0, "price_out": 9.0})]
    finally:
        db_demo.close()

    # 2) byok 模式：未配 Key 直接 422 拦截；排队中途清除 Key 后剩余章节立即停止调用
    seen_gen.clear()
    app_byok, db_byok, store_byok, creds_byok = setup_env(tmp_path / "byok", generator="byok")
    try:
        with TestClient(app_byok) as client:
            alice = login(client, "alice")
            bob = login(client, "bob")
            c_bob = create_course(client, bob)
            m_bob = publish(client, bob, c_bob, make_pptx("Bob byok"), 0).json()["id"]
            kb_bob = client.post(f"/api/v1/courses/{c_bob}/knowledge-bases", headers=bob,
                                 json={"materials": [m_bob]}).json()["id"]
            assert submit(client, bob, c_bob, [m_bob], key="bob-blocked").status_code == 422
            assert client.post(f"/api/v1/knowledge-bases/{kb_bob}/ask", headers=bob,
                               json={"question": "Bob"}).status_code == 422

            assert client.put("/api/v1/model-settings", headers=alice,
                              json={"provider_id": "deepseek", "api_key": "sk-alice-byok-key-7777"}).status_code == 200
            c_alice = create_course(client, alice)
            m1 = publish(client, alice, c_alice, make_pptx("Chapter 1"), 0).json()["id"]
            m2 = publish(client, alice, c_alice, make_pptx("Chapter 2"), 0).json()["id"]
            batch_id = submit(client, alice, c_alice, [m1, m2], key="alice-stop-loss").json()["id"]

            cfg_byok = ServiceSettings(
                _env_file=None,
                database_url=f"sqlite:///{(tmp_path / 'byok' / 'state.db').as_posix()}",
                generator="byok",
                credential_secret=TEST_SECRET,
            )
            worker_byok = Worker(JobQueue(db_byok), store_byok, make_generator(cfg_byok, credentials=creds_byok))

            # 第 1 节执行：正常调用 Alice 的 Key
            assert worker_byok.run_one() is True
            assert len(seen_gen) == 1

            # 中途清除 Key：第 2 节不再触发模型调用，且标记为 missing_api_key
            assert client.delete("/api/v1/model-settings", headers=alice).status_code == 204
            assert worker_byok.run_one() is True
            assert len(seen_gen) == 1
            batch_state = client.get(f"/api/v1/batches/{batch_id}", headers=alice).json()
            assert batch_state["status"] == "partial"
            assert batch_state["jobs"][0]["status"] == "done"
            assert batch_state["jobs"][1]["status"] == "failed"
            assert batch_state["jobs"][1]["error"] == "missing_api_key"
    finally:
        db_byok.close()


def test_v0003_append_migration_preserves_legacy_readiness_and_ui_assets(tmp_path):
    """AC-5: v0003 增量迁移保留旧兼容标记，缺少主密钥时安全报 503，前端静态工作台包含模型设置面板。"""
    app_no_secret, db, _, _ = setup_env(tmp_path, with_secret=False)
    try:
        assert db.ready() is True
        with db.engine.connect() as conn:
            assert conn.scalars(select(schema_revisions.c.version)).all() == [1]
            versions = set(conn.scalars(select(applied.c.version)).all())
            assert {2, 3} <= versions

        cfg = ServiceSettings(
            _env_file=None,
            database_url=f"sqlite:///{(tmp_path / 'state.db').as_posix()}",
            credential_secret=TEST_SECRET,
        )
        made = make_credentials(cfg, db)
        assert made.box is not None

        with TestClient(app_no_secret) as client:
            alice = login(client, "alice")
            # 未配置服务端加密主密钥时，保存 Key 安全返回 503 而非明文入库或 500
            res = client.put("/api/v1/model-settings", headers=alice,
                             json={"provider_id": "deepseek", "api_key": "sk-no-secret-123456"})
            assert res.status_code == 503

            html = client.get("/")
            assert html.status_code == 200
            assert 'id="model-form"' in html.text
            js = client.get("/assets/workspace.js")
            assert js.status_code == 200
            assert "/model-settings" in js.text
            assert json.loads(client.get("/api/v1/model-settings", headers=alice).text)["configured"] is False
    finally:
        db.close()
