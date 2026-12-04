---
status: current
verified: e2d7512
---

# 007 · 账号注册与持久化会话闭环 — 任务清单（Tasks）

- [x] **T1**：同步主干并创建 `feat/007-account-signup-session` 分支，核查 `accounts.username` 唯一约束与限流基础设施。
- [x] **T2**：编写并独立提交 `007` 规格套件（`clarify` / `spec` / `design` / `tasks`）与 `ADR 0010`。
- [ ] **T3**：先编写并独立提交 `tests/service/test_account_signup_session.py` 红灯测试（覆盖 `AC-1..AC-6`）。
- [ ] **T4**：最小实现后端配置、限流扩展、账号注册、Cookie 会话、422 脱敏与前端登录/注册/刷新恢复闭环，全量门禁转绿。
- [ ] **T5**：送交 Codex 进行异构代码盲审，按红灯复现→修复→复审闭环，记录 `review.md`。
- [ ] **T6**：更新文档索引与路线图，推送分支并按模板交付 PR 说明。
