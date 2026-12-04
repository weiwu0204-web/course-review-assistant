"""007 账号注册与持久化会话闭环（AC-1 ~ AC-6）测试。"""

from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
import pytest

from app.api.service_routes import create_service_app
from app.courses.service import ReviewService
from app.infrastructure.cache_store import (
    CacheBackendError,
    MemoryCacheBackend,
    RatePolicy,
    ServiceGuard,
)
from app.infrastructure.database import Database
from app.infrastructure.object_store import LocalObjects
from app.service_main import create_app


class _FailingBackend(MemoryCacheBackend):
    def allow_rate(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        raise CacheBackendError("redis down")


def _make_app(tmp_path, *, signup_mode="closed", signup_invite_code=None, guard="auto",
              cookie_secure=False, public_origin=None, trusted_proxy_hops=0):
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = Database(f"sqlite:///{(tmp_path / 'state.db').as_posix()}")
    db.initialize()
    db.create_user("alice", "alice-test-password")
    service = ReviewService(db, LocalObjects(tmp_path / "objects"))
    if guard == "auto":
        guard = ServiceGuard(MemoryCacheBackend(), policy=RatePolicy(signup=50, signup_global=100), fail_closed=False)
    app = create_service_app(
        service,
        guard=guard,
        signup_mode=signup_mode,
        signup_invite_code=signup_invite_code,
        cookie_secure=cookie_secure,
        public_origin=public_origin,
        trusted_proxy_hops=trusted_proxy_hops,
    )
    return app, db, service


def test_signup_modes_closed_invite_open_and_startup_guard(tmp_path, monkeypatch):
    # closed 模式默认关闭注册，返回 404
    app_closed, db_closed, _ = _make_app(tmp_path / "closed", signup_mode="closed")
    try:
        with TestClient(app_closed) as client:
            cfg = client.get("/api/v1/auth-config")
            assert cfg.status_code == 200
            assert cfg.json() == {"signup_mode": "closed"}
            assert "no-store" in cfg.headers.get("cache-control", "")
            res = client.post("/api/v1/accounts", json={
                "username": "new_user", "password": "password1234",
            })
            assert res.status_code == 404
    finally:
        db_closed.close()

    # invite 模式：错码/缺码 403，正确码 201 且可登录
    app_inv, db_inv, _ = _make_app(tmp_path / "invite", signup_mode="invite", signup_invite_code="SECRET-INVITE-99")
    try:
        with TestClient(app_inv) as client:
            assert client.get("/api/v1/auth-config").json() == {"signup_mode": "invite"}
            bad = client.post("/api/v1/accounts", json={
                "username": "bob_new", "password": "password1234", "invite_code": "wrong",
            })
            assert bad.status_code == 403
            ok = client.post("/api/v1/accounts", json={
                "username": "Bob_New", "password": "password1234", "invite_code": "SECRET-INVITE-99",
            })
            assert ok.status_code == 201
            assert ok.json()["username"] == "bob_new"
            login = client.post("/api/v1/sessions", json={"username": "bob_new", "password": "password1234"})
            assert login.status_code == 201
    finally:
        db_inv.close()

    # open 模式：无需邀请码直接 201
    app_open, db_open, _ = _make_app(tmp_path / "open", signup_mode="open")
    try:
        with TestClient(app_open) as client:
            assert client.get("/api/v1/auth-config").json() == {"signup_mode": "open"}
            ok = client.post("/api/v1/accounts", json={"username": "charlie", "password": "password1234"})
            assert ok.status_code == 201
            assert ok.json()["username"] == "charlie"
    finally:
        db_open.close()

    # invite 模式缺少邀请码时启动快速失败
    monkeypatch.setenv("PPT_SERVICE_DATABASE_URL", f"sqlite:///{(tmp_path / 'boot.db').as_posix()}")
    monkeypatch.setenv("PPT_SERVICE_OBJECT_BACKEND", "local")
    monkeypatch.setenv("PPT_SERVICE_SIGNUP_MODE", "invite")
    monkeypatch.delenv("PPT_SERVICE_SIGNUP_INVITE_CODE", raising=False)
    with pytest.raises(ValueError, match="PPT_SERVICE_SIGNUP_INVITE_CODE"):
        create_app()


def test_signup_rate_limit_before_hash_and_fail_closed(tmp_path, monkeypatch):
    import app.courses.service as courses_service

    # 1) 限流先于密码哈希
    guard = ServiceGuard(MemoryCacheBackend(), policy=RatePolicy(signup=1, signup_global=10), fail_closed=False)
    app, db, _ = _make_app(tmp_path / "rl", signup_mode="open", guard=guard)
    calls = 0
    real_hash = courses_service.password_hash

    def tracked_hash(password: str, salt=None):
        nonlocal calls
        calls += 1
        return real_hash(password, salt)

    monkeypatch.setattr(courses_service, "password_hash", tracked_hash)
    try:
        with TestClient(app) as client:
            r1 = client.post("/api/v1/accounts", json={"username": "user_one", "password": "password1234"})
            assert r1.status_code == 201
            assert calls == 1
            r2 = client.post("/api/v1/accounts", json={"username": "user_two", "password": "password1234"})
            assert r2.status_code == 429
            assert int(r2.headers["Retry-After"]) >= 1
            assert calls == 1  # 被限流拦截，未触发 password_hash
    finally:
        db.close()

    # 2) 即使 guard.fail_closed=False (demo)，注册接口在限流后端故障时也必须 Fail-closed 返回 503
    broken_guard = ServiceGuard(_FailingBackend(), policy=RatePolicy(signup=5, signup_global=30), fail_closed=False)
    app2, db2, _ = _make_app(tmp_path / "fail", signup_mode="open", guard=broken_guard)
    try:
        with TestClient(app2) as client:
            res = client.post("/api/v1/accounts", json={"username": "user_three", "password": "password1234"})
            assert res.status_code == 503
    finally:
        db2.close()


def test_signup_duplicate_concurrency_and_422_redaction(tmp_path):
    app, db, _ = _make_app(tmp_path / "dup", signup_mode="open")
    try:
        with TestClient(app) as client:
            # 422 不得回显密码或敏感输入原文
            secret_pw = "short7!"
            bad_pw = client.post("/api/v1/accounts", json={"username": "valid_u", "password": secret_pw})
            assert bad_pw.status_code == 422
            assert secret_pw not in bad_pw.text
            assert '"input"' not in bad_pw.text

            # 大小写重名返回 409
            dup = client.post("/api/v1/accounts", json={"username": "ALICE", "password": "password1234"})
            assert dup.status_code == 409

            # 并发抢注同一用户名：恰好一条 201，其余 409
            def attempt():
                return client.post("/api/v1/accounts", json={
                    "username": "RaceUser", "password": "password1234",
                }).status_code

            with ThreadPoolExecutor(max_workers=4) as pool:
                codes = list(pool.map(lambda _: attempt(), range(4)))
            assert codes.count(201) == 1
            assert codes.count(409) == 3
    finally:
        db.close()


def test_cookie_session_restore_bearer_precedence_and_secure_name(tmp_path):
    # 本地 HTTP 模式
    app, db, _ = _make_app(tmp_path / "http", cookie_secure=False)
    try:
        with TestClient(app, base_url="http://testserver") as client:
            # 原有 Bearer 契约 100% 兼容
            bearer_res = client.post("/api/v1/sessions", json={
                "username": "alice", "password": "alice-test-password",
            })
            assert bearer_res.status_code == 201
            assert bearer_res.json()["token_type"] == "bearer"
            assert bearer_res.json()["token"]

            # Cookie 模式登录：缺 Origin 被拒
            no_origin = client.post("/api/v1/sessions?transport=cookie", json={
                "username": "alice", "password": "alice-test-password",
            })
            assert no_origin.status_code == 403

            # Cookie 模式登录：同源 Origin 成功，响应 JSON 不含 token，下发 HttpOnly Cookie
            login = client.post(
                "/api/v1/sessions?transport=cookie",
                headers={"Origin": "http://testserver"},
                json={"username": "alice", "password": "alice-test-password"},
            )
            assert login.status_code == 201
            body = login.json()
            assert body["token_type"] == "cookie"
            assert body["username"] == "alice"
            assert "token" not in body
            set_cookie = login.headers.get("set-cookie", "")
            assert "review_session=" in set_cookie
            assert "HttpOnly" in set_cookie
            assert "samesite=lax" in set_cookie.lower()

            # 刷新后凭 Cookie 恢复当前会话
            me = client.get("/api/v1/sessions/current")
            assert me.status_code == 200
            assert me.json()["username"] == "alice"
            assert isinstance(me.json()["expires_at"], int)

            # 携带无效 Authorization 头时绝不静默回退到有效 Cookie
            bad_auth = client.get("/api/v1/sessions/current", headers={"Authorization": "Bearer invalid-token"})
            assert bad_auth.status_code == 401
    finally:
        db.close()

    # HTTPS 安全模式：使用 __Host-review_session 且带 Secure
    app_sec, db_sec, _ = _make_app(
        tmp_path / "https", cookie_secure=True, public_origin="https://review.example.com",
    )
    try:
        with TestClient(app_sec, base_url="https://review.example.com") as client:
            res = client.post(
                "/api/v1/sessions?transport=cookie",
                headers={"Origin": "https://review.example.com"},
                json={"username": "alice", "password": "alice-test-password"},
            )
            assert res.status_code == 201
            set_cookie = res.headers.get("set-cookie", "")
            assert "__Host-review_session=" in set_cookie
            assert "Secure" in set_cookie
    finally:
        db_sec.close()


def test_cookie_csrf_origin_check_and_logout_clears_cookie(tmp_path):
    app, db, _ = _make_app(tmp_path / "csrf", cookie_secure=False)
    try:
        with TestClient(app, base_url="http://testserver") as client:
            res = client.post(
                "/api/v1/sessions?transport=cookie",
                headers={"Origin": "http://testserver"},
                json={"username": "alice", "password": "alice-test-password"},
            )
            assert res.status_code == 201
            saved_cookie = client.cookies.get("review_session")
            assert saved_cookie

            # Cookie 写请求缺少 Origin 或跨站 Origin 返回 403
            assert client.post("/api/v1/courses", json={"title": "OS"}).status_code == 403
            assert client.post(
                "/api/v1/courses",
                headers={"Origin": "https://evil.example"},
                json={"title": "OS"},
            ).status_code == 403

            # 同源 Origin 写请求成功
            ok = client.post(
                "/api/v1/courses",
                headers={"Origin": "http://testserver"},
                json={"title": "OS"},
            )
            assert ok.status_code == 201

            # 退出登录撤销数据库会话并清除 Cookie
            out = client.delete("/api/v1/sessions/current", headers={"Origin": "http://testserver"})
            assert out.status_code == 204
            assert client.get("/api/v1/sessions/current").status_code == 401

            # 重放旧 Cookie 也必须 401（服务端已撤销）
            client.cookies.set("review_session", saved_cookie)
            replay = client.get("/api/v1/sessions/current")
            assert replay.status_code == 401
    finally:
        db.close()


def test_static_workspace_exposes_signup_and_cookie_bootstrap(tmp_path):
    app, db, _ = _make_app(tmp_path / "static")
    try:
        with TestClient(app) as client:
            html = client.get("/").text
            api_js = client.get("/assets/api.js").text
            ws_js = client.get("/assets/workspace.js").text
            assert 'id="signup-form"' in html
            assert 'pattern="[A-Za-z0-9_.\\-]{3,64}"' in html
            assert 'credentials: "same-origin"' in api_js
            assert "/auth-config" in ws_js
            assert "/sessions/current" in ws_js
            assert "/sessions?transport=cookie" in ws_js
    finally:
        db.close()


def test_codex_review_regressions_edge_security_and_precedence(tmp_path):
    # 1) closed 模式即使请求体非法也必须直接返回 404（非 422）
    app_closed, db_closed, _ = _make_app(tmp_path / "c404", signup_mode="closed")
    try:
        with TestClient(app_closed) as client:
            res = client.post("/api/v1/accounts", json={"username": "x", "password": "1"})
            assert res.status_code == 404
            # Cookie 登录缺 Origin 且请求体非法，必须直接返回 403（非 422）
            c_login = client.post("/api/v1/sessions?transport=cookie", json={"username": "", "password": ""})
            assert c_login.status_code == 403
    finally:
        db_closed.close()

    # 2) 开启注册但 guard=None 时必须 Fail-closed 返回 503
    app_noguard, db_noguard, _ = _make_app(tmp_path / "ng", signup_mode="open", guard=None)
    try:
        with TestClient(app_noguard) as client:
            res = client.post("/api/v1/accounts", json={"username": "no_guard", "password": "password1234"})
            assert res.status_code == 503
    finally:
        db_noguard.close()

    # 3) Bearer 退出绝不能清除独立的 Cookie 会话
    app_b, db_b, _ = _make_app(tmp_path / "bearer_logout")
    try:
        with TestClient(app_b, base_url="http://testserver") as client:
            c_res = client.post(
                "/api/v1/sessions?transport=cookie",
                headers={"Origin": "http://testserver"},
                json={"username": "alice", "password": "alice-test-password"},
            )
            assert c_res.status_code == 201
            b_res = client.post("/api/v1/sessions", json={"username": "alice", "password": "alice-test-password"})
            bearer_token = b_res.json()["token"]
            out = client.delete("/api/v1/sessions/current", headers={"Authorization": f"Bearer {bearer_token}"})
            assert out.status_code == 204
            assert "review_session=" not in out.headers.get("set-cookie", "")
            # Cookie 会话仍然有效
            assert client.get("/api/v1/sessions/current").status_code == 200
    finally:
        db_b.close()

    # 4) public_origin 带默认端口 :443 时能正确规范化匹配浏览器 Origin
    app_norm, db_norm, _ = _make_app(
        tmp_path / "norm", cookie_secure=True, public_origin="https://review.example.com:443/",
    )
    try:
        with TestClient(app_norm, base_url="https://review.example.com") as client:
            res = client.post(
                "/api/v1/sessions?transport=cookie",
                headers={"Origin": "https://review.example.com"},
                json={"username": "alice", "password": "alice-test-password"},
            )
            assert res.status_code == 201
    finally:
        db_norm.close()

    # 5) 邀请码超过 256 字符启动时拒绝
    with pytest.raises(ValueError, match="256"):
        _make_app(tmp_path / "long_inv", signup_mode="invite", signup_invite_code="A" * 257)
