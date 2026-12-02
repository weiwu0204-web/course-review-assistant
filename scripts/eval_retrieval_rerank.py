"""知识库检索同课件相邻页窗口重排四臂消融评测脚本（固定 Top-5 深度，零付费 API 调用）。

用法：
    python -m scripts.eval_retrieval_rerank
    python -m scripts.eval_retrieval_rerank --json
    python -m scripts.eval_retrieval_rerank --corpus-dir <课件目录> --questions <题集.json>
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import json
from pathlib import Path
import statistics
import sys
import time

from app.models import ExtractionResult, SlideContent
from app.services.extractor import SUPPORTED_EXTENSIONS, extract_any
from app.services.retriever import BM25Index, Chunk, Hit, build_chunks

EVAL_TOPK = 5


class _EvalParserError(Exception):
    pass


class _EvalArgumentParser(argparse.ArgumentParser):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        raise _EvalParserError("invalid CLI arguments")


@dataclass(frozen=True, slots=True)
class EvalQuery:
    qid: str
    category: str
    question: str
    gold_keys: tuple[str, ...]
    scope: str | None = None


def _deck(filename: str, slides: list[tuple[int, str]]) -> ExtractionResult:
    return ExtractionResult(
        filename=filename,
        total_pages=max((p for p, _ in slides), default=0),
        slides=[SlideContent(page=p, text=t, notes="") for p, t in slides],
    )


def builtin_benchmark() -> tuple[list[ExtractionResult], list[EvalQuery]]:
    """构造覆盖 4 门计算机专业课、9 份课件与 5 类正反对抗题组的公开合成评测基准（32 题）。"""
    decks = [
        _deck("net_tcp.pptx", [
            (1, "TCP 可靠传输与流量控制导论\n滑动窗口 接收窗口 字节流确认 流量控制概述"),
            (2, "TCP 拥塞控制整体框架\nTCP 拥塞控制 慢开始 拥塞避免 快重传 快恢复 核心原理 总纲"),
            (3, "拥塞窗口阈值演进规则\n拥塞 超时重传 ssthresh 折半 乘法减小 加法增大 AIMD 参数"),
            (4, "快重传与快恢复状态转移\n快重传 三次重复确认 冗余 ACK 快恢复 算法触发条件"),
            (5, "窗口更新计算公式（续表）\n窗口更新计算公式（续表）\nssthresh=cwnd/2；新 cwnd=ssthresh+3*MSS"),
            (6, "TCP 连接建立三次握手\nSYN 同步报文 初始序号 ISN 半连接队列 SYN-ACK 握手"),
            (7, "三次握手抓包实例练习\nSYN 同步报文 初始序号 半连接队列 实验抓包 课堂观察记录"),
            (8, "第四节 UDP 无连接传输协议\nUDP 首部 8字节 校验和 无拥塞控制 实时音视频"),
        ]),
        _deck("net_bgp.pptx", [
            (1, "域间路由 BGP 协议概述\n自治系统 AS 边界网关协议 路径向量 eBGP iBGP 拓扑"),
            (2, "BGP 路由属性选路优先级\nBGP 选路 路由属性 Local_Pref AS_PATH MED 决策总则"),
            (3, "十一步选路顺位细则\n选路 权重最高优先 本地优先级 最短自治系统路径 起源类型 IGP"),
            (4, "BGP 邻居建立与状态迁移\nBGP OPEN UPDATE KEEPALIVE NOTIFICATION 邻居状态机"),
            (5, "首部长度字段定义（续表）\n首部长度字段定义（续表）\n16字节全1标记 2字节总长 1字节编码"),
            (6, "网络拥塞协同与网关策略\nTCP 拥塞控制 慢开始 拥塞避免 队列管理 RED 早期随机检测"),
            (7, "拥塞避免与网关丢包反馈\nTCP 拥塞控制 快重传 快恢复 路由缓冲 吞吐率分析"),
        ]),
        _deck("os_vm.pptx", [
            (1, "虚拟内存与请求分页概述\n局部性原理 缺页异常 按需调页 虚拟地址空间 页框分配"),
            (2, "多级页表与快表 TLB 地址变换\n多级页表 快表 TLB 虚拟地址 物理页框 地址变换 总流程"),
            (3, "TLB 缺失硬件/软件处理步骤\n地址变换 查页表基址寄存器 PTBR 写回快表 权限位校验"),
            (4, "有效访问时间 EAT 公式（续）\n有效访问时间 EAT 公式（续）\nEAT = a*(t_c+t_m) + (1-a)*(t_c+2*t_m)"),
            (5, "页面置换算法：Belady 异常与 LRU\nFIFO 先进先出 Belady异常 栈式算法 LRU 最近最少使用"),
            (6, "LRU 硬件近似与时钟算法案例\nBelady异常 栈式算法 LRU 最近最少使用 访问位 练习说明"),
            (7, "第六节 连续内存分配与伙伴系统\n第六节 连续内存分配与伙伴系统\n固定分区 动态分区 外部碎片 2的幂次"),
            (9, "跨空页缺页中断现场恢复\n保存通用寄存器 压入错误码 调入磁盘块 修改有效位 重取指令"),
        ]),
        _deck("os_sync.pptx", [
            (1, "进程同步与临界区互斥准则\n空闲让进 忙则等待 有限等待 让权等待 原子操作"),
            (2, "管程 Monitor 条件变量语义\n管程 Monitor 条件变量 wait signal Hoare Mesa 语义区别"),
            (3, "Hoare 与 Mesa 唤醒调度细节\n唤醒 Mesa 用 while 循环重检条件 防止广播抢占失配"),
            (4, "死锁四个必要条件与银行家算法\n互斥 占有且等待 不可抢占 循环等待 安全序列 银行家算法"),
            (5, "安全性矩阵推演（接上页）\n安全性矩阵推演（接上页）\nWork=Available；查找 Need<=Work 行并累加 Allocation"),
            (6, "页表映射与进程地址隔离补充\n多级页表 快表 TLB 地址变换 进程切换 CR3 刷新"),
            (7, "TLB 地址空间标识 ASID\n多级页表 快表 TLB 虚拟地址 避免全表冲刷 开销分析"),
        ]),
        _deck("arch_cpu.pptx", [
            (1, "指令周期总览\n指令周期 机器周期 节拍 节拍 基本概念 状态划分"),
            (2, "指令周期取指阶段\n指令周期 机器周期 节拍 节拍 程序计数器 PC 指令寄存器"),
            (3, "指令周期数据通路\n指令周期 机器周期 节拍 节拍 控制信号 数据流向图"),
            (4, "指令周期时序对比\n指令周期 机器周期 节拍 节拍 定长与不定长机器周期"),
            (5, "本章课堂小结\n指令周期 机器周期 节拍 课堂思考"),
            (6, "DMA 直接存储器访问原理总纲\nDMA 直接存储器访问 传送过程 周期挪用 接口组成 核心结构"),
            (7, "三阶段传送与总线接管步骤\n周期挪用 预处理初始化计数器 数据块挪用周期 结束发中断信号"),
            (8, "流水线数据冒险与旁路转发\nRAW 写后读冒险 旁路转发 Forwarding Load-Use 气泡阻塞"),
            (9, "控制冒险与分支预测器\n两比特饱和计数器 BTB 分支目标缓冲 静态预测 冲刷代价"),
        ]),
        _deck("arch_io.pptx", [
            (1, "微程序控制器时序配合\n指令周期 机器周期 节拍 微命令序列产生 控制存储器 CM"),
            (2, "DMA 与通道控制对比参考\nDMA 直接存储器访问 传送过程 接口组成 外设吞吐概述"),
            (3, "DMA 控制器寄存器连接参考\nDMA 直接存储器访问 周期挪用 主存总线仲裁 示意"),
            (4, "外围接口地址编址参考\n直接存储器访问 接口组成 统一编址 独立编址 比较"),
            (5, "同步总线定时与控制协议\n同步总线定时 公共时钟 控制信号 读写协议 总线握手"),
            (6, "关键电平宽度指标（续表）\n关键电平宽度指标（续表）\nT1 门限 15ns；T2 建立 30ns；T3 撤除 10ns"),
            (7, "前置硬背景：磁表面记录编码\nNRZ 归零制 曼彻斯特编码 调频制 自同步能力"),
            (8, "磁盘阵列 RAID 校验概述\n磁盘阵列 RAID 条带化 奇偶校验 独立磁盘冗余概述"),
        ]),
        _deck("store_crush.pptx", [
            (1, "分布式对象存储总览\n分布式对象存储 OSD 归置组 PG 副本一致性 集群拓扑"),
            (2, "分布式对象存储寻址映射\n分布式对象存储 OSD 归置组 PG 哈希池映射 寻址计算"),
            (3, "分布式对象存储故障域规则\n分布式对象存储 OSD 归置组 PG 机架隔离 故障域树"),
            (4, "分布式对象存储状态迁移\n分布式对象存储 OSD 归置组 PG Peering 恢复阶段"),
            (5, "集群运维小结\n分布式对象存储 OSD 归置组 PG 课堂测验"),
            (6, "CRUSH 伪随机数据分布算法\nCRUSH 伪随机分布 权重层级 Straw2 故障域选择 核心思想"),
            (7, "Straw2 抽签权重重算细节\nStraw2 节点增删仅影响局部映射 避免全集群雪崩搬迁"),
            (8, "蓝图引擎 BlueStore 裸设备架构\nBlueStore 绕过本地文件系统 RocksDB 元数据 WAL 日志直写"),
            (9, "参数推荐配置表（continued）\n参数推荐配置表（continued）\nbluestore_cache_size_ssd=4GB；min_alloc_size=4KB"),
        ]),
        _deck("store_raft.pptx", [
            (1, "纠删码与副本对比\n分布式对象存储 OSD 归置组 PG 纠删码 k+m"),
            (2, "Raft 共识算法领导者选举\nRaft 领导者选举 任期 Term 心跳超时 随机选举定时器 主干流程"),
            (3, "选举安全性投票限制条件\n任期 候选人日志至少与大多数节点一样新 比较最后条目索引"),
            (4, "日志复制与提交安全性准则\nRaft 日志复制 提交准则 当前任期多数派确认 间接提交旧任期条目"),
            (5, "异常脑裂分区推演细节\nS1 旧节点被隔离后写入未落盘，S2 高编号覆盖冲突尾部"),
            (6, "分布式快照安装 InstallSnapshot\n日志压缩 快照分块传输 截断历史前缀 落后节点追赶"),
            (7, "成员变更单节点过渡与联合共识\n配置冷热切换 防止双多数派脑裂 单步增删节点"),
            (8, "无标记纯图表续页补充\n吞吐拐点出现在 64 并发线程，99 分位尾延迟由 4ms 升至 19ms"),
        ]),
        _deck("ref_glossary.pptx", [
            (1, "网络与系统术语速查一\nTCP 拥塞控制 慢开始 拥塞避免 BGP 选路 路由属性 Local_Pref"),
            (2, "网络与系统术语速查二\n多级页表 快表 TLB 虚拟地址 管程 Monitor 条件变量 Hoare"),
            (3, "体系与存储术语速查三\nCRUSH 伪随机分布 权重层级 Raft 领导者选举 任期 心跳超时"),
            (4, "体系与存储术语速查四\nBGP 选路 AS_PATH MED 管程 Monitor wait signal 概述"),
            (5, "体系与存储术语速查五\nCRUSH 伪随机分布 故障域选择 Raft 领导者选举 随机选举定时器"),
            (6, "磁盘编码与总线术语速查\n同步总线定时 公共时钟 控制信号 分布式快照安装 日志压缩"),
        ]),
    ]

    queries: list[EvalQuery] = [
        # 1) split_weak (8 题)：标题页 p 高分，后页 p+1 含少量词面分但被跨课件概览挤出 Top-5
        EvalQuery("q01", "split_weak", "TCP 拥塞控制 慢开始 拥塞避免 核心原理", ("net_tcp.pptx::2", "net_tcp.pptx::3")),
        EvalQuery("q02", "split_weak", "BGP 选路 路由属性 Local_Pref AS_PATH MED", ("net_bgp.pptx::2", "net_bgp.pptx::3")),
        EvalQuery("q03", "split_weak", "多级页表 快表 TLB 虚拟地址 地址变换", ("os_vm.pptx::2", "os_vm.pptx::3")),
        EvalQuery("q04", "split_weak", "管程 Monitor 条件变量 wait signal Hoare", ("os_sync.pptx::2", "os_sync.pptx::3")),
        EvalQuery("q05", "split_weak", "DMA 直接存储器访问 传送过程 周期挪用 接口组成", ("arch_cpu.pptx::6", "arch_cpu.pptx::7")),
        EvalQuery("q06", "split_weak", "CRUSH 伪随机分布 权重层级 故障域选择", ("store_crush.pptx::6", "store_crush.pptx::7")),
        EvalQuery("q07", "split_weak", "Raft 领导者选举 任期 心跳超时 随机选举定时器", ("store_raft.pptx::2", "store_raft.pptx::3")),
        EvalQuery("q08", "split_weak", "DMA 直接存储器访问 传送过程 周期挪用", ("arch_cpu.pptx::6", "arch_cpu.pptx::7")),

        # 2) split_zero_cont (6 题)：标题页 p 高分，紧邻显式续页 p+1 严格词面 0 分
        EvalQuery("q09", "split_zero_cont", "快重传 三次重复确认 冗余 ACK 快恢复", ("net_tcp.pptx::4", "net_tcp.pptx::5")),
        EvalQuery("q10", "split_zero_cont", "BGP OPEN UPDATE KEEPALIVE 邻居状态机", ("net_bgp.pptx::4", "net_bgp.pptx::5")),
        EvalQuery("q11", "split_zero_cont", "TLB 缺失 查页表基址寄存器 PTBR 权限位校验", ("os_vm.pptx::3", "os_vm.pptx::4")),
        EvalQuery("q12", "split_zero_cont", "死锁四个必要条件 循环等待 银行家算法", ("os_sync.pptx::4", "os_sync.pptx::5")),
        EvalQuery("q13", "split_zero_cont", "同步总线定时 公共时钟 控制信号 读写协议", ("arch_io.pptx::5", "arch_io.pptx::6")),
        EvalQuery("q14", "split_zero_cont", "BlueStore 绕过本地文件系统 RocksDB 元数据 WAL", ("store_crush.pptx::8", "store_crush.pptx::9")),

        # 3) monopoly_cross (4 题)：单一课件连续概览页占满前 5，挤掉另一课件高相关页
        EvalQuery("q15", "monopoly_cross", "指令周期 机器周期 节拍", ("arch_cpu.pptx::1", "arch_io.pptx::1")),
        EvalQuery("q16", "monopoly_cross", "指令周期 机器周期 节拍 微命令", ("arch_io.pptx::1", "arch_cpu.pptx::1")),
        EvalQuery("q17", "monopoly_cross", "分布式对象存储 OSD 归置组", ("store_crush.pptx::1", "store_raft.pptx::1")),
        EvalQuery("q18", "monopoly_cross", "分布式对象存储 OSD 归置组 PG", ("store_crush.pptx::1", "store_raft.pptx::1")),

        # 4) standalone_guard (10 题)：单页独立考点（含首位翻转测试 + 唯一金页恰卡在第 5 名末席的硬核防误替测试 q27/q28）
        EvalQuery("q19", "standalone_guard", "SYN 同步报文 初始序号 半连接队列", ("net_tcp.pptx::6",)),
        EvalQuery("q20", "standalone_guard", "Belady异常 栈式算法 LRU 最近最少使用", ("os_vm.pptx::5",)),
        EvalQuery("q21", "standalone_guard", "UDP 首部 8字节 无拥塞控制 实时音视频", ("net_tcp.pptx::8",)),
        EvalQuery("q22", "standalone_guard", "RAW 写后读冒险 旁路转发 Forwarding Load-Use", ("arch_cpu.pptx::8",)),
        EvalQuery("q23", "standalone_guard", "两比特饱和计数器 BTB 分支目标缓冲 静态预测", ("arch_cpu.pptx::9",)),
        EvalQuery("q24", "standalone_guard", "空闲让进 忙则等待 有限等待 让权等待", ("os_sync.pptx::1",)),
        EvalQuery("q25", "standalone_guard", "局部性原理 缺页异常 按需调页 页框分配", ("os_vm.pptx::1",)),
        EvalQuery("q26", "standalone_guard", "成员变更 防止双多数派脑裂 单步增删节点", ("store_raft.pptx::7",)),
        EvalQuery("q27", "standalone_guard", "CRUSH 伪随机分布 权重层级 故障域选择 InstallSnapshot", ("store_raft.pptx::6",)),
        EvalQuery("q28", "standalone_guard", "BGP 路由属性 Local_Pref AS_PATH MED 选路 边界网关 吞吐", ("net_bgp.pptx::7",)),

        # 5) boundary_honest (4 题)：理论物理边界（答案在 p-1、跨空页 p+2 或无续接标记零分后页）
        EvalQuery("q29", "boundary_honest", "磁盘阵列 RAID 条带化 奇偶校验", ("arch_io.pptx::7", "arch_io.pptx::8")),
        EvalQuery("q30", "boundary_honest", "连续内存分配 伙伴系统 外部碎片 2的幂次", ("os_vm.pptx::7", "os_vm.pptx::9")),
        EvalQuery("q31", "boundary_honest", "成员变更 配置冷热切换 单步增删节点", ("store_raft.pptx::7", "store_raft.pptx::8")),
        EvalQuery("q32", "boundary_honest", "Raft 日志复制 当前任期多数派确认", ("store_raft.pptx::4", "store_raft.pptx::5")),
    ]
    return decks, queries


def _naive_bidirectional_search(index: BM25Index, query: str, scope: str | None = None) -> list[Hit]:
    """反面对照臂：无前缀保护的全榜双向线性邻页加权（复现首位翻转与零分邻页白嫖退化）。"""
    raw = index._raw_scores(query)
    if not raw:
        return []
    combined: dict[int, float] = {}
    for idx, chunk in enumerate(index.chunks):
        s_self = raw.get(idx, 0.0)
        prev_idx = index._page_lookup.get((chunk.file, chunk.page - 1))
        next_idx = index._page_lookup.get((chunk.file, chunk.page + 1))
        s_prev = raw.get(prev_idx, 0.0) if prev_idx is not None else 0.0
        s_next = raw.get(next_idx, 0.0) if next_idx is not None else 0.0
        score = s_self + 0.30 * s_prev + 0.15 * s_next
        if score > 0.0:
            combined[idx] = score
    ranked = sorted(combined.items(), key=lambda kv: (-kv[1], kv[0]))
    if scope is not None:
        ranked = [(i, s) for i, s in ranked if index.chunks[i].file == scope]
    return [
        Hit(chunk=index.chunks[i], score=round(s, 4), rank=r)
        for r, (i, s) in enumerate(ranked[:EVAL_TOPK], start=1)
    ]


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    pos = min(len(ordered) - 1, max(0, int(round((len(ordered) - 1) * pct))))
    return ordered[pos]


def evaluate_corpus(chunks: list[Chunk], queries: list[EvalQuery]) -> dict:
    if not queries:
        raise ValueError("queries must not be empty")
    t0 = time.perf_counter()
    index = BM25Index(chunks)
    build_ms = round((time.perf_counter() - t0) * 1000, 2)

    strategies = {
        "baseline": lambda q, sc: index.search(q, topk=EVAL_TOPK, scope=sc),
        "naive_bidirectional": lambda q, sc: _naive_bidirectional_search(index, q, scope=sc),
        "neighbor_only": lambda q, sc: index.search_context(q, topk=EVAL_TOPK, scope=sc, enable_cross_file=False),
        "full_rerank": lambda q, sc: index.search_context(q, topk=EVAL_TOPK, scope=sc, enable_cross_file=True),
    }

    per_index_base: list[tuple[float, bool]] = []
    arm_reports: dict[str, dict] = {}

    for arm_name, fn in strategies.items():
        latencies_ms: list[float] = []
        recalls: list[float] = []
        hit1_flags: list[int] = []
        full_flags: list[int] = []
        same_file_flags: list[int] = []
        mrrs: list[float] = []
        gained = 0
        degraded = 0
        standalone_degraded = 0
        by_category: dict[str, list[float]] = {}

        for idx_q, item in enumerate(queries):
            if not item.gold_keys:
                raise ValueError("gold_keys must not be empty")
            s0 = time.perf_counter()
            hits = fn(item.question, item.scope)
            latencies_ms.append((time.perf_counter() - s0) * 1000)

            hit_keys = [h.chunk.key for h in hits]
            hit_set = set(hit_keys)
            gold_set = set(item.gold_keys)
            gold_files = {k.split("::", 1)[0] for k in gold_set}
            hit_files = {h.chunk.file for h in hits}

            rec = len(hit_set & gold_set) / len(gold_set)
            h1 = bool(hit_keys and hit_keys[0] in gold_set)
            rr = 0.0
            for r, k in enumerate(hit_keys, start=1):
                if k in gold_set:
                    rr = 1.0 / r
                    break

            recalls.append(rec)
            hit1_flags.append(int(h1))
            full_flags.append(int(gold_set <= hit_set))
            same_file_flags.append(int(bool(hit_files & gold_files)))
            mrrs.append(rr)
            by_category.setdefault(item.category, []).append(rec)

            if arm_name == "baseline":
                per_index_base.append((rec, h1))
            else:
                base_rec, base_h1 = per_index_base[idx_q]
                if rec > base_rec + 1e-9:
                    gained += 1
                elif rec < base_rec - 1e-9:
                    degraded += 1
                if item.category == "standalone_guard" and (rec < base_rec - 1e-9 or (base_h1 and not h1)):
                    standalone_degraded += 1

        n = len(queries)
        arm_reports[arm_name] = {
            "hit_at_1": round(sum(hit1_flags) / n, 4),
            "anchor_recall_at_5": round(statistics.mean(recalls), 4),
            "full_evidence_at_5": round(sum(full_flags) / n, 4),
            "same_file_at_5": round(sum(same_file_flags) / n, 4),
            "mrr_at_5": round(statistics.mean(mrrs), 4),
            "gained_queries": gained,
            "degraded_queries": degraded,
            "standalone_degraded": standalone_degraded,
            "p50_ms": round(_percentile(latencies_ms, 0.50), 3),
            "p95_ms": round(_percentile(latencies_ms, 0.95), 3),
            "category_recall_at_5": {
                cat: round(statistics.mean(vals), 4) for cat, vals in sorted(by_category.items())
            },
        }

    return {
        "n_chunks": len(chunks),
        "total_queries": len(queries),
        "topk": EVAL_TOPK,
        "index_build_ms": build_ms,
        "arms": arm_reports,
    }


def evaluate_builtin() -> dict:
    decks, queries = builtin_benchmark()
    return evaluate_corpus(build_chunks(decks), queries)


def _load_external(corpus_dir: Path, questions_path: Path) -> tuple[list[Chunk], list[EvalQuery]]:
    if not corpus_dir.is_dir() or not questions_path.is_file():
        raise ValueError("外部目录或题集文件不存在")
    raw_items = json.loads(questions_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list) or not raw_items:
        raise ValueError("外部题集必须为非空 JSON 数组")
    queries: list[EvalQuery] = []
    for it in raw_items:
        if not isinstance(it, dict):
            raise ValueError("题集条目必须为 JSON 对象")
        raw_gold = it.get("gold_keys")
        if not isinstance(raw_gold, list) or not raw_gold or not all(
            isinstance(k, str) and "::" in k for k in raw_gold
        ):
            raise ValueError("gold_keys 必须为非空字符串数组（格式 file::page）")
        question = it.get("question")
        if not isinstance(question, str) or not question.strip():
            raise ValueError("question 必须为非空字符串")
        scope = it.get("scope")
        if scope is not None and not isinstance(scope, str):
            raise ValueError("scope 必须为字符串或 null")
        queries.append(
            EvalQuery(
                qid=str(it.get("id") or len(queries) + 1),
                category=str(it.get("category") or it.get("type") or "custom"),
                question=question.strip(),
                gold_keys=tuple(raw_gold),
                scope=scope,
            )
        )
    paths = sorted(p for p in corpus_dir.iterdir() if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS)
    if not paths:
        raise ValueError("指定课件目录中未找到可提取的 .pptx/.pdf 文件")
    results = [extract_any(p) for p in paths]
    return build_chunks(results), queries


def _format_markdown(report: dict) -> str:
    lines = [
        f"语料规模：{report['n_chunks']} 页（chunks） | 评测题数：{report['total_queries']} | 建索引：{report['index_build_ms']} ms",
        "",
        "| 策略臂 | Hit@1 | Anchor Recall@5 | Full-Evidence@5 | Same-File@5 | MRR@5 | 获益/退化题 | 独立题退化 | p50 / p95 (ms) |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    labels = {
        "baseline": "Baseline (纯单页 BM25)",
        "naive_bidirectional": "Naive Bidirectional (无锁双向加权)",
        "neighbor_only": "Neighbor-Only (保四争一+邻页)",
        "full_rerank": "Full Rerank (006 完整方案)",
    }
    for key in ("baseline", "naive_bidirectional", "neighbor_only", "full_rerank"):
        a = report["arms"][key]
        lines.append(
            f"| {labels[key]} | {a['hit_at_1']:.1%} | {a['anchor_recall_at_5']:.1%} | "
            f"{a['full_evidence_at_5']:.1%} | {a['same_file_at_5']:.1%} | {a['mrr_at_5']:.3f} | "
            f"+{a['gained_queries']} / -{a['degraded_queries']} | {a['standalone_degraded']} | "
            f"{a['p50_ms']:.2f} / {a['p95_ms']:.2f} |"
        )
    return "\n".join(lines)


def run(argv: list[str] | None = None) -> int:
    parser = _EvalArgumentParser(description=__doc__)
    parser.add_argument("--corpus-dir", type=Path, default=None)
    parser.add_argument("--questions", type=Path, default=None)
    parser.add_argument("--json", action="store_true", dest="as_json")
    try:
        args = parser.parse_args(argv)
    except _EvalParserError:
        print("Error: 命令行参数无效", file=sys.stderr)
        return 1
    except SystemExit as exc:
        return 0 if exc.code in (None, 0) else 1

    if (args.corpus_dir is None) ^ (args.questions is None):
        print("Error: --corpus-dir 与 --questions 必须同时指定", file=sys.stderr)
        return 1
    try:
        if args.corpus_dir is not None and args.questions is not None:
            chunks, queries = _load_external(args.corpus_dir, args.questions)
            report = evaluate_corpus(chunks, queries)
        else:
            decks, queries = builtin_benchmark()
            report = evaluate_corpus(build_chunks(decks), queries)
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError) as exc:
        print(f"Error: 评测输入无效 ({type(exc).__name__})", file=sys.stderr)
        return 1

    if args.as_json:
        print(json.dumps(report, ensure_ascii=False))
    else:
        print(_format_markdown(report))
    return 0


def main() -> None:
    code = run()
    if code:
        raise SystemExit(code)


if __name__ == "__main__":
    main()
