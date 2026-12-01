---
status: current
verified: 8e74014
---

# 003 实施任务与 TDD 追踪

拆分原则：保持单 PR 业务代码净改动在 400 行以内（实测 10 个生产/配置文件 `+318 / -7` 行），先提交失败验收测试（Red），再最小实现转绿（Green）。

| 任务 ID | 关联 AC | 目标模块 / 文件 | 验收测试函数名 | 红灯证据（提交 SHA / 失败原因） | 绿灯提交 SHA | 状态 |
|---|---|---|---|---|---|---|
| T1 | AC-1, AC-2 | `app/infrastructure/cache_store.py`, `app/study/service.py` | `test_kb_cache_hits_across_instances_expires_and_enforces_owner` | `dde2273`: `ModuleNotFoundError: No module named 'app.infrastructure.cache_store'` | `8e74014` | `[x]` |
| T2 | AC-3 | `app/infrastructure/cache_store.py`, `app/api/service_routes.py`, `app/api/study_routes.py` | `test_sliding_window_rate_limits_write_routes_with_retry_after` | `dde2273`: 同上（未接入滑动窗口限流守卫） | `8e74014` | `[x]` |
| T3 | AC-4, AC-5 | `app/infrastructure/service_config.py`, `app/infrastructure/service_runtime.py`, `deploy/compose.yaml` | `test_cache_failure_falls_back_to_objects_and_respects_fail_mode`、`test_real_redis_sliding_window_and_ttl` | `dde2273`: 同上（未实现分级降级与 Redis Lua 脚本） | `8e74014` | `[x]` |

## 验证收尾清单
- [x] 全部 AC 已回填红绿提交证据（`dde2273` → `8e74014`）
- [x] `ruff check .`、`python -m scripts.check_docs`、`python -m pytest -q`（322 通过，含隔离 `redis:7-alpine` 实测）、`node tests/test_coverage_ui.js` 全部通过
- [x] 完成 [review.md](review.md) 与 [验收记录](../../runbooks/service-verification.md) 更新
