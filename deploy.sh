#!/usr/bin/env bash
# 部署 CC 游戏厅（FastAPI 社区版）到 games.ccbase.top
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
# 部署目标放本地 .deploy.env（已 gitignore），例如：
#   GP_DEPLOY_HOST=root@<服务器IP>
#   GP_DEPLOY_KEY=$HOME/.ssh/study_deploy_ed25519
[ -f "$ROOT/.deploy.env" ] && . "$ROOT/.deploy.env"
HOST="${GP_DEPLOY_HOST:?set GP_DEPLOY_HOST in .deploy.env}"
KEY="${GP_DEPLOY_KEY:-$HOME/.ssh/study_deploy_ed25519}"
SSH_OPTS=(-o BatchMode=yes -i "$KEY" -o IdentitiesOnly=yes)
RSH="ssh ${SSH_OPTS[*]}"

say(){ printf '\n\033[1;33m== %s\033[0m\n' "$*"; }

say "1/5 同步应用代码"
ssh "${SSH_OPTS[@]}" $HOST 'mkdir -p /opt/games-portal /var/lib/games-portal /var/www/games-media/covers'
rsync -az --delete --exclude '__pycache__' -e "$RSH" "$ROOT/app/" $HOST:/opt/games-portal/app/

say "2/5 静态资源与封面"
rsync -az -e "$RSH" "$ROOT/site/" $HOST:/var/www/games/
rsync -az -e "$RSH" "$ROOT/nailong/" $HOST:/var/www/games/danaowa/
rsync -az -e "$RSH" "$ROOT/app/static/covers/" $HOST:/var/www/games-media/covers/

say "3/5 生成 .env（SMTP 凭据从服务器本地读，不进仓库）"
ssh "${SSH_OPTS[@]}" $HOST 'bash -s' <<'REMOTE'
set -e
if [ ! -f /opt/games-portal/.env ]; then
  SEC=$(python3 -c "import secrets;print(secrets.token_hex(32))")
  MU=$(grep '^MAIL_USER=' /root/.masez-probe-smtp.env | cut -d= -f2-)
  MP=$(grep '^MAIL_PASS=' /root/.masez-probe-smtp.env | cut -d= -f2-)
  cat > /opt/games-portal/.env <<EOF
GP_SECRET=$SEC
GP_DB=/var/lib/games-portal/app.db
GP_GAMES_ROOT=/var/www/games
GP_MEDIA_ROOT=/var/www/games-media
GP_SMTP_HOST=smtp.qq.com
GP_SMTP_PORT=465
GP_SMTP_USER=$MU
GP_SMTP_PASS=$MP
EOF
  chmod 600 /opt/games-portal/.env
fi
cat > /etc/systemd/system/games-portal.service <<'UNIT'
[Unit]
Description=CC 游戏厅 (FastAPI, games.ccbase.top)
After=network.target

[Service]
WorkingDirectory=/opt/games-portal
EnvironmentFile=/opt/games-portal/.env
ExecStart=/opt/games-portal/.venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8047 --workers 2
Restart=always
RestartSec=2

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable games-portal >/dev/null 2>&1 || true
systemctl restart games-portal
sleep 2
systemctl is-active games-portal
chmod -R a+rX /var/www/games /var/www/games-media
REMOTE

say "4/5 nginx"
scp "${SSH_OPTS[@]}" "$ROOT/nginx-443.conf" $HOST:/etc/nginx/sites-available/games.ccbase.top
ssh "${SSH_OPTS[@]}" $HOST 'nginx -t && systemctl reload nginx && echo nginx-ok'

say "5/5 公网回读"
for u in "/" "/g/number-gun" "/login" "/register" "/submit" "/api/rate"; do
  printf "%-18s %s\n" "$u" "$(curl -s -o /dev/null -w '%{http_code}' --max-time 15 "https://games.ccbase.top$u")"
done
curl -s --max-time 15 https://games.ccbase.top/ | grep -o '<title>[^<]*' | head -1
