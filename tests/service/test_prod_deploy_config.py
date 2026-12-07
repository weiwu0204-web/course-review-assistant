"""010 生产级 Nginx 双 API 负载均衡与 HTTPS 部署配置校验测试。"""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEPLOY = ROOT / "deploy"


def test_base_compose_forwards_007_auth_and_proxy_env():
    text = (DEPLOY / "compose.yaml").read_text(encoding="utf-8")
    for key in (
        "PPT_SERVICE_SIGNUP_MODE",
        "PPT_SERVICE_SIGNUP_INVITE_CODE",
        "PPT_SERVICE_COOKIE_SECURE",
        "PPT_SERVICE_PUBLIC_ORIGIN",
        "PPT_SERVICE_TRUSTED_PROXY_HOPS",
    ):
        assert key in text


def test_prod_compose_defines_dual_api_and_nginx_only_public_ports():
    text = (DEPLOY / "compose.prod.yaml").read_text(encoding="utf-8")
    assert "ports: !reset []" in text
    assert "\n  api2:\n" in text
    assert "\n  nginx:\n" in text
    assert 'NGINX_ENVSUBST_FILTER: ^PPT_SERVICE_DOMAIN$' in text
    assert '"80:80"' in text
    assert '"443:443"' in text
    assert "3306" not in text.split("nginx:")[1]
    assert "6379" not in text.split("nginx:")[1]


def test_nginx_templates_enforce_lb_sse_upload_real_ip_and_tls():
    boot = (DEPLOY / "nginx" / "http-bootstrap.conf.template").read_text(encoding="utf-8")
    https = (DEPLOY / "nginx" / "https-lb.conf.template").read_text(encoding="utf-8")

    for tpl in (boot, https):
        assert "server api:8000 max_fails=2 fail_timeout=10s;" in tpl
        assert "server api2:8000 max_fails=2 fail_timeout=10s;" in tpl
        assert "client_max_body_size 55m;" in tpl
        assert "proxy_buffering off;" in tpl
        assert "proxy_read_timeout 300s;" in tpl
        assert "proxy_set_header X-Forwarded-For $remote_addr;" in tpl
        assert "$proxy_add_x_forwarded_for" not in tpl
        assert "/.well-known/acme-challenge/" in tpl
        assert "server_tokens off;" in tpl

    assert "ssl_protocols TLSv1.2 TLSv1.3;" in https
    assert 'Strict-Transport-Security "max-age=31536000" always;' in https
    assert "return 301 https://${PPT_SERVICE_DOMAIN}$request_uri;" in https
    assert "server_name www.${PPT_SERVICE_DOMAIN};" in https
