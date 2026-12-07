---
status: current
verified: 7dd145d
---

# 公网生产部署手册（Ubuntu 24.04 · Nginx 双 API 负载均衡 + HTTPS）

本手册面向单台 2核 4G+ 云服务器（Ubuntu 24.04 LTS），通过 `deploy/compose.yaml` + `deploy/compose.prod.yaml` 启动 **Nginx（唯一公网入口） + `api` / `api2` 双无状态 API 负载均衡 + 独立 `worker` + MySQL 8 + Redis 7 + SeaweedFS**，并配置免费 Let's Encrypt HTTPS 证书。

## 1. 前置检查
1. 域名 DNS 已添加两条 `A` 记录（`@` 与 `www`）指向服务器公网 IP。
2. 云服务器防火墙仅放行 **`22`、`80`、`443`**，不暴露 MySQL / Redis / SeaweedFS / API 内部端口。

## 2. 安装 Docker 与 Certbot（首次执行）
```bash
sudo apt-get update && sudo apt-get install -y ca-certificates curl git certbot
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker "$USER"
sudo mkdir -p /var/www/certbot /etc/letsencrypt
```
*(执行 `newgrp docker` 或重新 SSH 登录使 docker 权限生效。)*

## 3. 拉取代码并生成 `.service.env`
```bash
git clone https://github.com/weiwu0204-web/course-review-assistant.git
cd course-review-assistant
cp .service.env.example .service.env
```
编辑 `.service.env`（所有密钥可用 `openssl rand -base64 24 | tr -dc 'A-Za-z0-9' | head -c 24` 生成，**严禁提交进 Git**）：
```ini
PPT_SERVICE_DOMAIN=你的主域名（例如 example.top）
PPT_DB_ROOT_PASSWORD=<随机24位字母数字>
PPT_DB_PASSWORD=<随机24位字母数字>
PPT_SERVICE_S3_ACCESS_KEY=<随机24位字母数字>
PPT_SERVICE_S3_SECRET_KEY=<随机24位字母数字>
PPT_SERVICE_CREDENTIAL_SECRET=<随机32位字母数字>

PPT_SERVICE_GENERATOR=byok
PPT_SERVICE_SIGNUP_MODE=invite
PPT_SERVICE_SIGNUP_INVITE_CODE=<你的邀请码>
PPT_SERVICE_COOKIE_SECURE=true
PPT_SERVICE_PUBLIC_ORIGIN=https://你的主域名
PPT_SERVICE_TRUSTED_PROXY_HOPS=1
```
*(若希望零成本纯演示，可将 `PPT_SERVICE_GENERATOR=demo`；建议配合 `invite` 模式防止公网刷库。)*

## 4. 第一阶段：HTTP 引导启动并申请免费 HTTPS 证书
```bash
PPT_SERVICE_NGINX_TEMPLATE=./nginx/http-bootstrap.conf.template \
  docker compose --env-file .service.env -p ppt-review-prod \
  -f deploy/compose.yaml -f deploy/compose.prod.yaml up -d --build
```
等待容器就绪后，用 Certbot 一次性为主域名与 `www` 签发免费证书：
```bash
sudo certbot certonly --webroot -w /var/www/certbot \
  -d 你的主域名 -d www.你的主域名 \
  --email 你的邮箱 --agree-tos --no-eff-email
```

## 5. 第二阶段：切换正式 HTTPS 双 API 负载均衡
证书签发成功后，默认模板即为 `./nginx/https-lb.conf.template`，直接重建 `nginx` 容器生效：
```bash
docker compose --env-file .service.env -p ppt-review-prod \
  -f deploy/compose.yaml -f deploy/compose.prod.yaml up -d --force-recreate nginx
```
创建首个演示账号（可选）：
```bash
docker compose --env-file .service.env -p ppt-review-prod \
  -f deploy/compose.yaml -f deploy/compose.prod.yaml exec api \
  python -m scripts.service_admin create-user alice
```

## 6. 验收与单节点故障摘除演练
1. 浏览器访问 `https://你的主域名`：确认地址栏显示 HTTPS 绿锁，且 `http://` 与 `https://www.` 均自动 301 跳转至 `https://你的主域名`。
2. 就绪与巡检自检：
   ```bash
   curl -fsS https://你的主域名/health/ready
   docker compose --env-file .service.env -p ppt-review-prod \
     -f deploy/compose.yaml -f deploy/compose.prod.yaml exec api \
     python -m scripts.service_admin inspect-jobs
   ```
3. **负载均衡与故障摘除演练**：手动停止 `api` 容器（`docker compose ... stop api`），刷新网页并登录/查看课程，确认 Nginx 自动将流量切至 `api2` 无报错；再执行 `docker compose ... start api` 恢复双节点。
4. **证书自动续期**：在 `sudo crontab -e` 中加入：
   ```cron
   0 4 * * * certbot renew --quiet --deploy-hook "docker compose --env-file /root/course-review-assistant/.service.env -p ppt-review-prod -f /root/course-review-assistant/deploy/compose.yaml -f /root/course-review-assistant/deploy/compose.prod.yaml exec -T nginx nginx -s reload"
   ```
