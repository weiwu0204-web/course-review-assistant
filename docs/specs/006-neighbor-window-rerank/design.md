---
status: current
verified: a2a2ce4
---

# 006 技术方案：知识库检索同课件相邻页窗口重排与评测对比

## 1. 模块改动边界
- **修改模块**：
  - `app/services/retriever.py`：提取未舍入原始打分辅助方法 `_raw_scores`，在 `BM25Index.__init__` 预建同文件 `(file, page) -> idx` 查找表与重复页码文件黑名单，新增显式续页判定 `is_continuation_slide(chunk)` 与重排方法 `BM25Index.search_context(query, topk=5, scope=None)`；原 `BM25Index.search` 保持纯单页排序不变。
  - `app/services/qa.py`：在 `answer_from_rewrite` 中优先调用 `kb.index.search_context`（通过 `getattr` 兼容测试替身对象）。
- **新增脚本与评测基准**：
  - `scripts/eval_retrieval_rerank.py`：封装公开合成计算机课程多场景评测夹具（涵盖计算机网络、操作系统、计算机组成与分布式存储 4 门课多份课件及 5 类正反对抗题组），实现四臂消融对比、逐题获益/退化审计与延迟统计 CLI（同时支持 `--corpus-dir` 与 `--questions` 外部评测输入）。
- **不触碰模块**：`app/services/citation.py`、`app/services/kb.py`、`migrations/`、`app/infrastructure/`、前端静态资源及第三方依赖清单。

## 2. 定稿算法公式与选位流程（源自双智能体方案会诊）
设未舍入单页 BM25 原始分为 $s_i \ge 0$，`scope` 过滤后的正分基线排序序列为 $B = [(i_1, s_{i_1}), \dots, (i_m, s_{i_m})]$（按 $(-s_i, i)$ 稳定排序）：
1. **快速退回条件**：若 $B$ 为空或 `topk <= 1`，直接返回 $B[:\max(\text{topk}, 0)]$。
2. **锁定前缀与确定守门末席**：
   - 保留前缀 $P = B[:k-1]$（索引集合记为 $I_P$），原位不变。
   - 若 $|B| \ge k$，记第 $k$ 名为守席者 $e = i_k$；若 $e$ 所在文件无重复页码且 $e$ 恰为某个 $a \in P$ 的直接下一页（`page_a + 1`），其守席效用按下方邻页公式计算，否则守席效用 $U_{\text{def}} = s_e$。
   - 若 $|B| < k$，记守席者为空，$U_{\text{def}} = 0$（最多追加 1 页显式续页）。
3. **显式续页特征 $C_i \in \{0, 1\}$**：
   - 取 `chunk.title`（若因长度 $>40$ 置空则取 `chunk.text` 首行前 80 字符去空白），匹配整行续接词（`续`、`续页`、`续表`、`续图`、`接上页`、`承上页`、`continued`、`cont.`）或行尾括号/破折号续接标记（如 `（续）`、`(续2)`、`（续表）`、`—续页`）；普通含“续”词汇（如“连续分配”“后续处理”）为 `0`。
4. **提名候选与有界比较分**：
   - **同课件直接后页候选**：对每个 $a \in P$（所属文件无重复 `(file, page)`），若存在同文件物理下一页 $i$（`page_i == page_a + 1`）且 $i \notin I_P \cup \{e\}$，计算：
     $$U_i = s_i + \min\bigl(0.30 s_a,\ \max(s_i,\ 0.15 s_a C_i)\bigr)$$
     当 $C_i = 0$ 时 $U_i \le 2 s_i$（零分或极低分无关邻页无法白嫖）；当 $C_i = 1$ 时零分续页获得 $0.15 s_a$ 比较分。
   - **跨课件反霸榜候选**：仅当 `scope is None`、$|B| \ge k$、前 $k$ 名全部属于同一非歧义文件 $f_0$ 时，从 $B[k:]$ 中取首个 `file != f_0` 的最高正分块 $x$，赋予比较分 $U_x = s_x / 0.90$。
5. **末席裁决与输出构造**：
   - 在所有候选者中按 $(U_c, s_c, -c)$ 选出最优挑战者 $c^*$；仅当 $U_{c^*} > U_{\text{def}} + 10^{-12}$ 时以 $c^*$ 替换守席者 $e$（或追加至未满榜单末尾）。
   - 输出 `Hit(chunk, score=round(s_raw, 4), rank=1..n)`，`score` 保留真实单页 BM25 分。

## 3. 评测对比与防过拟合设计
- **五类题组构造**：① 标题高分 + 后页弱词面细节页；② 标题高分 + 零分显式续表/续图页；③ 单课件连续概览页霸榜 + 第二课件高相关页；④ **单页独立考点对照组**（含金页恰好位于第 5 名末席、后接新章节或伪续接干扰页，专门检验退化率）；⑤ **理论边界组**（金页在 `p-1`、跨空白页 `p+2` 或无续接标记纯零分后页，诚实展示固定单步后向规则的物理上限）。
- **四臂消融**：同索引同查询对比 `baseline`、`naive_bidirectional`（复现首位翻转与独立题退化反例）、`neighbor_only` 与 `full_rerank`。

## 4. 性能、兼容性与关联决策
- **时间复杂度**：同文件邻页查表为 $O(k)$ 哈希查找，跨课件候选最多一次线性扫描，单次查询额外开销 $< 0.05\text{ ms}$。
- **关联 ADR**：[ADR 0004](../../decisions/0004-bm25-rebuilt-per-library.md)、[ADR 0009：采用前缀锁定的有界邻页窗口重排并隔离引用核验](../../decisions/0009-prefix-locked-neighbor-rerank.md)。
