#!/usr/bin/env python3
"""CC 游戏厅：每日 SQLite 备份（保留最近 14 份）"""
import os, sqlite3, glob, time

DB = "/var/lib/games-portal/app.db"
OUT = "/var/backups/games-portal"
os.makedirs(OUT, exist_ok=True)
dst = os.path.join(OUT, "app-%s.db" % time.strftime("%Y%m%d-%H%M%S"))
src = sqlite3.connect(DB)
bak = sqlite3.connect(dst)
src.backup(bak)
bak.close(); src.close()
files = sorted(glob.glob(os.path.join(OUT, "app-*.db")))
for f in files[:-14]:
    os.remove(f)
print("backup ok", dst, "total", len(files[-14:]))
