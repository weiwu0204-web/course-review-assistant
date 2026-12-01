---
name: ppt-review
description: 对照规格与架构不变量审查 PPT 复习助手变更，驱动跨厂商异构盲审（Codex）输出分级结论并沉淀防再犯规则（Adversarial cross-model code review against ACs, ownership, tx boundaries, dependencies, and deleted code）。
---

# ppt-review · 跨厂商异构代码审查与规则沉淀

> 审查清单机制参考 `obra/superpowers`（requesting-code-review）。不做“同家族模型自夸互查”，在本地确定性门禁全绿后，引入异构模型（OpenAI Codex `gpt-6.2-sol` 只读沙箱）对照规格与硬约束执行独立盲审。

## 何时使用
- **M / L 级变更**：本地实现转绿并通过四大完成检查后、编写 `review.md` 与推送 PR 前**必执行**。
- **复杂 L 级方案会诊（可选前置）**：涉及检索重排算法、并发状态机或加密协议时，可在 `ppt-spec` 定稿前先以只读模式发起方案挑刺会诊。
- **S 级变更**：仅跑本地确定性门禁，免调异构盲审。

## 必读上下文
1. [AGENTS.md](../../../AGENTS.md) 与 [模块边界](../../../docs/architecture/module-boundaries.md)
2. 对应规格 `clarify.md` / `spec.md` / `design.md` / `tasks.md`（或 `change-note`）
3. [代码审查记录模板](../../../docs/templates/review.md)

## 执行步骤
1. **前置门禁与规模核验**：
   - 先在本地跑通 `ruff check .`、`python -m scripts.check_docs`、`python -m pytest -q`、`node tests/test_coverage_ui.js`（不把语法或低级错误丢给异构审查浪费推理算力）。
   - 运行 `git diff --stat origin/main...HEAD`，确认业务净改动受控且未混入凭据或运行数据。
2. **发起 Codex 异构盲审（`read-only` 沙箱）**：
   要求审查官严格围绕以下 **6 项必查清单 + 1 条免责边界** 逐行审计 `origin/main...HEAD`：
   - **① 认证与跨账号隔离**：`owner` 是否全部由认证身份派生并在 SQL 条件中强校验？越权访问是否统一返回 `404`？
   - **② 短事务与跨存储时序**：`engine.begin()` 事务块内是否零文件流/网络/模型调用？双存储读写是否严守“先落盘不可变对象、后提交数据库引用”及宽限期/CAS 竞态保护？
   - **③ 队列租约与幂等状态机**：Worker 续租与提交是否校验 `claim_token`？并发重试或取消是否破坏终态一致性？
   - **④ 模块单向依赖与桌面版兼容**：是否违反 `tests/test_architecture.py` 分层方向？修改共享层 `app/services/` 时是否保持纯函数签名与桌面版零退化？
   - **⑤ 脱敏与新依赖红线**：错误响应、CLI 输出与日志是否绝对不含 API Key、密码或用户课件正文？是否零未授权第三方依赖？
   - **⑥ 红色删除块逐行审计**：逐行检查 diff 中被删除的旧代码，确认未误删异常清理、降级兜底或边界校验。
   - **Non-goals 免责边界**：凡 `clarify.md` / `spec.md` 已明确列入 `Non-goals`（本次不做）的阶段外特性，严禁当作缺陷提出过度设计要求。
3. **按分级结论闭环处置**：
   - 审查结果按 **`P0`（致命/阻断：越权、并发丢数据、崩溃）**、**`P1`（验收缺陷：AC 未满足、关键边界漏判或漏测）**、**`P2`（低风险建议）** 归类，每条须附 `文件路径:行号` 与触发场景。
   - 若存在真实的 `P0 / P1` 问题：**先补写复现该问题的红灯测试 → 最小修复转绿 → 单独提交 `fix(NNN): ...` → 同会话请 Codex 复核确认清零**。
4. **沉淀审查记录与防再犯规则**：
   - **L 级**：将 AC 核对表、异构盲审结论（含抓出的问题与修复提交，或无 P0/P1 核验摘要）写入 `docs/specs/NNN-name/review.md`。
   - **防再犯**：同类缺陷在项目中累计出现 ≥ 2 次时，必须固化进 `AGENTS.md`、`coding.md`、架构断言或静态检查。

## 退出条件
异构盲审无未解决的 `P0 / P1` 阻塞项，全量门禁通过，`review.md` 已如实记录审查证据。
