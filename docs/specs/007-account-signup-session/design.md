---
status: current
verified: e2d7512
---

# 007 · 账号注册与持久化会话闭环 — 技术方案（Design）

## 1. 配置与运行时组装
- `app/infrastructure/service_config.py` 新增服务版配置：
  - `signup_mode: Literal["closed", "invite", "open"] = "closed"`
  - `signup_invite_code: SecretStr | None = None`
  - `rate_limit_signup: int = 5`、`rate_limit_signup_global: int = 30`
  - `cookie_secure: bool = False`、`public_origin: str | None = None`、`trusted_proxy_hops: int = 0`
- `app/service_main.py::create_app` 在 `signup_mode == "invite"` 时校验 `signup_invite_code` 非空，透传配置至 `create_service_app`。

## 2. 限流扩展（`app/infrastructure/cache_store.py`）
- `RateScope` 扩展为 `Literal["login", "ask", "batch", "signup", "signup_global"]`。
- `RatePolicy` 增加 `signup: int = 5` 与 `signup_global: int = 30`。
- `ServiceGuard.check_rate(scope, subject, *, fail_closed: bool | None = None)` 支持按路由覆写 Fail-closed，使注册接口在限流不可用时始终返回 `503`。

## 3. 账号与会话服务（`app/courses/service.py`）
- 新增 `ReviewService.register(username: str, password: str) -> dict`：
  - 统一 `normalized = username.lower()`，先算 `password_hash(password)` 再执行单条 `INSERT INTO accounts`。
  - 捕获 `IntegrityError` 后查询 `accounts.username == normalized`，确认为重名则返回 `ServiceError(409, "账号已存在")`，否则重抛原异常。
- 新增 `ReviewService.session_info(token: str | None) -> dict`：
  - 校验令牌格式与有效期，联表 `sessions JOIN accounts` 返回 `{"owner_id", "username", "expires_at"}`，未命中抛出 `401`。

## 4. 路由与安全边界（`app/api/service_routes.py`）
- **422 脱敏**：新增 `@app.exception_handler(RequestValidationError)`，过滤每条错误的 `input` 与非安全上下文，仅保留 `loc`、`msg`、`type`。
- **客户端 IP 提取**：`trusted_proxy_hops == 0` 直接取 `request.client.host`；`> 0` 时从 `X-Forwarded-For` 右侧按跳数取可信客户端 IP。
- **Cookie 与 Origin 校验**：
  - Cookie 名称：`__Host-review_session`（`cookie_secure=True`）或 `review_session`（本地 HTTP）。
  - 允许源：优先 `public_origin.rstrip("/")`，否则由当前请求的 `url.scheme` 与 `Host` 头组成同源基准。
  - `current_session(request, creds)`：存在 `Authorization` 头时严格走 Bearer；否则读 Cookie，且对 `POST/PUT/PATCH/DELETE` 强制校验 `Origin` 精确匹配（失败返回 `403`）。
- **新增接口**：`GET /api/v1/auth-config`、`POST /api/v1/accounts`、`GET /api/v1/sessions/current`；增强 `POST /api/v1/sessions?transport=cookie` 与 `DELETE /api/v1/sessions/current`。

## 5. 前端改造（`app/static/service/`）
- `api.js`：移除内存 `token`，所有 `fetch` 携带 `credentials: "same-origin"`。
- `index.html` / `workspace.css`：登录卡片增加登录/注册切换与注册表单（确认密码、条件显示的邀请码）。
- `workspace.js`：启动时并行获取 `/auth-config` 与恢复 `/sessions/current`；登录改用 `?transport=cookie`；注册成功切回登录并预填账号；通过 `localStorage` 时间戳事件跨标签页同步会话变更。

## 6. 兼容性与回滚
- 零数据库表结构变更，零桌面版改动，原有 `Authorization: Bearer` 客户端与测试 100% 兼容。
- 回滚只需将 `PPT_SERVICE_SIGNUP_MODE` 保持 `closed` 或回退代码提交。
