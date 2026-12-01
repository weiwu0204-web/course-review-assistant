---
status: current
verified: 0ba5198
---

# 005 实施任务与 TDD 追踪

拆分原则：业务净改动 `+325 / -17` 行（净增 `308` 行，处于 150–350 行目标区间内），先提交失败验收测试（Red），再最小实现转绿（Green）。

| 任务 ID | 关联 AC | 目标模块 / 文件 | 验收测试函数名 | 红灯证据（提交 SHA / 失败原因） | 绿灯提交 SHA | 状态 |
|---|---|---|---|---|---|---|
| T1 | AC-4 | `app/infrastructure/object_store.py` | `test_local_and_paginated_s3_list_objects_consistently` | `ce5d9c3`: `AssertionError: hasattr(object_store, 'StoredObject') is False` | `0ba5198` | `[x]` |
| T2 | AC-1, AC-2, AC-3 | `app/infrastructure/maintenance.py`, `scripts/service_admin.py` | `test_reconcile_protects_referenced_and_recent_deletes_old_orphans_with_limit`, `test_reconcile_rejects_uninitialized_db_and_ignores_unmanaged_prefixes` | `ce5d9c3`: `ModuleNotFoundError: No module named 'app.infrastructure.maintenance'` | `0ba5198` | `[x]` |
| T3 | AC-5 | `app/infrastructure/maintenance.py`, `scripts/service_admin.py` | `test_inspect_jobs_reports_stalled_and_cli_exit_codes_without_leaking_content` | `ce5d9c3`: `ModuleNotFoundError: No module named 'app.infrastructure.maintenance'` | `0ba5198` | `[x]` |

## 验证收尾清单
- [x] 全部 AC 已回填红绿提交证据（`ce5d9c3` → `0ba5198`）
- [x] `ruff check .`、`python -m scripts.check_docs`、`python -m pytest -q`（329 通过、11 跳过）、`node tests/test_coverage_ui.js` 全部通过
- [x] 完成 [review.md](review.md) 与 [验收记录](../../runbooks/service-verification.md) 更新
