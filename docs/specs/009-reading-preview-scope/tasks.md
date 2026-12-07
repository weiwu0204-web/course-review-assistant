---
status: current
verified: 8b0ec60
---

# 009 · 在线 Markdown 渲染、手册预览与知识库范围筛选 — 任务清单（Tasks）

- [x] **T1**：同步主干至 `8b0ec60` 并创建 `feat/009-reading-preview-scope` 分支，核对 `kb.files` 与 `sources[].name` 契约。
- [x] **T2**：编写并独立提交 `009` 规格套件（`clarify` / `spec` / `design` / `tasks`）并更新 `docs/README.md`。
- [ ] **T3**：先编写并独立提交 `tests/service/test_reading_preview_scope.py` 红灯测试（覆盖 `AC-1..AC-5`）。
- [ ] **T4**：最小实现同源 vendor 白名单、安全 Markdown 渲染模块、手册在线预览、问答 `scope` 筛选与 README 90 秒体验路径，跑通全量门禁与真实 `marked + DOMPurify` XSS 清洗测试。
- [ ] **T5**：送交 Codex 进行异构代码盲审，按红灯复现→修复→全量转绿闭环并记录 `review.md`。
- [ ] **T6**：更新路线图与文档索引，推送分支并按模板交付 PR 说明。
