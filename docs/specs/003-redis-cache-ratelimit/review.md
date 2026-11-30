---
status: current
verified: 8e74014
---

# 003 代码审查记录

- **分支**：`feat/003-redis-cache-ratelimit`
- **审查提交范围**：`424e3cb..8e74014`（生产与配置变更 10 个文件，`+318 / -7` 行，符合 ≤ 400 行约束）

## 1. 验收标准核对

| AC 编号 | 对应测试 | 验证层级 | 是否满足 |
|---|---|---|---|
| AC-1 | `test_kb_cache_hits_across_instances_expires_and_enforces_owner`、`test_real_redis_sliding_window_and_ttl` | 双实例共享内存替身 + 隔离 `redis:7-alpine` 实跑 | ✅ |
| AC-2 | `test_kb_cache_hits_across_instances_expires_and_enforces_owner` | SQLite + 双实例跨账号/未登录/多版本断言 | ✅ |
| AC-3 | `test_sliding_window_rate_limits_write_routes_with_retry_after`、`test_real_redis_sliding_window_and_ttl` | 可拨快时钟滑动窗口测试 + 真实 Redis Lua 原子计数测试 | ✅ |
| AC-4 | `test_cache_failure_falls_back_to_objects_and_respects_fail_mode` | `BrokenCacheBackend` 故障注入（`demo` Fail-open / `model` Fail-closed） | ✅ |
| AC-5 | `test_cache_failure_falls_back_to_objects_and_respects_fail_mode` + `docker compose config -q` | 默认零容器启动检查 + Compose 编排静态校验 | ✅ |

## 2. 架构与安全不变量核查
- [x] **归属隔离**：`StudyService.load` 第 1 行仍执行 `row = self._base(owner, kb_id)`，未登录（`401`）与非归属访问（`404`）均在读取缓存前拦截；缓存键绑定不可变 `row["object_key"]`。
- [x] **事务边界**：数据库 `connect()` 短查询在 `self._base` 返回时已关闭；Redis 读写与对象存储回源均在事务外执行，且 Redis 客户端设置 `1.0s` 连接与读写超时。
- [x] **模块方向**：`cache_store.py` 位于 `app/infrastructure/`，仅抛出基础设施异常（`RateLimitExceeded` / `GuardUnavailableError`），在 `service_routes.py` 边界统一映射为 `429` / `503`，`tests/test_architecture.py` 通过。
- [x] **新依赖与副作用**：`requirements-service.txt` 新增 `redis==8.2.0`（用于生产多实例共享缓存与 Lua 滑动窗口限流），桌面版 `requirements.txt` 零改动。
- [x] **被删除的代码**：逐行核查全部 7 行删除，仅为 `StudyService.__init__`、`StudyService.load`、`study_routes.register`、`service_routes` 挂载与 `service_main.py` 传入可选参数 `guard` 的原签名替换，无任何边界或清理逻辑丢失。

## 3. 发现的问题与处置
- 实现前对照 `test_architecture.py` 发现：若在 `app/infrastructure/cache_store.py` 直接导入 `app.courses.service.ServiceError` 会违反基础设施层禁止反向依赖业务层的规则。已在实现中改为定义基础设施异常并在 `service_routes.py` 统一注册 `@app.exception_handler`。
- 残余风险：`demo` 模式下若 Redis 宕机，防刷限流会降级放行（仅记告警日志）；商业计费 `model` 模式已由 Fail-closed（`503`）兜底保护。

## 4. 规则沉淀（防再犯检查）
- 本次发现的问题是否已在历史中出现 ≥ 2 次？
  - [x] 否，现有 `tests/test_architecture.py` 机制已有效拦截分层反向依赖，无需追加新规则。
