"""006 同课件相邻页窗口重排、核验解耦与四臂消融评测验收测试（AC-1 .. AC-5）。"""

from __future__ import annotations

import json
from types import SimpleNamespace

from app.models import ExtractionResult, SlideContent
from app.services import qa, retriever
from app.services.citation import VERDICT_SUPPORTED, VERDICT_WEAK
from app.services.kb import _deserialize, _serialize, from_extracted
from app.services.retriever import BM25Index, Chunk


def _deck(filename: str, slides: list[tuple[int, str]]) -> ExtractionResult:
    return ExtractionResult(
        filename=filename,
        total_pages=max((p for p, _ in slides), default=0),
        slides=[SlideContent(page=p, text=t, notes="") for p, t in slides],
    )


def test_search_context_preserves_prefix_rescues_continuation_and_blocks_freeriders():
    """AC-1 & AC-2: 锁死前 k-1 席不翻转首位，救回正分细节后页与零分显式续页，拦截无关邻页与歧义同名文件。"""
    assert hasattr(retriever, "is_continuation_slide")
    assert hasattr(BM25Index, "search_context")

    assert retriever.is_continuation_slide(Chunk("a::2", "a", 2, "同步总线时序参数（续表）", "同步总线时序参数（续表）\n数据"))
    assert retriever.is_continuation_slide(Chunk("a::21", "a", 21, "安全性检查矩阵推演（接上页）", "安全性检查矩阵推演（接上页）\n数据"))
    assert retriever.is_continuation_slide(
        Chunk(
            "a::3", "a", 3, "",
            "第四章 存储器管理与多级页表地址变换完整硬件执行流程详解说明（续）\n步骤明细",
        )
    )
    assert not retriever.is_continuation_slide(Chunk("a::4", "a", 4, "第五节 连续内存分配方式", "第五节 连续内存分配方式\n正文"))
    assert not retriever.is_continuation_slide(Chunk("a::5", "a", 5, "后续优化方向总结", "后续优化方向总结\n正文"))
    assert not retriever.is_continuation_slide(
        Chunk("a::6", "a", 6, "排版练习 自动生成 续表", "排版练习 自动生成 续表\n正文")
    )
    assert not retriever.is_continuation_slide(
        Chunk("a::6b", "a", 6, "文档排版：续表", "文档排版：续表\n正文")
    )
    assert not retriever.is_continuation_slide(
        Chunk("a::7", "a", 7, "", ("甲" * 77) + "（续）标记使用规范说明\n正文")
    )

    # 1) 标题高分 p + 弱词面细节页 p+1 救援，且前 4 名顺序纹丝不动
    chunks = [
        Chunk("dma.pptx::6", "dma.pptx", 6, "DMA 直接存储器访问原理",
              "DMA 直接存储器访问 传送过程 工作原理 总起概述 提纲目录"),
        Chunk("dma.pptx::7", "dma.pptx", 7, "三步执行过程细节",
              "传送 预处理 主存地址计数器 周期挪用 传送结束中断"),
        Chunk("other1.pptx::1", "other1.pptx", 1, "I/O 概述", "直接存储器访问 工作原理 接口分类 概述"),
        Chunk("other2.pptx::2", "other2.pptx", 2, "总线仲裁", "DMA 传送过程 总线请求 响应"),
        Chunk("other3.pptx::3", "other3.pptx", 3, "通道控制", "直接存储器访问 通道 工作原理"),
        Chunk("other4.pptx::4", "other4.pptx", 4, "外部设备分类说明",
              "工作原理 分类介绍 背景知识 外围设备驱动与接口硬件规范概述"),
    ]
    idx = BM25Index(chunks, extra_terms=set())
    query = "DMA 直接存储器访问 传送过程 工作原理"
    base_hits = idx.search(query, topk=5)
    assert base_hits[0].chunk.key == "dma.pptx::6"
    assert len(base_hits) == 5
    assert "dma.pptx::7" not in {h.chunk.key for h in base_hits}
    ctx_hits = idx.search_context(query, topk=5)
    assert [h.chunk.key for h in ctx_hits[:4]] == [h.chunk.key for h in base_hits[:4]]
    assert ctx_hits[4].chunk.key == "dma.pptx::7"
    assert [h.rank for h in ctx_hits] == [1, 2, 3, 4, 5]

    # 2) 零分显式续页（含未满榜追加 & 弱末席替换）+ 无关新章节零分邻页绝不白嫖
    cont_chunks = [
        Chunk("bus.pptx::3", "bus.pptx", 3, "同步总线定时时序",
              "同步总线定时 控制信号 公共时钟 读写时序协议 同步总线定时"),
        Chunk("bus.pptx::4", "bus.pptx", 4, "关键时间参数（续表）",
              "关键时间参数（续表）\nT1 电平保持 15ns；T2 数据建立 30ns；T3 撤除 10ns"),
        Chunk("mem.pptx::10", "mem.pptx", 10, "页式存储管理", "页表 快表 TLB 虚实地址变换"),
        Chunk("mem.pptx::11", "mem.pptx", 11, "第五节 连续内存分配", "第五节 连续内存分配\n单一连续分区 固定分区"),
    ]
    cont_idx = BM25Index(cont_chunks, extra_terms=set())
    unfilled = cont_idx.search_context("同步总线定时 控制信号 读写时序协议", topk=5)
    assert [h.chunk.key for h in unfilled] == ["bus.pptx::3", "bus.pptx::4"]
    assert unfilled[1].score == 0.0

    standalone = cont_idx.search_context("页表 快表 TLB 虚实地址变换", topk=5)
    assert [h.chunk.key for h in standalone] == ["mem.pptx::10"]

    # 3) 存在重复 (file, page) 时停用该文件邻页扩展
    dup_chunks = [
        Chunk("dup.pptx::1", "dup.pptx", 1, "甲版第一章", "拥塞控制 慢开始 拥塞避免 快重传"),
        Chunk("dup.pptx::1", "dup.pptx", 1, "乙版第一章", "无关导论"),
        Chunk("dup.pptx::2", "dup.pptx", 2, "参数明细（续表）", "参数明细（续表）\ncwnd 阈值变化表"),
    ]
    dup_idx = BM25Index(dup_chunks, extra_terms=set())
    assert [h.chunk.page for h in dup_idx.search_context("拥塞控制 慢开始 拥塞避免", topk=5)] == [1]

    # 4) 满榜时零分显式续页替换极弱第 5 席，以及两类候选同时过线时按效用 util 择优（A2 胜过 B1）
    tie_chunks = [
        Chunk("a.pptx::1", "a.pptx", 1, "A1", "甲"),
        Chunk("a.pptx::2", "a.pptx", 2, "A2", "甲"),
        Chunk("a.pptx::4", "a.pptx", 4, "A4", "甲"),
        Chunk("a.pptx::5", "a.pptx", 5, "A5", "甲"),
        Chunk("a.pptx::7", "a.pptx", 7, "A7", "甲"),
        Chunk("a.pptx::9", "a.pptx", 9, "A9", "甲"),
        Chunk("b.pptx::1", "b.pptx", 1, "B1", "甲"),
    ]
    tie_idx = BM25Index(tie_chunks, extra_terms=set())
    fixed_scores = {0: 12.0, 1: 6.9, 2: 11.0, 3: 7.0, 4: 10.0, 5: 9.0, 6: 6.5}
    tie_idx._raw_scores = lambda _q: dict(fixed_scores)  # type: ignore[method-assign]
    won = tie_idx.search_context("任意", topk=5)
    assert won[4].chunk.key == "a.pptx::2"

    # 满榜零分显式续页替换弱末席（父页 12 分 -> 0.15*12=1.8 > 末席 1.2）
    cont_full_chunks = [
        Chunk("c.pptx::1", "c.pptx", 1, "C1", "甲"),
        Chunk("c.pptx::2", "c.pptx", 2, "参数表（续表）", "参数表（续表）\n纯数值"),
        Chunk("d1.pptx::1", "d1.pptx", 1, "D1", "甲"),
        Chunk("d2.pptx::1", "d2.pptx", 1, "D2", "甲"),
        Chunk("d3.pptx::1", "d3.pptx", 1, "D3", "甲"),
        Chunk("d4.pptx::1", "d4.pptx", 1, "D4", "甲"),
    ]
    cf_idx = BM25Index(cont_full_chunks, extra_terms=set())
    cf_idx._raw_scores = lambda _q: {0: 12.0, 2: 8.0, 3: 6.0, 4: 4.0, 5: 1.2}  # type: ignore[method-assign]
    cf_hits = cf_idx.search_context("任意", topk=5)
    assert cf_hits[4].chunk.key == "c.pptx::2"
    assert cf_hits[4].score == 0.0


