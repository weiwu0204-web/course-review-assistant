---
status: current
verified: 223b992
---

# 008 · 课程工作台界面重组与按课程任务查询 — 异构代码审查与验证记录

## 1. TDD 与独立提交留痕
1. `5b77bd3` — `docs(008): add clarify, spec, design, and tasks for course workspace UX`（纯规格文档先行）
2. `f0331b1` — `test(008): AC-1..AC-5 red tests for course batches endpoint and workspace UX`（3/3 红灯确认）
3. `8b47b97` — `feat(008): add per-course batches endpoint and reorganize workspace into three-tab UX`（最小实现转绿）
4. `c3f6b42` — `test(008): reproduce Codex review findings on batch limit, list ordering, Retry-After date, and dialog draft`（盲审红灯复现）
5. `223b992` — `fix(008): address Codex review findings on poll recovery, list races, SSE stop, Retry-After date, and dialog draft`（闭环修复转绿）

## 2. Codex 异构代码盲审（`gpt-6.2-sol` / `max`）结论与闭环
- **后端契约核对**：`GET /api/v1/courses/{course}/batches` 归属隔离（`404`）、跨课程 >100 任务不截断、单次 `IN` 无 N+1 聚合、`_batch_status` 与详情口径一致及旧 `/batches` 兼容性均一次性通过。
- **P0（阻断级）**：无。
- **P1（共 7 项，全部已修复）**：
  1. 切换任务/切回手册时未能恢复刷新或保留旧任务明细 → 切换时立即清空旧详情、先登记 `pendingPoll` 并用 `AbortController` 取消前序请求。
  2. 同课程旧批次列表响应覆盖刚创建的新任务 → `loadBatches` 引入独立请求序号 `listSeq`，响应到达后再读当前选中项。
  3. 单课程第 51–100 条任务失去入口 → 前端显式请求 `limit=100`，恢复完整可访问范围。
  4. 建库完成后列表刷新中断正在进行的 SSE 问答 → 若 `asking` 进行中且当前库仍在列表中，保留当前流与选中项。
  5. 回答完成后挂起历史请求仍占用「停止生成」按钮 → 收到 `done` 事件立即释放生成态与按钮，完成态优先于后续中止。
  6. 旧账号保存模型 Key 回调关闭新账号设置弹窗 → `await refreshModelSettings` 后再次校验 `session === expected`。
  7. `429` 漏报 HTTP-date 与 `0` 秒 `Retry-After` → 新增 `parseRetryAfter()` 同时支持安全整数秒、`0` 秒与 HTTP-date 解析并通过 Node 单元测试。
- **P2（全部闭环）**：批次详情同步刷新下拉项状态与完成数；选材摘要按 `Set` 插入顺序与提交顺序对齐；`<dialog>` 的 `close` 事件自动清空未保存的 API Key 密码草稿。

## 3. 全量门禁验证结果（`223b992`）
- `node --input-type=module`（`parseRetryAfter` 单元测试）：通过
- `ruff check .`：`All checks passed!`
- `python -m scripts.check_docs`：文档状态标签与相对链接检查全部通过
- `python -m pytest -q`：`342 passed, 11 skipped`（零警告）
- `node tests/test_coverage_ui.js`：全部通过
