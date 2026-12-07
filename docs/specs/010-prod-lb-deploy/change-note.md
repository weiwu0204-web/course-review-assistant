---
status: current
verified: 7dd145d
---

# 010 · 生产级 Nginx 双 API 负载均衡与 HTTPS 部署配置（Change Note）

- **变更级别**：`M`（仅新增生产部署编排、Nginx 负载均衡/HTTPS 模板、上线手册与配置校验测试；不修改应用代码、数据库结构或桌面版基线）。
- **核心改动**：
  1. `deploy/compose.yaml`：透传 `007` 新增的注册、Cookie 安全与反代环境变量（保持默认安全值与本机单实例预览 100% 兼容）。
  2. `deploy/compose.prod.yaml`：生产覆盖编排，关闭 `api` 宿主机直连端口，增加对称 `api2` 实例与 `nginx:1.27-alpine` 公网入口。
  3. `deploy/nginx/http-bootstrap.conf.template` & `https-lb.conf.template`：引导模板仅放行 ACME challenge 绝不代理明文业务流量；正式模板使用 `nginx:1.27.5-alpine` + `resolver 127.0.0.11` + `zone` + `resolve` 实现容器重建动态换 IP 负载均衡、`80`/`443` `default_server` 拒绝裸 IP 与未知 Host、`www` → 主域名 301（含 HSTS）、SSE `proxy_buffering off` + `300s` 读超时、`client_max_body_size 55m`、`$remote_addr` 防 XFF 伪造与 TLS 1.2/1.3。
  4. `docs/runbooks/prod-deploy.md`：Ubuntu 24.04 逐行上线、Certbot 标准 `renewal-hooks/deploy` 续期钩子与单节点故障摘除/重建演练手册。
- **Codex SRE 盲审闭环（`gpt-6.2-sol` / `max`）**：已修复全部 1 条 P0（去除引导模板明文业务代理）、6 条 P1（统一双 API 生产默认环境变量、解除 Nginx 对双 API 健康的硬阻塞、引入动态 DNS `resolve`、补齐 80/443 `default_server` 拒访问、改用 Certbot 标准 deploy hook、明确分支检出说明）与 4 条 P2。
- **回滚方式**：纯部署配置与文档新增，可直接 Revert PR；本机预览默认仅使用 `deploy/compose.yaml` 不受影响。