def test_search_context_breaks_single_file_monopoly_respects_scope_and_keeps_verifier_pure(monkeypatch):
    """AC-3 & AC-4: 单一课件包揽全榜时温和破垄断（拒微弱噪音、守 scope），接入 qa 且不污染 CitationVerifier。"""
    decks = [
        _deck("cpu_overview.pptx", [
            (1, "指令周期总览\n指令周期 机器周期 节拍 节拍 基本概念"),
            (2, "指令周期阶段\n指令周期 机器周期 节拍 节拍 取指阶段"),
            (3, "指令周期流程\n指令周期 机器周期 节拍 节拍 流程图"),
            (4, "指令周期对比\n指令周期 机器周期 节拍 节拍 对比"),
            (5, "本章课堂小结\n指令周期 机器周期 节拍 课堂练习"),
        ]),
        _deck("micro_ctrl.pptx", [
            (1, "微程序控制器\n微指令 微命令 控制存储器"),
            (2, "微程序时序控制\n指令周期 机器周期 节拍 微命令序列产生"),
        ]),
        _deck("noise.pptx", [
            (1, "课程考勤说明\n平时成绩 课堂练习 期末安排"),
        ]),
    ]
    kb = from_extracted("kb006", "计算机组成原理", decks, [])
    reloaded = _deserialize(json.loads(json.dumps(_serialize(kb), ensure_ascii=False)))

    q = "指令周期 机器周期 节拍"
    pure = reloaded.index.search(q, topk=5)
    assert {h.chunk.file for h in pure} == {"cpu_overview.pptx"}

    reranked = reloaded.index.search_context(q, topk=5)
    assert [h.chunk.key for h in reranked[:4]] == [h.chunk.key for h in pure[:4]]
    assert reranked[4].chunk.key == "micro_ctrl.pptx::2"

    scoped = reloaded.index.search_context(q, topk=5, scope="cpu_overview.pptx")
    assert {h.chunk.file for h in scoped} == {"cpu_overview.pptx"}
    assert len(scoped) == 5
    empty_scoped = reloaded.index.search_context(q, topk=5, scope="")
    assert [h.chunk.key for h in empty_scoped] == [h.chunk.key for h in reranked]

    # 定向核验：① 低正分跨课件噪声 (0.2) 无法抢走第 5 席 (7.0)；② 原第 5 席为前缀显式续页时挡住 6.5 分外援
    guard_chunks = [
        Chunk("m.pptx::1", "m.pptx", 1, "M1", "甲"),
        Chunk("m.pptx::2", "m.pptx", 2, "M2", "甲"),
        Chunk("m.pptx::3", "m.pptx", 3, "M3", "甲"),
        Chunk("m.pptx::4", "m.pptx", 4, "M4", "甲"),
        Chunk("m.pptx::5", "m.pptx", 5, "关键明细（续表）", "关键明细（续表）\n表项"),
        Chunk("x.pptx::1", "x.pptx", 1, "X1", "甲"),
    ]
    g_idx = BM25Index(guard_chunks, extra_terms=set())
    g_idx._raw_scores = lambda _q: {0: 12.0, 1: 11.0, 2: 10.0, 3: 10.0, 4: 7.0, 5: 6.5}  # type: ignore[method-assign]
    assert g_idx.search_context("任意", topk=5)[4].chunk.key == "m.pptx::5"

    plain_chunks = list(guard_chunks)
    plain_chunks[4] = Chunk("m.pptx::5", "m.pptx", 5, "普通小结页", "普通小结页\n正文")
    p_idx = BM25Index(plain_chunks, extra_terms=set())
    p_idx._raw_scores = lambda _q: {0: 12.0, 1: 11.0, 2: 10.0, 3: 10.0, 4: 7.0, 5: 0.2}  # type: ignore[method-assign]
    assert p_idx.search_context("任意", topk=5)[4].chunk.key == "m.pptx::5"

    # 验证 qa.answer_stream 接入 search_context，且 CitationVerifier 依然拦截张冠李戴的相邻页错引
    qa_decks = [
        _deck("tcp.pptx", [
            (4, "TCP 拥塞控制四大算法总纲\nTCP 拥塞控制 慢开始 拥塞避免 快重传 快恢复 核心框架"),
            (5, "快恢复阈值计算（续表）\n快恢复阈值计算（续表）\nssthresh 减半为 cwnd/2，窗口置为 ssthresh+3"),
        ]),
    ]
    tcp_kb = _deserialize(json.loads(json.dumps(_serialize(from_extracted("kbtcp", "计网", qa_decks, [])))))

    captured_messages: list[dict] = []

    class _FakeStreamClient:
        class chat:
            class completions:
                @staticmethod
                def create(**kwargs):
                    captured_messages.extend(kwargs["messages"])
                    text = (
                        "快恢复将 ssthresh 减半为 cwnd/2（源：tcp.pptx 第 5 页）；"
                        "慢开始与拥塞避免属于四大算法框架（源：tcp.pptx 第 5 页）。"
                    )
                    return iter([
                        SimpleNamespace(
                            choices=[SimpleNamespace(delta=SimpleNamespace(content=text))],
                            usage=None,
                        )
                    ])

    monkeypatch.setattr(qa, "build_client", lambda settings: _FakeStreamClient)
    settings = qa.Settings(_env_file=None, ai_api_key="test-fake-key", ai_model="deepseek-chat")
    events = list(qa.answer_stream(
        "TCP 拥塞控制 四大算法 核心框架",
        tcp_kb,
        topk=5,
        use_rewrite=False,
        settings_override=settings,
        history_sink=lambda _id, _rec: None,
    ))
    sources_ev = next(e for e in events if e["type"] == "sources")
    assert [h["key"] for h in sources_ev["hits"]] == ["tcp.pptx::4", "tcp.pptx::5"]
    assert "ssthresh 减半为 cwnd/2" in captured_messages[-1]["content"]

    cite_ev = next(e for e in events if e["type"] == "citations")
    verdicts = [c["verdict"] for c in cite_ev["checks"]]
    # 第一句真正来自第 5 页 -> supported；第二句实际来自第 4 页却伪引第 5 页 -> 必须被判为 weak！
    assert verdicts == [VERDICT_SUPPORTED, VERDICT_WEAK]

    demo_events = list(qa.answer_stream(
        "TCP 拥塞控制 四大算法 核心框架",
        tcp_kb,
        topk=5,
        demo=True,
        history_sink=lambda _id, _rec: None,
    ))
    delta_text = "".join(e["text"] for e in demo_events if e["type"] == "delta")
    assert "tcp.pptx 第 4 页" in delta_text


