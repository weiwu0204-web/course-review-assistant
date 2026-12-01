---
status: current
verified: 2c836cc
---

# 004 实施任务与 TDD 追踪

拆分原则：单 PR 生产与配置改动控制在 400 行以内，先提交失败验收测试（Red），再最小实现转绿（Green）。

| 任务 ID | 关联 AC | 目标模块 / 文件 | 验收测试函数名 | 红灯证据（提交 SHA / 失败原因） | 绿灯提交 SHA | 状态 |
|---|---|---|---|---|---|---|
| T1 | AC-1, AC-2 | `migrations/v0003.py`, `app/infrastructure/credentials.py`, `app/api/service_routes.py` | `test_api_key_encrypted_at_rest_masked_in_api_and_bound_to_owner` | 待回填 | 待回填 | `[ ]` |
| T2 | AC-3, AC-4 | `app/generation/queue.py`, `app/worker/generator.py`, `app/study/service.py` | `test_per_user_key_drives_study_and_worker_and_clear_stops_queued_jobs` | 待回填 | 待回填 | `[ ]` |
| T3 | AC-5 | `app/infrastructure/database.py`, `app/static/service/*` | `test_v0003_append_migration_preserves_legacy_readiness_and_ui_assets` | 待回填 | 待回填 | `[ ]` |

## 验证收尾清单
- [ ] 全部 AC 已回填红绿提交证据
- [ ] `ruff check .`、`python -m scripts.check_docs`、`python -m pytest -q`、`node tests/test_coverage_ui.js` 及服务前端脚本语法检查全部通过
- [ ] 完成 `review.md` 与验收记录更新
