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


def test_prod_compose_unifies_dual_api_env_and_nginx_resilience():
    text = (DEPLOY / "compose.prod.yaml").read_text(encoding="utf-8")
    assert "x-prod-api-env: &prod-api-env" in text
    assert text.count("<<: *prod-api-env") == 2
    assert "ports: !reset []" in text
    assert "\n  api2:\n" in text
    assert "image: nginx:1.27.5-alpine" in text
    assert "NGINX_ENVSUBST_FILTER: ^PPT_SERVICE_DOMAIN$" in text
    assert "create_host_path: false" in text
    # nginx 不硬依赖双 API 同时健康，确保单节点降级时也能冷启动/重建
    nginx_section = text.split("\n  nginx:\n")[1]
    assert "service_healthy" not in nginx_section
    assert '"80:80"' in nginx_section
    assert '"443:443"' in nginx_section


def test_http_bootstrap_never_proxies_plaintext_app_traffic():
    boot = (DEPLOY / "nginx" / "http-bootstrap.conf.template").read_text(encoding="utf-8")
    assert "listen 80 default_server;" in boot
    assert "return 444;" in boot
    assert "/.well-known/acme-challenge/" in boot
    assert "return 403;" in boot
    assert "proxy_pass" not in boot
    assert "upstream" not in boot


def test_https_nginx_enforces_dynamic_lb_sse_upload_real_ip_and_tls():
    https = (DEPLOY / "nginx" / "https-lb.conf.template").read_text(encoding="utf-8")

    # 动态 DNS 解析防容器重建换 IP
    assert "resolver 127.0.0.11 valid=10s ipv6=off;" in https
    assert "zone api_pool 64k;" in https
    assert "server api:8000 max_fails=2 fail_timeout=10s resolve;" in https
    assert "server api2:8000 max_fails=2 fail_timeout=10s resolve;" in https

    # 未知 Host 与裸 IP 拒绝
    assert "listen 80 default_server;" in https
    assert "listen 443 ssl default_server;" in https
    assert "ssl_reject_handshake on;" in https

    # 上传、SSE 防缓冲、防 XFF 伪造与 TLS/HSTS
    assert "client_max_body_size 55m;" in https
    assert "proxy_buffering off;" in https
    assert "proxy_read_timeout 300s;" in https
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in https
    assert "$proxy_add_x_forwarded_for" not in https
    assert "/.well-known/acme-challenge/" in https
    assert "server_tokens off;" in https
    assert "ssl_protocols TLSv1.2 TLSv1.3;" in https
    assert https.count('Strict-Transport-Security "max-age=31536000" always;') == 2
    assert "return 301 https://${PPT_SERVICE_DOMAIN}$request_uri;" in https
    assert "server_name www.${PPT_SERVICE_DOMAIN};" in https
