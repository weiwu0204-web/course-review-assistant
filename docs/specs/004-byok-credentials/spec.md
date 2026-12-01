---
status: current
verified: 2c836cc
---

# 004 规格说明：多账号独立加密托管与调用 API Key（BYOK）

## 1. 背景与目标
- **现状问题**：服务版缺少账号级模型凭据管理，外部用户无法绑定自己的模型服务商 API Key，站长公用 Key 无法对外开放使用。
- **本次目标**：允许已登录用户在各自账号下绑定、更新、查看脱敏状态和清除个人 API Key（支持内置服务商与档位选择），密文入库并绑定账号防篡改，在流式问答与后台异步生成中严格按任务归属人实时解密调用。
- **非目标（Non-goals）**：不提供明文 Key 导出接口，不跨账号共享凭据，不改动桌面版既有本地配置。

## 2. 可观察验收标准（Acceptance Criteria）

- **AC-1（密文落库与响应脱敏）**：已登录用户通过 `PUT /api/v1/model-settings` 提交合法的 `{provider_id, api_key, tier}` 后，数据库 `account_credentials` 表中存储的内容不包含明文 `api_key` 子串；`PUT` 与 `GET /api/v1/model-settings` 仅返回 `configured=true`、服务商信息与尾号掩码（如 `****9f2a`），永不返回完整明文或密文；未登录访问返回 `401`。
- **AC-2（跨账号强隔离与防密文移植）**：Alice 保存个人 Key 后，Bob 查询 `GET /api/v1/model-settings` 仍为 `configured=false`；若数据库中 Bob 的密文字段被恶意替换为 Alice 的密文（跨账号移植或字节篡改），解密校验立即拒绝并返回 `503`，绝不拿 Alice 的 Key 为 Bob 发起调用。
- **AC-3（问答与异步 Worker 按归属实时调用及清除即止损）**：
  - Alice 配置个人 Key、Bob 未配置时：在 `demo` 模式下，Alice 的问答与 Worker 章节生成使用 Alice 解密后的服务商配置与单价（支持启用自动补漏），而 Bob 的任务仍走零成本 `demo` 预览，互不串号；
  - 当 Alice 在批次排队期间调用 `DELETE /api/v1/model-settings` 清除 Key 后，Worker 随后领取的剩余章节不再使用旧 Key（在 `byok` 模式下该章节以 `missing_api_key` 失败结束，在 `demo` 模式下回退演示）。
- **AC-4（正式 `byok` 模式未配 Key 拦截）**：当服务配置 `PPT_SERVICE_GENERATOR=byok` 时，未绑定个人 Key 的用户调用提交批次（`/batches`）或知识库提问（`/ask`）立即返回 `422` 及中文指引；绑定个人 Key 后即可正常提交与提问。
- **AC-5（增量迁移兼容、回滚无损与工作台可用）**：`migrations/v0003.py` 仅追加 `account_credentials` 表并写入迁移版本 `3`，保留 `schema_revisions=1` 与 `version=2` 标记，旧版（`002/003`）镜像的就绪探针与批任务下载不受影响；服务版工作台页面提供服务商、档位、密码框保存与清除交互，前端脚本语法检查通过。

## 3. 相邻流程一致性核对
- **能力探测 `/api/v1/capabilities`**：当账号已配置具有有效文本单价的服务商 Key 时，`auto_repair` 对该账号返回 `true`，工作台自动显示「自动补漏」勾选项。
- **日志与异常脱敏**：Worker 生成失败或 API 校验失败时，日志与错误响应不得包含用户 `api_key` 明文。
- **限流复用**：`PUT /api/v1/model-settings` 纳入既有按账号写操作滑动窗口限流保护。

## 4. 兼容性约束
- **桌面版基线**：`app.main:app`、`app/api/settings_routes.py` 与 `%APPDATA%` 配置完全不变。
- **服务版存量数据**：`001–003` 既有课程、课件版本、知识库与问答历史无需迁移转换即可直接读取。
