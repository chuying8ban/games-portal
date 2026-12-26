# CC 游戏厅 · games.ccbase.top

一个自建的小游戏社区站：邮箱注册登录、游戏封面、评分评论、用户投稿 + 审核后台、心愿墙、游戏进度云存档，
外加自研物理合成游戏《合成大奶娃》。

线上：https://games.ccbase.top/ （Cloudflare Tunnel → 源站 nginx 127.0.0.1:8443 → FastAPI 127.0.0.1:8047）

## 技术栈

- 后端：Python 3 + FastAPI + Uvicorn（2 workers）+ SQLite（标准库 sqlite3，无 ORM）
- 模板：Jinja2（服务端渲染，无前端框架）
- 前端：原生 CSS（深浅色 token 主题，跟随系统 + 手动切换）+ 少量原生 JS
- 静态资源：官方游戏 `site/<slug>/`、用户投稿 `/var/www/games/u-<slug>/`、封面 `/var/www/games-media/covers/`
- 邮件：阿里云 DirectMail（AccessKey 签名）或 QQ SMTP，可切换（`GP_MAIL_PROVIDER`）
- 部署：`deploy.sh` 一键 rsync + systemd + nginx + 公网回读

## 目录

```
app/main.py            # 全部路由与数据访问（约 1000 行）
app/templates/          # 19 个 Jinja2 模板
app/static/style.css    # 全站样式（浅/深色 token 化）
app/static/covers/      # 6 张官方封面（800x500 jpg）
site/<slug>/            # 6 个官方游戏（单文件 HTML，纯前端）
nailong/                # 《合成大奶娃》源码（Matter.js 物理合成）
  ├── index.html game.js shapes.js hulls.js sfx.js
  ├── sprites/*.png     # 11 级奶娃贴图
  └── sfx/*.mp3         # 奶龙原声梗音（笑/点击/投放/结束，B站素材裁剪）
nginx-443.conf          # nginx 站户（限流 + 安全头 + 真实 IP + /admin /api /auth 分区）
nginx-80.conf           # ACME 挑战 + 301
deploy.sh               # 一键部署（rsync → .env → systemd → nginx → 公网回读自检）
backup.py               # SQLite 每日在线备份（保留 14 份）
offsite-backup.sh       # 备份经 Tailscale rsync 到 Mac
raw/                    # 早期 Gemini 导出的原始 HTML（素材留档）
```

## 功能

- 账号：邮箱注册（6 位验证码，60s 冷却，10 分钟有效）+ 登录（失败 10 次锁 10 分钟）+ 修改密码 + 忘记密码（重置码）
- 游戏：首页平铺全部游戏、游戏详情（封面/简介/试玩/评分/评论）、游玩页（iframe）
- 评分：1–5 星，评分人数 ≥ 10 才展示平均分（`RATING_MIN`）
- 评论：登录用户可评论，长度限制，管理员可删
- 投稿：登录用户上传 HTML 游戏（≤ 8MB）→ 管理员审核（通过 / 拒绝填原因）→ 上架
- 心愿墙：游客可许愿、点「想要」（同浏览器去重），后台可标记已实现/删除
- 后台 `/admin`：统计卡、待审核、已拒绝、已上架、心愿墙、评论、用户（设/撤管理员）、操作日志（`admin_log`）
- 云存档：登录用户 localStorage 自动同步（`GET/POST /api/save`，15s 轮询 + pagehide 即时推）
- 其它：`/terms` `/privacy` `/about`、404 页、favicon、深浅色主题、移动端适配（底部 dock）

## 安全

- nginx 限流：全站 25r/s（burst 60）、`/api/` 6r/s、`/login|register|verify|forgot|reset` 12/min、`/admin` 20/min
- 安全头：HSTS、CSP（主站）、X-Frame-Options、X-Content-Type-Options、Referrer-Policy、Permissions-Policy、server_tokens off
- 应用层：CSRF Origin/Referer 校验、PBKDF2-SHA256 密码哈希（12 万轮）、参数化 SQL、Cookie `HttpOnly+Secure+SameSite=Lax`
- 投稿游戏用 `Content-Security-Policy: sandbox` 隔离（不透明源，读不到 cookie / localStorage）
- 管理员敏感操作审计（`admin_log` 表）；管理员会话与普通会话同寿命（30 天）
- 源站不公网暴露（Cloudflare Tunnel，nginx 只监听 127.0.0.1:8443）；ufw 只放行 22/80/443/8090 + tailscale0
- SSH：仅密钥、`PermitRootLogin prohibit-password`、MaxAuthTries 3；fail2ban sshd jail
- 备份：每日 04:30 SQLite 在线备份（本机 14 份）+ 04:40 Tailscale 同步到 Mac

## 数据库表

`users`（邮箱/昵称/密码哈希/is_admin）· `games`（slug/title/tagline/status/author_id）· `comments` ·
`ratings`（users×games 唯一）· `wishes` · `saves`（user_id 主键，localStorage 整包 JSON）·
`pending_reg`（注册验证码）· `pending_reset`（重置码，5 次错误作废）· `admin_log`

## 部署（本地 → 服务器）

依赖：`~/.ssh/study_deploy_ed25519` 免密到 `root@<服务器IP>`。

```bash
./deploy.sh      # 同步代码/静态/nginx → 生成 .env → 重启 systemd → 公网回读自检
```

服务器上的关键路径：

- `/opt/games-portal/app/`（uvicorn `games-portal.service`，127.0.0.1:8047）
- `/opt/games-portal/.env`（`GP_SECRET` / `GP_SMTP_*` / `GP_ALIYUN_*`，不入库）
- `/var/lib/games-portal/app.db`
- `/var/www/games/`（官方 + `danaowa/` + `u-*` 投稿）
- `/var/www/games-media/covers/`
- `/etc/systemd/system/games-tunnel.service` + `/root/.config/games-portal/tunnel_token`

## 环境变量（`.env`，不进仓库）

| 变量 | 说明 |
|---|---|
| `GP_SECRET` | 会话签名密钥（随机 64 hex） |
| `GP_DB` | SQLite 路径 |
| `GP_GAMES_ROOT` / `GP_MEDIA_ROOT` | 静态根目录 |
| `GP_MAIL_PROVIDER` | `aliyun` 或 `smtp` |
| `GP_SMTP_HOST/PORT/USER/PASS` | QQ SMTP 兜底 |
| `GP_ALIYUN_AK/SK/DM_ACCOUNT/DM_FROM_NAME` | 阿里云邮件推送 |
| `GP_ADMIN_EMAILS` | 注册即管理员的邮箱（逗号分隔，源码内还有默认值） |
