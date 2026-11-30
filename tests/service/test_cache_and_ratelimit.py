from io import BytesIO
import json
import os
import time
from uuid import uuid4

from fastapi.testclient import TestClient
from pptx import Presentation
import pytest
import redis

from app.api.service_routes import create_service_app
from app.courses.service import ReviewService
from app.infrastructure.cache_store import (
    CacheBackendError,
    MemoryCacheBackend,
    RatePolicy,
    RedisCacheBackend,
    ServiceGuard,
)
from app.infrastructure.database import Database
from app.infrastructure.object_store import LocalObjects
from app.infrastructure.service_config import ServiceSettings
from app.infrastructure.service_runtime import make_guard
from app.study.service import StudyService
from test_courseware import create_course, login, publish, submit


def sample_pptx(text: str) -> bytes:
    buf = BytesIO()
    prs = Presentation()
    prs.slides.add_slide(prs.slide_layouts[0]).shapes.title.text = text
    prs.save(buf)
    return buf.getvalue()


def parse_sse(response) -> list[dict]:
    assert response.status_code == 200
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


class FakeClock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class BrokenCacheBackend:
    def get_bytes(self, key: str) -> bytes | None:
        raise CacheBackendError("redis connection refused")

    def set_bytes(self, key: str, value: bytes, ttl_seconds: int) -> None:
        raise CacheBackendError("redis connection refused")

    def allow_rate(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        raise CacheBackendError("redis connection refused")

    def ready(self) -> bool:
        return False

    def close(self) -> None:
        pass


def build_pair(tmp_path, guard: ServiceGuard):
    tmp_path.mkdir(parents=True, exist_ok=True)
    url = f"sqlite:///{(tmp_path / 'state.db').as_posix()}"
    db1, db2 = Database(url), Database(url)
    db1.initialize()
    db1.create_user("alice", "alice-test-password")
    db1.create_user("bob", "bob-test-password")
    store1 = LocalObjects(tmp_path / "objects")
    store2 = LocalObjects(tmp_path / "objects")
    svc1, svc2 = ReviewService(db1, store1), ReviewService(db2, store2)
    app1 = create_service_app(svc1, study=StudyService(svc1, guard=guard), guard=guard)
    app2 = create_service_app(svc2, study=StudyService(svc2, guard=guard), guard=guard)
    return app1, app2, db1, db2, store1, store2


def test_kb_cache_hits_across_instances_expires_and_enforces_owner(tmp_path, monkeypatch):
    """AC-1 & AC-2: 跨实例缓存命中省去对象读取，TTL 到期重读，且不绕过归属与版本隔离。"""
    clock = FakeClock()
    backend = MemoryCacheBackend(clock=clock)
    guard = ServiceGuard(backend, kb_ttl=30)
    app1, app2, db1, db2, store1, store2 = build_pair(tmp_path, guard)

    kb_opens = 0
    orig_open1, orig_open2 = store1.open, store2.open

    def count_open1(key: str):
        nonlocal kb_opens
        if key.startswith("knowledge/"):
            kb_opens += 1
        return orig_open1(key)

    def count_open2(key: str):
        nonlocal kb_opens
        if key.startswith("knowledge/"):
            kb_opens += 1
        return orig_open2(key)

    monkeypatch.setattr(store1, "open", count_open1)
    monkeypatch.setattr(store2, "open", count_open2)

    try:
        with TestClient(app1) as c1, TestClient(app2) as c2:
            alice = login(c1, "alice")
            bob = login(c2, "bob")
            course = create_course(c1, alice)
            mat = publish(c1, alice, course, sample_pptx("Alpha cache term"), 0).json()["id"]
            kb_v1 = c1.post(f"/api/v1/courses/{course}/knowledge-bases", headers=alice,
                            json={"materials": [mat]}).json()["id"]

            # 首次在实例 1 提问：回源对象存储并写入缓存
            ev1 = parse_sse(c1.post(f"/api/v1/knowledge-bases/{kb_v1}/ask", headers=alice,
                                    json={"question": "Alpha"}))
            assert "Alpha" in next(e for e in ev1 if e["type"] == "sources")["hits"][0]["excerpt"]
            assert kb_opens == 1

            # 实例 2 在 TTL 内提问：直接命中共享缓存，零对象读取
            ev2 = parse_sse(c2.post(f"/api/v1/knowledge-bases/{kb_v1}/ask", headers=alice,
                                    json={"question": "Alpha"}))
            assert "Alpha" in next(e for e in ev2 if e["type"] == "sources")["hits"][0]["excerpt"]
            assert kb_opens == 1

            # AC-2: 即使已入缓存，未登录仍 401，Bob 访问仍 404
            assert c2.post(f"/api/v1/knowledge-bases/{kb_v1}/ask", json={"question": "Alpha"}).status_code == 401
            assert c2.post(f"/api/v1/knowledge-bases/{kb_v1}/ask", headers=bob,
                           json={"question": "Alpha"}).status_code == 404

            # 课件升级为 v2 并新建知识库：新旧缓存键独立，互不覆盖
            assert publish(c1, alice, course, sample_pptx("Beta cache term"), 1, mat).status_code == 201
            kb_v2 = c1.post(f"/api/v1/courses/{course}/knowledge-bases", headers=alice,
                            json={"materials": [mat]}).json()["id"]
            ev_v2 = parse_sse(c2.post(f"/api/v1/knowledge-bases/{kb_v2}/ask", headers=alice,
                                      json={"question": "Beta"}))
            assert "Beta" in next(e for e in ev_v2 if e["type"] == "sources")["hits"][0]["excerpt"]
            assert kb_opens == 2

            # TTL 过期后再次访问 v1：自动重新回源对象存储
            clock.advance(31)
            parse_sse(c1.post(f"/api/v1/knowledge-bases/{kb_v1}/ask", headers=alice,
                              json={"question": "Alpha"}))
            assert kb_opens == 3
    finally:
        db1.close()
        db2.close()


def test_sliding_window_rate_limits_write_routes_with_retry_after(tmp_path):
    """AC-3: 登录、提问、批次提交/重试受滑动窗口限流并返回 Retry-After，跨账号与只读路由不受影响。"""
    clock = FakeClock()
    policy = RatePolicy(window_seconds=60, login=2, ask=2, batch=2)
    guard = ServiceGuard(MemoryCacheBackend(clock=clock), policy=policy)
    app1, app2, db1, db2, _, _ = build_pair(tmp_path, guard)

    try:
        with TestClient(app1) as c1, TestClient(app2) as c2:
            # 1) 登录限流：alice 前 2 次放行，第 3 次在实例 2 上也被 429 拦截；bob 不受影响
            alice = login(c1, "alice")
            assert c2.post("/api/v1/sessions",
                           json={"username": "alice", "password": "alice-test-password"}).status_code == 201
            blocked_login = c2.post("/api/v1/sessions",
                                    json={"username": "alice", "password": "wrong-password"})
            assert blocked_login.status_code == 429
            assert int(blocked_login.headers["Retry-After"]) >= 1
            bob = login(c2, "bob")

            course = create_course(c1, alice)
            mat = publish(c1, alice, course, sample_pptx("Rate limit slide"), 0).json()["id"]
            kb_id = c1.post(f"/api/v1/courses/{course}/knowledge-bases", headers=alice,
                            json={"materials": [mat]}).json()["id"]

            # 2) 问答限流：未登录先报 401 不消耗配额；alice 2 次后报 429；只读查询仍 200
            assert c1.post(f"/api/v1/knowledge-bases/{kb_id}/ask", json={"question": "Rate"}).status_code == 401
            assert c1.post(f"/api/v1/knowledge-bases/{kb_id}/ask", headers=alice,
                           json={"question": "Rate"}).status_code == 200
            assert c2.post(f"/api/v1/knowledge-bases/{kb_id}/ask", headers=alice,
                           json={"question": "Rate"}).status_code == 200
            blocked_ask = c1.post(f"/api/v1/knowledge-bases/{kb_id}/ask", headers=alice,
                                  json={"question": "Rate"})
            assert blocked_ask.status_code == 429
            assert int(blocked_ask.headers["Retry-After"]) >= 1
            assert c1.get("/api/v1/courses", headers=alice).status_code == 200

            # 3) 批任务提交与重试共享 batch 配额
            b1 = submit(c1, alice, course, [mat], key="k1")
            assert b1.status_code == 202
            batch_id = b1.json()["id"]
            assert c2.post(f"/api/v1/batches/{batch_id}/retry", headers=alice).status_code == 202
            blocked_batch = submit(c1, alice, course, [mat], key="k2")
            assert blocked_batch.status_code == 429
            assert int(blocked_batch.headers["Retry-After"]) >= 1

            # Bob 仍可正常创建课程与提交批任务
            bob_course = create_course(c2, bob)
            bob_mat = publish(c2, bob, bob_course, sample_pptx("Bob slide"), 0).json()["id"]
            assert submit(c2, bob, bob_course, [bob_mat], key="bob-k1").status_code == 202

            # 滑出 60s 窗口后恢复放行
            clock.advance(61)
            assert submit(c1, alice, course, [mat], key="k2").status_code == 202
    finally:
        db1.close()
        db2.close()


def test_cache_failure_falls_back_to_objects_and_respects_fail_mode(tmp_path):
    """AC-4 & AC-5: Redis 故障时知识库自动回源对象存储；demo 模式 Fail-open，model 模式 Fail-closed。"""
    demo_guard = ServiceGuard(BrokenCacheBackend(), fail_closed=False)
    app_demo, _, db_demo, db_unused, _, _ = build_pair(tmp_path / "demo", demo_guard)
    db_unused.close()

    try:
        with TestClient(app_demo) as client:
            alice = login(client, "alice")
            course = create_course(client, alice)
            mat = publish(client, alice, course, sample_pptx("Fallback resilient text"), 0).json()["id"]
            kb_id = client.post(f"/api/v1/courses/{course}/knowledge-bases", headers=alice,
                                json={"materials": [mat]}).json()["id"]
            # 缓存读写全挂时，问答自动回源对象存储成功返回
            evs = parse_sse(client.post(f"/api/v1/knowledge-bases/{kb_id}/ask", headers=alice,
                                        json={"question": "Fallback"}))
            assert "Fallback" in next(e for e in evs if e["type"] == "sources")["hits"][0]["excerpt"]
            assert submit(client, alice, course, [mat], key="demo-k").status_code == 202
    finally:
        db_demo.close()

    # model 模式（fail_closed=True）：限流后端不可用时拒绝受保护写请求返回 503
    paid_guard = ServiceGuard(BrokenCacheBackend(), fail_closed=True)
    app_paid, _, db_paid, db_unused2, _, _ = build_pair(tmp_path / "paid", paid_guard)
    db_unused2.close()
    try:
        with TestClient(app_paid) as client:
            res = client.post("/api/v1/sessions",
                              json={"username": "alice", "password": "alice-test-password"})
            assert res.status_code == 503
    finally:
        db_paid.close()

    # AC-5: 默认配置不配 Redis 即可构造内存守卫，显式选 redis 未给 URL 报错
    default_settings = ServiceSettings(_env_file=None, database_url="sqlite:///unused.db")
    g = make_guard(default_settings)
    assert g.backend.ready() is True
    g.close()
    with pytest.raises(ValueError):
        make_guard(ServiceSettings(_env_file=None, database_url="sqlite:///unused.db", cache_backend="redis"))


@pytest.mark.skipif(not os.getenv("PPT_TEST_REDIS_URL"), reason="requires isolated Redis")
def test_real_redis_sliding_window_and_ttl():
    url = os.environ["PPT_TEST_REDIS_URL"]
    prefix = f"ppt:test:{uuid4().hex[:8]}:"
    client = redis.Redis.from_url(url, socket_connect_timeout=2.0, socket_timeout=2.0)
    backend = RedisCacheBackend(client, prefix=prefix)
    try:
        assert backend.ready() is True
        backend.set_bytes("kb:1", b'{"ok":true}', ttl_seconds=1)
        assert backend.get_bytes("kb:1") == b'{"ok":true}'
        time.sleep(1.2)
        assert backend.get_bytes("kb:1") is None

        ok1, retry1 = backend.allow_rate("rl:ask:u1", limit=2, window_seconds=2)
        ok2, retry2 = backend.allow_rate("rl:ask:u1", limit=2, window_seconds=2)
        ok3, retry3 = backend.allow_rate("rl:ask:u1", limit=2, window_seconds=2)
        assert (ok1, retry1) == (True, 0)
        assert (ok2, retry2) == (True, 0)
        assert ok3 is False and 1 <= retry3 <= 2
        time.sleep(2.1)
        ok4, _ = backend.allow_rate("rl:ask:u1", limit=2, window_seconds=2)
        assert ok4 is True
    finally:
        for key in client.scan_iter(f"{prefix}*"):
            client.delete(key)
        backend.close()
