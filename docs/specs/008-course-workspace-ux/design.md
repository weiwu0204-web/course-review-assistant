---
status: current
verified: 0beb185
---

# 008 · 课程工作台界面重组与按课程任务查询 — 技术方案（Design）

## 1. 后端按课程批次查询（无 N+1）
- `app/courses/service.py`：
  - 提取静态方法 `ReviewService._batch_status(states: set[str]) -> str`，由 `batch()` 与 `list_course_batches()` 共用。
  - 新增 `list_course_batches(self, owner: str, course: str, limit: int = 50) -> list[dict]`：
    1. 在同一只读连接内先调 `self._course(conn, owner, course)` 校验归属（失败 `404`）。
    2. 查询 `batches` 中 `owner_id == owner AND course_id == course`，按 `(created_at DESC, id DESC)` 排序截断 `limit`。
    3. 若结果非空，单次查询 `SELECT batch_id, status FROM jobs WHERE batch_id IN (...)` 聚合每批次的 `status`、`job_count`、`done_count`、`failed_count`（若异常空任务列表回退 `"failed"`）。
- `app/api/service_routes.py`：
  - 新增 `@api.get("/courses/{course}/batches")`，参数 `course: Id`、`limit: Annotated[int, Query(ge=1, le=100)] = 50`，依赖 `current_owner`。

## 2. 前端信息架构与交互（`app/static/service/`）
- `index.html` & `workspace.css`（版本升至 `?v=0.6`）：
  - 顶栏增加 `#open-settings` 按钮（含状态徽章）和原生 `<dialog id="settings-dialog">` 承载 `#model-form` 与 `#clear-model-key`。
  - 工作台顶部保留轻量 `#byok-banner`（仅 `byok_unconfigured` 时显示，带“配置个人 Key”按钮）与精简课程条（当前课程切换 + 统计 + 折叠式新建课程）。
  - 课程工作区拆分为 `#workspace-tabs`（`资料库` / `复习手册` / `课件问答`）与 3 个视图面板 `#panel-materials` / `#panel-handbook` / `#panel-study`。
  - `#panel-materials` 分组展示 `#courseware-list` 与 `#exam-list`，提供全选/清空按钮及 `#selection-bar`（显示已选课件数并一键跳转到手册生成或知识库构建）。
  - `#panel-handbook` 默认展示历史任务与详情，折叠 `<details id="new-batch-box">` 承载新建手册表单（选定试题时才显示 `#exam-mode-wrap`，高级项收进 `<details>`）。
  - `#panel-study` 顶部为知识库选择、选材建库入口与提问表单（含 `#stop-ask` 停止按钮），下方两栏分别展示主回答与参考课件/历史记录。
- `api.js`：解析 `429` 响应头 `Retry-After`，拼入用户可见提示文案。
- `handbook.js`：改为请求 `/courses/${courseId}/batches?limit=50` 并渲染状态徽章；提供 `setHandbookVisible(visible)` 与 `visibilitychange` 监听，实现切走暂停轮询、切回立即刷新。
- `study.js`：刷新知识库列表保留原选中项且不误触发 `selectBase` 中断正在进行的 SSE 流；提供 `stopAsk()` 按钮逻辑并保留已输出片段。
- `workspace.js`：维护当前 `activeTab`、共享选材摘要同步、原生弹窗开关与三视图联动。

## 3. 兼容性与回滚
- 零数据库变更、零新增依赖、零桌面版改动；旧 `GET /api/v1/batches` 保持不变，可直接 Revert PR 回滚。
