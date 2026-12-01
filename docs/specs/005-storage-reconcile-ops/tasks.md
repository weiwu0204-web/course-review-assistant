---
status: current
verified: 61ef260
---

# 005 实施任务与 TDD 追踪

拆分原则：先提交失败验收测试（Red），再最小实现转绿（Green），最后经跨厂商异构模型（Codex `gpt-6.2-sol`）盲审闭环补测加固。

| 任务 ID | 关联 AC | 目标模块 / 文件 | 验收测试函数名 | 红灯证据（提交 SHA / 失败原因） | 绿灯提交 SHA | 状态 |
|---|---|---|---|---|---|---|
| T1 | AC-4 | `app/infrastructure/object_store.py` | `test_local_and_paginated_s3_list_objects_consistently` | `ce5d9c3`: 缺少 `StoredObject`；`6d03cb6`: `materials/m` 非目录前缀返回空列表 | `0ba5198`, `43b86f3`, `61ef260` | `[x]` |
| T2 | AC-1, AC-2, AC-3 | `app/infrastructure/maintenance.py`, `scripts/service_admin.py` | `test_reconcile_protects_referenced_and_recent_deletes_old_orphans_with_limit`, `test_reconcile_rejects_uninitialized_db_and_ignores_unmanaged_prefixes` | `ce5d9c3`: 缺少 `maintenance` 模块；`6d03cb6`: 零匹配异库未拦截、文本缺 `orphan_bytes`、`--grace-seconds 0` 未拦截 | `0ba5198`, `43b86f3`, `61ef260` | `[x]` |
| T3 | AC-5 | `app/infrastructure/maintenance.py`, `scripts/service_admin.py` | `test_inspect_jobs_reports_stalled_and_cli_exit_codes_without_leaking_content` | `ce5d9c3`: 缺少 `maintenance` 模块；`6d03cb6`: `NULL`/空串错误码覆盖少计、参数错误与退出码 `2` 撞码 | `0ba5198`, `43b86f3`, `61ef260` | `[x]` |

## 验证收尾清单
- [x] 全部 AC 及异构盲审发现项均已回填红绿提交证据（`ce5d9c3` → `0ba5198`；异构审查加固 `6d03cb6` → `43b86f3` / `61ef260`）
- [x] `ruff check .`、`python -m scripts.check_docs`、`python -m pytest -q`（329 通过、11 跳过）、`node tests/test_coverage_ui.js` 全部通过
- [x] 完成 [review.md](review.md) 与 [验收记录](../../runbooks/service-verification.md) 更新
