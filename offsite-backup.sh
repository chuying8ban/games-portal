#!/bin/bash
# CC 游戏厅：把最新备份同步到 Mac（经 Tailscale），远端保留 14 份
set -u
KEY="${GP_OFFSITE_KEY:-/root/.ssh/mac_ops}"
HOST="${GP_OFFSITE_HOST:-a29285@<mac-tailscale-ip>}"
REMOTE=/Users/a29285/ChenC/backups/games-portal
SSH_OPTS="-i $KEY -o BatchMode=yes -o StrictHostKeyChecking=no -o ConnectTimeout=15"
ssh $SSH_OPTS "$HOST" "mkdir -p $REMOTE" || { echo "$(date '+%F %T') offsite fail: ssh"; exit 1; }
rsync -az --timeout=60 -e "ssh $SSH_OPTS" /var/backups/games-portal/ "$HOST:$REMOTE/" || { echo "$(date '+%F %T') offsite fail: rsync"; exit 1; }
ssh $SSH_OPTS "$HOST" "ls -1t $REMOTE/app-*.db 2>/dev/null | tail -n +15 | xargs -r rm -f" >/dev/null 2>&1
echo "$(date '+%F %T') offsite ok"
