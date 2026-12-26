#!/usr/bin/env python3
"""CC 游戏厅：每日 SQLite 备份（保留最近 14 份）"""
import os, sqlite3, glob, time

DB = "/var/lib/games-portal/app.db"
OUT = "/var/backups/games-portal"
os.makedirs(OUT, mode=0o700, exist_ok=True)
os.chmod(OUT, 0o700)
dst = os.path.join(OUT, "app-%s.db" % time.strftime("%Y%m%d-%H%M%S"))
src = sqlite3.connect(DB)
bak = sqlite3.connect(dst)
src.backup(bak)
bak.close(); src.close()
os.chmod(dst, 0o600)
files = sorted(glob.glob(os.path.join(OUT, "app-*.db")))
for f in files[:-14]:
    os.remove(f)
print("backup ok", dst, "total", len(files[-14:]))
