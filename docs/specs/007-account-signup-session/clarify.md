---
status: current
verified: e2d7512
---

# 007 · 账号注册与持久化会话闭环 — 需求澄清（Clarify）

## 1. 背景与痛点
1. 服务版目前仅支持后台 CLI 建号，网页端无自助注册入口，新用户无法自助体验。
2. 前端 [api.js](../../../app/static/service/api.js) 将会话 `token` 仅保存在内存变量中，用户按 F5 刷新页面即丢失登录态并被迫重新登录。

## 2. 已确认边界（与项目负责人拍板）
| 问题 | 确认结论 |
|---|---|
| 注册门槛模式 | 支持三档配置 `PPT_SERVICE_SIGNUP_MODE`：`closed`（默认关闭防公网误暴露）/ `invite`（邀请码注册）/ `open`（开放自由注册，便于本地预览）。 |
| 新注册密码长度 | 最短 **8 位**，最长 **256 位**（登录接口保持对既有账号的向后兼容）。 |
| 会话持久化机制 | 浏览器端采用同源 `HttpOnly; SameSite=Lax` Cookie + `GET /api/v1/sessions/current` 恢复登录态；`POST /api/v1/sessions` 默认保留原有 Bearer JSON 契约，浏览器通过 `?transport=cookie` 显式启用 Cookie。 |
| 邀请码校验方式 | 服务端配置 `PPT_SERVICE_SIGNUP_INVITE_CODE`，运行时存 SHA-256 摘要并使用 `hmac.compare_digest` 恒定时间比对。 |
| 注册结果行为 | 注册成功返回 `201`（不隐式签发会话），前端切回登录表单并预填用户名、清空密码，由登录接口统一签发会话。 |

## 3. Non-goals（本期不做）
- 不做邮箱/短信验证码、找回密码、OAuth 第三方登录或角色权限系统（RBAC）。
- 不做多邀请码管理后台或数据库表迁移（复用既有 `accounts.username` 唯一约束与 `sessions` 表）。
- 不在本期重构工作台主界面布局（留待 `008` 专项推进）。
