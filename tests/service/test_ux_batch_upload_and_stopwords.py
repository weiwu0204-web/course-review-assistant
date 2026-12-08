"""012 批量上传、表单联动细节与 BM25 中文疑问停用词优化测试。"""

from fastapi.testclient import TestClient

from app.api.service_routes import create_service_app
from app.courses.service import ReviewService
from app.infrastructure.database import Database
from app.infrastructure.object_store import LocalObjects
from app.services.citation import CitationVerifier
from app.services.kb import KnowledgeBase
from app.services.qa import answer_stream
from app.services.retriever import BM25Index, Chunk, query_tokens, tokenize


def test_cn_question_stopwords_do_not_hijack_definition_lookup():
    # 共享 tokenize 保持文档索引纯净，不误删「意思表示」等专业词
    assert "意思" in tokenize("意思表示")
    # 查询侧过滤疑问词，纯疑问词查询自动回退不为空
    toks = query_tokens("ceph是什么？")
    assert "ceph" in toks
    assert "什么" not in toks
    assert "是什" not in toks
    assert query_tokens("什么？") == ["什么"]

    chunks = [
        Chunk(
            key="ceph.pptx::1",
            file="ceph.pptx",
            page=1,
            title="Ceph 简介",
            text="Ceph 简介与定位：Ceph 是一个统一、开源的分布式存储系统，提供对象存储、块存储与文件存储。",
        ),
        Chunk(
            key="ceph.pptx::13",
            file="ceph.pptx",
            page=13,
            title="为什么使用 Podman？",
            text="为什么使用 Podman？Ceph Reef 推荐 Podman 替代 Docker，安装 Podman 容器环境。",
        ),
    ]
    index = BM25Index(chunks)
    hits = index.search_context("ceph是什么？", topk=2)
    assert hits
    assert hits[0].chunk.page == 1


def test_demo_answer_clearly_explains_keyword_preview_mode():
    chunks = [
        Chunk(
            key="ceph.pptx::1",
            file="ceph.pptx",
            page=1,
            title="Ceph 简介",
            text="Ceph 是统一分布式存储系统，提供高可用对象、块和文件存储。",
        ),
    ]
    index = BM25Index(chunks)
    kb = KnowledgeBase(
        kb_id="kb-demo",
        course_name="分布式存储",
        files=["ceph.pptx"],
        chunks=chunks,
        course_terms=set(),
        index=index,
        verifier=CitationVerifier(chunks, index),
        n_pages=1,
        n_chars=len(chunks[0].text),
    )
    events = list(answer_stream("ceph是什么？", kb, demo=True, history_sink=lambda *_: None))
    deltas = "".join(e["text"] for e in events if e.get("type") == "delta")
    assert "未绑定个人 API Key" in deltas
    assert "关键词检索" in deltas


def test_workspace_supports_batch_upload_exam_hint_and_exercise_style_guard(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = Database(f"sqlite:///{(tmp_path / 'state.db').as_posix()}")
    db.initialize()
    service = ReviewService(db, LocalObjects(tmp_path / "objects"))
    try:
        with TestClient(create_service_app(service)) as client:
            html = client.get("/").text
            ws_js = client.get("/assets/workspace.js").text
            assert 'id="exam-empty-hint"' in html
            assert "multiple" in html
            assert "syncStyleOptions" in ws_js
            assert "validateSelectedFiles" in ws_js
            assert "failedFiles" in ws_js
            assert "表格化" in ws_js
            assert "习题生成" in ws_js
    finally:
        db.close()
