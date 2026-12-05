---
status: current
verified: 0beb185
---

# 008 · 课程工作台界面重组与按课程任务查询 — 任务清单（Tasks）

- [x] **T1**：同步主干至 `0beb185` 并创建 `feat/008-course-workspace-ux` 分支。
- [x] **T2**：编写并独立提交 `008` 规格套件（`clarify` / `spec` / `design` / `tasks`）并更新 `docs/README.md`。
- [ ] **T3**：先编写并独立提交 `tests/service/test_course_workspace_ux.py` 红灯测试（覆盖 `AC-1..AC-5`）。
- [ ] **T4**：最小实现后端 `GET /api/v1/courses/{course}/batches` 与前端三视图重组、弹窗设置、选材联动、轮询/SSE/429 生命周期，跑通全量门禁。
- [ ] **T5**：送交 Codex 进行异构代码盲审，按红灯复现→修复→全量转绿闭环并记录 `review.md`。
- [ ] **T6**：更新路线图与文档索引，推送分支并按模板交付 PR 说明。
