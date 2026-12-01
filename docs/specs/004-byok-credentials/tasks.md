---
status: current
verified: 921c9a2
---

# 004 实施任务与 TDD 追踪

拆分原则：后端改动 `+383 / -46` 行（连同静态工作台表单合计 `+464 / -47` 行），先提交失败验收测试（Red），再最小实现转绿（Green）。

| 任务 ID | 关联 AC | 目标模块 / 文件 | 验收测试函数名 | 红灯证据（提交 SHA / 失败原因） | 绿灯提交 SHA | 状态 |
|---|---|---|---|---|---|---|
| T1 | AC-1, AC-2 | `migrations/v0003.py`, `app/infrastructure/credentials.py`, `app/api/service_routes.py` | `test_api_key_encrypted_at_rest_masked_in_api_and_bound_to_owner` | `e542148`: `ModuleNotFoundError: No module named 'app.infrastructure.credentials'` | `921c9a2` | `[x]` |
| T2 | AC-3, AC-4 | `app/generation/queue.py`, `app/worker/generator.py`, `app/study/service.py` | `test_per_user_key_drives_study_and_worker_and_clear_stops_queued_jobs` | `e542148`: 同上（未接入按 `owner_id` 实时凭据解析与止损） | `921c9a2` | `[x]` |
| T3 | AC-5 | `app/infrastructure/database.py`, `app/static/service/*` | `test_v0003_append_migration_preserves_legacy_readiness_and_ui_assets` | `e542148`: 同上（未接入 `v0003` 增量表与工作台表单） | `921c9a2` | `[x]` |

## 验证收尾清单
- [x] 全部 AC 已回填红绿提交证据（`e542148` → `921c9a2`）
- [x] `ruff check .`、`python -m scripts.check_docs`、`python -m pytest -q`（324 通过）、`node tests/test_coverage_ui.js` 及 `node --check app/static/service/workspace.js` 全部通过
- [x] 完成 [review.md](review.md) 与 [验收记录](../../runbooks/service-verification.md) 更新
