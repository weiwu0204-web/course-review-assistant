---
status: current
verified: 2c836cc
---

# 004 技术方案：多账号独立加密托管与调用 API Key（BYOK）

## 1. 模块改动边界
- **新增模块**：
  - `migrations/v0003.py`：定义 `account_credentials` 表。
  - `app/infrastructure/credentials.py`：封装 `CredentialBox`（AES-256-GCM AEAD 加解密）、`mask_api_key` 与 `CredentialStore`（服务商目录、数据库短事务读写、运行时 `Settings` 解析）。
- **修改模块**：
  - `app/infrastructure/database.py`、`service_config.py`、`service_runtime.py`：增量建表 `v0003`、新增 `generator="byok"` 与 `credential_secret` 配置。
  - `app/generation/queue.py`、`app/worker/runner.py`、`app/worker/generator.py`、`app/worker/__main__.py`：`Claim` 携带 `owner_id`，Worker 按 `owner_id` 实时解析用户凭据（对旧测试的 4 参数 `generate` 函数保持签名兼容）。
  - `app/study/service.py`、`app/api/study_routes.py`、`app/api/service_routes.py`、`app/service_main.py`：暴露 `/api/v1/model-providers` 与 `GET/PUT/DELETE /api/v1/model-settings`，并在问答与提交入口接入 `CredentialStore`。
  - `app/static/service/index.html`、`app/static/service/workspace.js`：增加模型与个人 API Key 设置面板。
- **不触碰模块**：`app/services/**`、桌面版路由与依赖清单（直接复用已安装的 `cryptography`）。

## 2. 密码学设计与数据模型
- **表结构 `account_credentials`**（`migrations/v0003.py`）：
  - `owner_id VARCHAR(32) PRIMARY KEY`（外键 `accounts.id ON DELETE CASCADE`）
  - `provider_id VARCHAR(32) NOT NULL`、`tier VARCHAR(16) NOT NULL`
  - `key_tail VARCHAR(16) NOT NULL`（仅保留掩码如 `****9f2a`，列表/状态查询零解密开销）
  - `ciphertext VARCHAR(512) NOT NULL`、`updated_at BIGINT NOT NULL`
- **AEAD 绑定归属防移植加密**：
  - 主密钥由环境变量 `PPT_SERVICE_CREDENTIAL_SECRET`（长度 ≥ 16 字符）经 `BLAKE2b(person=b"ppt-byok-v1", digest_size=32)` 派生 256 位密钥。
  - 每次写入生成随机 12 字节 `nonce`，调用 `AESGCM(key).encrypt(nonce, api_key.encode(), associated_data=owner_id.encode())`，编码为 `v1:<urlsafe_b64(nonce + ciphertext_and_tag)>`。
  - 解密时传入当前请求/作业的 `owner_id` 作为 `associated_data`：任何密文篡改、主密钥不匹配或跨 `owner_id` 粘贴密文均触发 `InvalidTag`，立即抛出 `CredentialUnavailableError`（HTTP `503` / Worker 失败）。

## 3. 接口契约与运行时解析优先级
- **接口**：
  - `GET /api/v1/model-providers` → 返回内置服务商列表（`id, name, price_note, tiers, default_tier`）
  - `GET /api/v1/model-settings` → `{"configured": bool, "provider_id": str, "provider_name": str, "tier": str, "key_tail": str, "effective_mode": "user"|"server"|"demo"|"byok_unconfigured"}`
  - `PUT /api/v1/model-settings` → 校验 `provider_id` 与 Key 格式（8–256 位可见 ASCII），加密入库并返回脱敏状态；若服务端未配置 `credential_secret` 返回 `503`
  - `DELETE /api/v1/model-settings` → `204`，立即删除该 `owner` 的凭据行
- **运行时解析（`resolve_runtime(owner_id)`）**：
  1. 存在用户个人凭据 → 实时解密并根据 `effective_provider(provider_id, tier)` 构造单次 `Settings` 与 `repair_pricing`（`mode="user"`）；
  2. 无个人凭据且 `generator=="byok"` → 抛出 `CredentialNotConfiguredError`（API 返回 `422`，Worker 标记 `error="missing_api_key"`）；
  3. 无个人凭据且 `generator=="model"` → 使用服务端 `.service.env` 模型配置兜底（`mode="server"`）；
  4. 无个人凭据且 `generator=="demo"` → 走零成本演示生成/原文检索问答（`mode="demo"`）。

## 4. 事务边界、迁移与回滚方案
- **短事务边界**：凭据保存/删除与 Worker 读取凭据均使用独立毫秒级短连接，解密得到的明文仅存在于当前函数局部变量中，不落盘、不进缓存、不写日志。
- **无损回滚**：`v0003` 为纯增量新表，不修改 `v0001/v0002` 任何列或 `schema_revisions=1` 兼容标记。回退到 `003` 或 `service/preview-0.1.1` 镜像时，旧镜像就绪探针继续通过，既有课程、批次和知识库完全可读。

## 5. 测试策略与关联决策
- 在 `tests/service/test_byok_credentials.py` 中使用合成课件与假模型客户端验证 `AC-1..AC-5`（密文不含明文、跨账号篡改拒绝、双用户异构执行、中途删 Key 止损、`byok` 拦截与增量迁移兼容）。
- **关联 ADR**：[ADR 0007：使用绑定账号身份的 AES-256-GCM 托管用户自带模型密钥（BYOK）](../../decisions/0007-byok-aead-credentials.md)。
