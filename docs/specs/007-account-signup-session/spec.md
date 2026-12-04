---
status: current
verified: e2d7512
---

# 007 · 账号注册与持久化会话闭环 — 规格说明（Spec）

## 1. 变更分级与影响范围
- **分级**：**L（大改）** — 涉及认证入口、账号创建、浏览器会话传输与 CSRF 边界。
- **双入口隔离**：仅作用于服务版 `app.service_main` / `/api/v1` 与 `app/static/service/`；桌面版 `app.main` 零改动。

## 2. 验收标准（AC）

- **AC-1（注册模式开关与公开配置）**：
  - `GET /api/v1/auth-config` 返回 `{"signup_mode": "closed"|"invite"|"open"}` 且带 `Cache-Control: no-store`。
  - `closed` 模式下 `POST /api/v1/accounts` 直接返回 `404`。
  - `invite` 模式下邀请码错误或缺失返回 `403`，正确邀请码允许注册返回 `201`。
  - `open` 模式下无需邀请码即可注册返回 `201`。
  - 启动校验：`signup_mode="invite"` 但未提供非空 `signup_invite_code` 时拒绝启动（抛出 `ValueError`）。

- **AC-2（先限流后哈希与 Fail-closed 保护）**：
  - `POST /api/v1/accounts` 在校验邀请码和执行 `scrypt` 密码哈希之前，依次执行按客户端 IP（`signup`）和全局（`signup_global`）滑动窗口限流；超限返回 `429` + `Retry-After`。
  - 限流后端不可用时，注册接口**始终 Fail-closed 返回 `503`**（不受 `demo` 模式 Fail-open 影响）。

- **AC-3（输入校验、并发唯一性与 422 脱敏）**：
  - 用户名匹配 `^[A-Za-z0-9_.-]{3,64}$`，服务端统一小写；密码长度 `8..256`。
  - 并发注册相同用户名（含大小写差异）时，依托数据库唯一约束保证一条返回 `201`，另一条返回 `409`。
  - 请求体校验失败返回 `422` 时，响应体**绝不回显**请求中的 `input` 明文（防止密码、邀请码、个人 API Key 泄露）。

- **AC-4（HttpOnly Cookie 会话与 Bearer 100% 兼容）**：
  - `POST /api/v1/sessions` 默认返回原有 Bearer JSON；`POST /api/v1/sessions?transport=cookie` 校验 `Origin` 后通过 `Set-Cookie`（`HttpOnly; SameSite=Lax; Path=/`，`cookie_secure=True` 时使用 `__Host-review_session` + `Secure`）下发令牌，JSON 不含 `token`。
  - `GET /api/v1/sessions/current` 返回 `{"username": ..., "expires_at": ...}`，供页面刷新恢复登录态。
  - 携带 `Authorization` 头时严格按 Bearer 校验，无效直接 `401` 且绝不静默回退 Cookie。

- **AC-5（Cookie 写请求 Origin CSRF 校验与退出清 Cookie）**：
  - 仅凭 Cookie 认证的写请求（`POST/PUT/PATCH/DELETE`）及 Cookie 模式登录必须校验 `Origin` 与允许源精确匹配，缺失或不匹配返回 `403`。
  - `DELETE /api/v1/sessions/current` 撤销服务端会话并在 Cookie 模式下清除 Cookie；旧 Cookie 立即失效。

- **AC-6（服务版登录/注册页面闭环）**：
  - 页面启动先调用 `/auth-config` 与 `/sessions/current`，已登录直接进入工作台（F5 不掉登录）。
  - 注册开关开启时可切换注册表单，注册成功后切回登录并预填用户名；跨标签页退出/登录通过不含令牌的信号触发身份同步。
