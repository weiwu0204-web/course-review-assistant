"""011 服务版 UI 视觉升级（零渐变纸感墨绿）与原创 Favicon 测试。"""

from fastapi.testclient import TestClient

from app.api.service_routes import create_service_app
from app.courses.service import ReviewService
from app.infrastructure.database import Database
from app.infrastructure.object_store import LocalObjects


def _setup(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = Database(f"sqlite:///{(tmp_path / 'state.db').as_posix()}")
    db.initialize()
    service = ReviewService(db, LocalObjects(tmp_path / "objects"))
    return create_service_app(service), db


def test_favicon_ico_and_svg_served_same_origin_with_strict_csp(tmp_path):
    app, db = _setup(tmp_path / "fav")
    try:
        with TestClient(app) as client:
            home = client.get("/")
            assert home.status_code == 200
            csp = home.headers.get("content-security-policy", "")
            directives = {
                part.split()[0]: " ".join(part.split()[1:])
                for part in (p.strip() for p in csp.split(";")) if part
            }
            assert directives.get("img-src") == "'self'"
            assert directives.get("style-src") == "'self'"
            assert directives.get("script-src") == "'self'"
            assert 'href="/favicon.ico"' in home.text
            assert 'href="/assets/favicon.svg' in home.text

            ico = client.get("/favicon.ico")
            assert ico.status_code == 200
            assert "icon" in ico.headers.get("content-type", "")
            assert "max-age=86400" in ico.headers.get("cache-control", "")
            assert ico.headers.get("x-content-type-options") == "nosniff"
            # 标准 ICO 头：\x00\x00\x01\x00 + 2 张图层（16px & 32px）
            assert ico.content[:6] == b"\x00\x00\x01\x00\x02\x00"

            svg = client.get("/assets/favicon.svg")
            assert svg.status_code == 200
            assert "image/svg+xml" in svg.headers.get("content-type", "")
            assert "no-store" in svg.headers.get("cache-control", "")
            assert svg.headers.get("x-content-type-options") == "nosniff"
            assert "<svg" in svg.text
            assert "gradient" not in svg.text.lower()
    finally:
        db.close()


def test_paper_ink_zero_gradient_ui_and_dom_contract_preserved(tmp_path):
    app, db = _setup(tmp_path / "ui")
    try:
        with TestClient(app) as client:
            html = client.get("/").text
            css = client.get("/assets/workspace.css").text
            ws_js = client.get("/assets/workspace.js").text
            hb_js = client.get("/assets/handbook.js").text

            # 零渐变约束与严格 CSP（无内联 style= / onclick= / data: 图标）
            assert "gradient(" not in css.lower()
            assert "style=" not in html
            assert "onclick=" not in html
            assert "data:image" not in html

            # 新增视觉与交互元素
            assert 'id="account-avatar"' in html
            assert 'id="upload-dropzone"' in html
            assert 'id="upload-file-name"' in html
            assert "welcome-shell" in html
            assert "ArrowRight" in ws_js
            assert "dragover" in ws_js
            assert "dataset.status" in hb_js

            # 既有全部关键 DOM ID 契约保持不变
            for dom_id in (
                "login-panel", "login-form", "signup-form", "signup-invite-wrap",
                "workspace", "workspace-tabs", "tab-materials", "tab-handbook", "tab-study",
                "panel-materials", "panel-handbook", "panel-study", "upload-form",
                "selection-bar", "batch-state", "handbook-preview", "ask-form",
                "answer", "sources", "citation-status", "kb-scope", "settings-dialog",
            ):
                assert f'id="{dom_id}"' in html
    finally:
        db.close()
