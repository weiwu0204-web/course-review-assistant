---
status: current
verified: 7dd145d
---

# 010 · 生产级 Nginx 双 API 负载均衡与 HTTPS 部署配置（Change Note）

- **变更级别**：`M`（仅新增生产部署编排、Nginx 负载均衡/HTTPS 模板、上线手册与配置校验测试；不修改应用代码、数据库结构或桌面版基线）。
- **核心改动**：
  1. `deploy/compose.yaml`：透传 `007` 新增的注册、Cookie 安全与反代环境变量（保持默认安全值与本机单实例预览 100% 兼容）。
  2. `deploy/compose.prod.yaml`：生产覆盖编排，关闭 `api` 宿主机直连端口，增加对称 `api2` 实例与 `nginx:1.27-alpine` 公网入口。
  3. `deploy/nginx/http-bootstrap.conf.template` & `https-lb.conf.template`：双节点 `upstream api_pool`（`max_fails=2 fail_timeout=10s`）、`www` → 主域名 301、SSE `proxy_buffering off` + `300s` 读超时、`client_max_body_size 55m`、`$remote_addr` 防 XFF 伪造与 TLS 1.2/1.3 + HSTS。
  4. `docs/runbooks/prod-deploy.md`：Ubuntu 24.04 逐行上线、Certbot 免费证书与故障摘除演练手册。
- **回滚方式**：纯部署配置与文档新增，可直接 Revert PR；本机预览默认仅使用 `deploy/compose.yaml` 不受影响。
