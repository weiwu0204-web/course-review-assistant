---
status: current
verified: 921c9a2
---

# 004 代码审查记录

- **分支**：`feat/004-byok-credentials`
- **审查提交范围**：`e8dd49b..921c9a2`（后端与配置 `+383 / -46` 行，另含服务工作台 HTML/JS `+81 / -1` 行，合计 `+464 / -47` 行）

## 1. 验收标准核对

| AC 编号 | 对应测试 | 验证层级 | 是否满足 |
|---|---|---|---|
| AC-1 | `test_api_key_encrypted_at_rest_masked_in_api_and_bound_to_owner` | SQLite 底层行检查 + HTTP 响应脱敏断言 | ✅ |
| AC-2 | `test_api_key_encrypted_at_rest_masked_in_api_and_bound_to_owner` | 跨账号读取隔离 + SQL 层密文硬拷贝移植攻击被 AEAD 拦截（`503`） | ✅ |
| AC-3 | `test_per_user_key_drives_study_and_worker_and_clear_stops_queued_jobs` | 替身模型捕获参数断言 + 排队中途 `DELETE` 清除 Key 止损断言 | ✅ |
| AC-4 | `test_per_user_key_drives_study_and_worker_and_clear_stops_queued_jobs` | `byok` 模式未绑定 Key 提交/提问立即拦截（`422`） | ✅ |
| AC-5 | `test_v0003_append_migration_preserves_legacy_readiness_and_ui_assets` | 增量迁移兼容断言 + 静态资源与 `node --check` 语法检查 | ✅ |

## 2. 架构与安全不变量核查
- [x] **归属隔离与防移植**：`PUT/GET/DELETE /api/v1/model-settings` 均从认证会话派生 `owner`；`AESGCM` 将 `owner_id` 作为附加认证数据（AAD），跨账号复制密文无法通过解密校验；Worker 从数据库 `batches.owner_id` 获取任务归属人，不信任客户端传参。
- [x] **事务与推流边界**：凭据读写使用独立短事务；`study_routes.py` 在构造 `StreamingResponse` 之前同步执行 `study.ask` 入口凭据解析，使 `422 / 503` 能以标准 HTTP 状态码返回而非在 SSE 半途中断；明文 Key 不进缓存、不落盘、不写日志。
- [x] **模块方向**：`credentials.py` 位于 `app/infrastructure/`，可被 API、`StudyService` 与 `Worker` 共同单向依赖，`tests/test_architecture.py` 通过。
- [x] **新依赖与副作用**：复用既有数据库驱动链中的 `cryptography`，**零新增第三方依赖**；桌面版 `user_config.py` 未做任何修改。
- [x] **被删除的代码**：逐段核查全部 47 行删除，主要为 `app/worker/generator.py` 将原内联 `demo` 闭包提取为模块级辅助函数 `_demo_result` 以供按用户回退复用，以及 `Worker` 兼容旧 4 参数测试函数的签名适配，无任何已有保护逻辑被删减。

## 3. 发现的问题与处置
- 联调前核对既有测试 `tests/service/test_study.py` 发现其对 `service_migrations` 表断言了固定列表 `== [2]`；引入 `v0003` 追加版本 `3` 后，已将该处断言更新为检查 `2 in ...`，符合仅追加迁移登记表的设计本意。
- 规模说明：因用户确认同步包含浏览器工作台设置面板（`+81` 行静态 HTML/JS），整笔提交略超 400 行参考线（后端逻辑本身 383 行），前后端同属单一端到端小特性，保持同一 PR 便于完整验收。

## 4. 规则沉淀（防再犯检查）
- 本次发现的问题是否已在历史中出现 ≥ 2 次？
  - [x] 否，无需新增全局禁区规则。
