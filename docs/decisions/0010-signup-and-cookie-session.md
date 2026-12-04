---
status: current
verified: e2d7512
---

# ADR 0010：可开关自助注册与双传输（Bearer + HttpOnly Cookie）会话架构

## 背景
服务版此前仅支持管理员 CLI 创建账号，且前端将 Bearer 令牌存在内存变量中，刷新页面即丢失登录态。同时，后续工作台将引入在线 Markdown 渲染，浏览器侧凭证若存入 `localStorage`/`sessionStorage`，一旦发生 XSS 将面临令牌被窃取并离线重放的风险。

## 决策
1. **三档注册开关（默认 `closed`）**：支持 `closed` / `invite` / `open`，避免公网部署误暴露；`invite` 模式以 SHA-256 摘要 + `hmac.compare_digest` 校验邀请码；注册接口在密码哈希前执行 IP + 全局双重滑动窗口限流且始终 Fail-closed。
2. **双传输会话兼容**：`POST /api/v1/sessions` 默认保持原 Bearer JSON 契约，浏览器通过 `?transport=cookie` 显式下发 `HttpOnly; SameSite=Lax` Cookie（HTTPS 启用 `__Host-review_session` + `Secure`），配合 `GET /api/v1/sessions/current` 实现刷新无感恢复。
3. **严格鉴权隔离与 CSRF 防护**：携带 `Authorization` 头时绝不回退 Cookie；仅凭 Cookie 认证的写请求和 Cookie 登录必须校验 `Origin` 精确匹配允许源。
4. **422 校验错误脱敏**：统一移除 Pydantic 校验错误体中的 `input` 原文，避免密码、邀请码和 BYOK API Key 在异常响应中回显。

## 影响
- 零数据库迁移，100% 兼容既有 Bearer API 客户端与测试，桌面版零影响。
- 为后续 `008` 工作台重构与 `009` 在线 Markdown 渲染奠定更安全的浏览器会话底座。
