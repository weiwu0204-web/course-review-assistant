---
status: current
verified: 223b992
---

# 008 · 课程工作台界面重组与按课程任务查询 — 任务清单（Tasks）

- [x] **T1**：同步主干至 `0beb185` 并创建 `feat/008-course-workspace-ux` 分支。
- [x] **T2**：编写并独立提交 `008` 规格套件（`clarify` / `spec` / `design` / `tasks`）并更新 `docs/README.md`（`5b77bd3`）。
- [x] **T3**：先编写并独立提交 `tests/service/test_course_workspace_ux.py` 红灯测试（`f0331b1`）。
- [x] **T4**：最小实现后端 `GET /api/v1/courses/{course}/batches` 与前端三视图重组、弹窗设置、选材联动、轮询/SSE/429 生命周期，跑通全量门禁（`8b47b97`）。
- [x] **T5**：送交 Codex 进行异构代码盲审，按红灯复现（`c3f6b42`）→修复（`223b992`）闭环并记录 `review.md`。
- [x] **T6**：更新路线图与文档索引，推送分支并按模板交付 PR 说明。