def test_eval_retrieval_rerank_reports_four_arm_ablation_without_rank1_regression(tmp_path, capsys):
    """AC-5: 四臂消融评测脚本零 API 调用可复现运行，题组纯度达标且外部异常输入安全拦截。"""
    import scripts.eval_retrieval_rerank as eval_rerank

    decks, queries = eval_rerank.builtin_benchmark()
    built_chunks = retriever.build_chunks(decks)
    built_idx = BM25Index(built_chunks)

    # 校验 split_zero_cont 的续页真正是 0 分，且 standalone_guard 至少含 2 道唯一金页恰在第 5 名末席的硬核防退化题
    rank5_standalone = 0
    for q in queries:
        raw = built_idx._raw_scores(q.question)
        by_key = {built_chunks[i].key: s for i, s in raw.items()}
        if q.category == "split_zero_cont":
            assert by_key.get(q.gold_keys[1], 0.0) == 0.0, f"{q.qid} 续页并非真正 0 分"
        if q.category == "standalone_guard":
            base_keys = [h.chunk.key for h in built_idx.search(q.question, topk=5)]
            if len(base_keys) == 5 and base_keys[4] == q.gold_keys[0]:
                rank5_standalone += 1
    assert rank5_standalone >= 2

    report = eval_rerank.evaluate_builtin()
    assert report["total_queries"] >= 30
    arms = report["arms"]
    assert set(arms) == {"baseline", "naive_bidirectional", "neighbor_only", "full_rerank"}

    base = arms["baseline"]
    naive = arms["naive_bidirectional"]
    neigh = arms["neighbor_only"]
    full = arms["full_rerank"]

    assert full["hit_at_1"] == base["hit_at_1"]
    assert neigh["hit_at_1"] == base["hit_at_1"]
    assert full["anchor_recall_at_5"] > neigh["anchor_recall_at_5"] > base["anchor_recall_at_5"]
    assert full["degraded_queries"] == 0
    assert full["standalone_degraded"] == 0
    assert naive["hit_at_1"] < base["hit_at_1"] and naive["standalone_degraded"] > 0
    assert full["p95_ms"] < 50.0

    capsys.readouterr()
    assert eval_rerank.run(["--bad-arg", "SECRET_ARG_VAL"]) == 1
    assert "SECRET_ARG_VAL" not in capsys.readouterr().err

    bad_q = tmp_path / "bad_q.json"
    bad_q.write_text(json.dumps([{"id": "1", "question": "q", "gold_keys": "str::1"}]), encoding="utf-8")
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    assert eval_rerank.run(["--corpus-dir", str(corpus), "--questions", str(bad_q)]) == 1
    capsys.readouterr()

    assert eval_rerank.run(["--json"]) == 0
    parsed = json.loads(capsys.readouterr().out)
    assert parsed["arms"]["full_rerank"]["anchor_recall_at_5"] == full["anchor_recall_at_5"]
