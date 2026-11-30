---
status: current
verified: 255d33e
---

# 003 实施任务与 TDD 追踪

拆分原则：保持单 PR 业务代码净改动在 200 行左右，先提交失败验收测试（Red），再最小实现转绿（Green）。

| 任务 ID | 关联 AC | 目标模块 / 文件 | 验收测试函数名 | 红灯证据（提交 SHA / 失败原因） | 绿灯提交 SHA | 状态 |
|---|---|---|---|---|---|---|
| T1 | AC-1, AC-2 | `app/infrastructure/cache_store.py`, `app/study/service.py` | `test_kb_cache_hits_across_instances_expires_and_enforces_owner` | 待回填 | 待回填 | `[ ]` |
| T2 | AC-3 | `app/infrastructure/cache_store.py`, `app/api/service_routes.py`, `app/api/study_routes.py` | `test_sliding_window_rate_limits_write_routes_with_retry_after` | 待回填 | 待回填 | `[ ]` |
| T3 | AC-4, AC-5 | `app/infrastructure/service_config.py`, `app/infrastructure/service_runtime.py`, `deploy/compose.yaml` | `test_cache_failure_falls_back_to_objects_and_respects_fail_mode` | 待回填 | 待回填 | `[ ]` |

## 验证收尾清单
- [ ] 全部 AC 已回填红绿提交证据
- [ ] `ruff check .`、`python -m scripts.check_docs`、`python -m pytest -q`、`node tests/test_coverage_ui.js` 全部通过
- [ ] 完成 `review.md` 与验收记录更新
