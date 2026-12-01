---
status: current
verified: 255d33e
---

# 003 技术方案：Redis 知识库热点缓存与关键接口限流

## 1. 模块改动边界
- **新增模块**：`app/infrastructure/cache_store.py`（定义统一缓存/限流协议，提供内存替身 `MemoryCacheBackend`、Redis 实现 `RedisCacheBackend` 及带分级降级的门面 `ServiceGuard`）。
- **允许修改模块**：
  - `app/infrastructure/service_config.py`、`app/infrastructure/service_runtime.py`：增加缓存后端与限流阈值配置及客户端构造。
  - `app/courses/service.py`：`ServiceError` 支持可选 `headers`（用于携带 `Retry-After`）。
  - `app/study/service.py`：`StudyService.load` 在完成 `owner` 数据库校验后接入 Cache-Aside 字节缓存与异常回源。
  - `app/api/service_routes.py`、`app/api/study_routes.py`、`app/service_main.py`：在登录、批任务提交/重试与问答路由接入限流守卫。
  - `requirements-service.txt`、`deploy/compose.yaml`、`.service.env.example`：锁定 `redis` 客户端版本并编排内部 `redis:7-alpine` 容器。
- **不触碰模块**：`app/services/**`、`app/worker/**`、`app/generation/**`、`migrations/**`、桌面版路由。

## 2. 接口契约与键空间设计
- **Redis 键命名（统一前缀 `ppt:v1:`）**：
  - 知识库原始分块缓存：`ppt:v1:kb:raw:{object_key}`（值：UTF-8 JSON 字节流，TTL 默认 `1800s`）。因 `object_key`（`knowledge/{kb_id}`）一旦写入对象存储即不可变，**天然无缓存脏写与主动失效问题**。
  - 滑动窗口限流有序集合：`ppt:v1:rl:{scope}:{subject}`（`scope` 取 `login | ask | batch`）。
- **滑动窗口原子限流算法**：
  - `RedisCacheBackend` 使用单次 `EVAL` Lua 脚本执行：`ZREMRANGEBYSCORE` 清理窗口外时间戳 → `ZCARD` 判断当前窗口请求数 → 超限时根据最早未过期成员计算精确 `retry_after` 秒数返回拒绝；未超限时 `ZADD` 当前毫秒时间戳并 `PEXPIRE` 续期窗口。单次网络往返保证严格原子性，且消除固定窗口边界双倍突刺。
  - `MemoryCacheBackend` 使用线程锁 + `collections.deque` 实现完全一致的滑动窗口与可注入时钟（`clock`），使单元测试无需 `sleep` 即可精确测试毫秒级过期。
- **HTTP 错误码与响应头**：
  - 超出限流阈值：`429 Too Many Requests`，响应头 `Retry-After: <正整数秒>`，响应体 `{"detail": "请求过于频繁，请稍后再试"}`。
  - Redis 异常且处于 `Fail-closed`（`generator="model"`）：`503 Service Unavailable`，响应体 `{"detail": "限流服务暂不可用，已暂停模型调用"}`。

## 3. 数据归属与事务边界
- **先鉴权后读缓存（严防越权旁路）**：`StudyService.load(owner, kb_id)` 必须**先**在数据库执行 `self._base(owner, kb_id)` 确认该知识库归属当前 `owner`，通过后才用 `row["object_key"]` 查询缓存。任何跨账号或未登录请求在碰触缓存前即被 `404` / `401` 拦截。
- **短事务隔离**：Redis 读写与对象存储回源均发生在数据库 `connect()` 短查询结束之后，绝不在数据库事务内等待网络缓存。

## 4. 故障降级与回滚方案
- **客户端快速失败**：`redis.Redis` 配置 `socket_connect_timeout=1.0`、`socket_timeout=1.0`，避免 Redis 挂死时阻塞 API 工作线程。
- **回滚步骤**：由于不涉及任何 MySQL 表迁移或对象存储格式变更，若线上出现异常，可直接将 `PPT_SERVICE_CACHE_BACKEND` 切回 `memory` 重启 API，或按运行手册切回 `service/preview-0.1.1` 镜像，用户课程与历史数据零损失。

## 5. 测试策略与关联决策
- **替身契约测试（默认 CI 必跑）**：在 `tests/service/test_cache_and_ratelimit.py` 中使用可拨快时钟的 `MemoryCacheBackend` 与故障注入替身，逐条验证 `AC-1..AC-5`（含双 API 实例共享缓存、跨账号 404、滑动窗口边界恢复、`demo` Fail-open vs `model` Fail-closed）。
- **真实 Redis 集成测试（条件启用）**：当设置环境变量 `PPT_TEST_REDIS_URL` 时，针对真实 Redis 实例运行 Lua 滑动窗口并发计数与 TTL 过期实测。
- **关联 ADR**：[ADR 0006：引入 Redis 承担不可变知识库缓存与滑动窗口限流及分级降级](../../decisions/0006-redis-cache-and-degradation.md)。
