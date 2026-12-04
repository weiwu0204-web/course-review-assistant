---
status: current
verified: de884eb
---

# 007 · 账号注册与持久化会话闭环 — 异构代码审查与验证记录

## 1. TDD 与独立提交留痕
1. `34f2c24` — `docs(007): add clarify, spec, design, tasks, and ADR 0010`（纯规格文档先行）
2. `ffe36d7` — `test(007): AC-1..AC-6 red tests for signup modes and HttpOnly cookie session`（6/6 红灯确认）
3. `aae7357` — `feat(007): implement signup modes, HttpOnly cookie session, and workspace auth flow`（最小实现转绿）
4. `7869769` — `test(007): reproduce Codex review findings on precedence, guard, cookie logout, and origin normalization`（Codex 盲审红灯复现）
5. `de884eb` — `fix(007): address Codex review findings on precedence, guard, cookie logout, origin normalization, and auth races`（闭环修复转绿）

## 2. Codex 异构代码盲审（`gpt-6.2-sol` / `max`）结论与闭环
- **P0（阻断级）**：无。
- **P1（共 9 项，全部已修复并补回归测试）**：
  1. 跨标签页换号时旧工作台仍可见可操作 → 换号确认后先 `resetAccount()` 清空旧工作台再 `enterWorkspace()`。
  2. 迟到的 `/sessions/current` 响应覆盖刚完成的登录 → 引入 `authGen` 代际号丢弃过期恢复/登录响应。
  3. 退出请求断网或 `503` 时 `finally` 误清前端账号 → 仅在 `204` 或 `401`（会话已失效）时清空并广播，故障时保留重试。
  4. Bearer 退出同时清除了独立 Cookie → `delete_cookie()` 严格限定为 `transport == "cookie"`。
  5. `closed` 注册与 Cookie 登录缺 `Origin` 时被 `422` 抢先拦截 → `closed` 模式不注册 `/accounts` 路由；Cookie 登录 `Origin` 校验前置至 `request_rules` 中间件。
  6. `public_origin` 带默认端口 `:443`/`:80` 导致合法同源被拒 → 新增 `_normalize_origin()` 规范化比较与启动校验。
  7. 开启注册但 `guard=None` 绕过限流 → `/accounts` 缺失 `guard` 时直接抛出 `GuardUnavailableError` 返回 `503`。
  8. 代理短链采信最左侧不可信 XFF → 短链回退至可信对端 `request.client.host`。
  9. `IntegrityError` 事后查重可能吞掉非唯一约束错误 → 校验底层异常为 `username` 唯一约束冲突后再映射 `409`。
- **P2（共 5 项，全部已修复）**：敏感字段 `422` 固定安全提示文案、注册提交期间 `authGen` 防覆盖登录输入、跨标签页同步改用随机 nonce、`index.html` 用户名正则转义 `-`、邀请码启动长度上限校验（≤ 256）。

## 3. 全量门禁验证结果（`de884eb`）
- `ruff check .`：`All checks passed!`
- `python -m scripts.check_docs`：文档状态标签与相对链接检查全部通过
- `python -m pytest -q`：`339 passed, 11 skipped`（含原有 Bearer 契约与桌面版全量回归，零警告）
- `node tests/test_coverage_ui.js`：全部通过
