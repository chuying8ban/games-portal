"""CC 游戏厅 — FastAPI 应用：邮箱登录 / 评论 / 打分 / 上传审核"""
import os
import re
import json
import shutil
import time
import sqlite3
import hashlib
import hmac
import base64
import secrets
import smtplib
import ssl
import threading
import urllib.parse
import urllib.request
from email.message import EmailMessage
from pathlib import Path

from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, JSONResponse
from fastapi.templating import Jinja2Templates
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

BASE = Path(__file__).resolve().parent
DB_PATH = os.environ.get("GP_DB", "/var/lib/games-portal/app.db")
GAMES_ROOT = Path(os.environ.get("GP_GAMES_ROOT", "/var/www/games"))
MEDIA_ROOT = Path(os.environ.get("GP_MEDIA_ROOT", "/var/www/games-media"))
UPLOAD_TMP = Path(os.environ.get("GP_UPLOAD_TMP", "/var/lib/games-portal/pending"))  # 待审核投稿暂存，nginx 不直出
PBKDF2_ROUNDS = 600_000
PASSWORD_MAX = 128
SECRET = os.environ.get("GP_SECRET", "")
if len(SECRET) < 32:
    raise RuntimeError("GP_SECRET 未设置或过短（需 ≥32 字符随机串）；拒绝用默认密钥启动")
ADMIN_EMAILS = {e.strip().lower() for e in os.environ.get("GP_ADMIN_EMAILS", "").split(",") if e.strip()}
SMTP_HOST = os.environ.get("GP_SMTP_HOST", "smtp.qq.com")
SMTP_PORT = int(os.environ.get("GP_SMTP_PORT", "465"))
SMTP_USER = os.environ.get("GP_SMTP_USER", "")
SMTP_PASS = os.environ.get("GP_SMTP_PASS", "")
MAX_UPLOAD = 8 * 1024 * 1024
RATING_MIN = 10  # 评分人数达到 10 人才展示平均分
PLAYS_MIN = 100  # 游玩次数达到 100 才在卡片上展示（冷启动期不摆个位数）
FEATURED_SLUG = "danaowa"  # 冷启动期同游玩量时优先排前的主推游戏

# 官方游戏的操作方式（卡片/游玩页提示用；投稿游戏无映射时不显示）
CONTROLS = {
    "number-gun": "👆 拖动 / ⌨ A·D",
    "jianzhen": "⌨ WASD / 👆 拖动",
    "gun-runner": "👆 拖动 / ⌨ A·D",
    "jimi": "⌨ WASD + 鼠标",
    "xiaobing": "👆 滑动 / ⌨ A·D",
    "godworld": "🖱 点击 / 👆 触屏",
    "danaowa": "👆 触屏 / ⌨ 方向键",
}
# 竖屏游戏：游玩页收窄 iframe 居中，避免两边大片黑边
PORTRAIT_SLUGS = {"number-gun", "gun-runner", "xiaobing", "danaowa"}

# 发信：默认走阿里云邮件推送（DirectMail SingleSendMail，和云笺同一套）
MAIL_PROVIDER = os.environ.get("GP_MAIL_PROVIDER", "aliyun").strip().lower()
ALIYUN_AK = os.environ.get("GP_ALIYUN_AK", "")
ALIYUN_SK = os.environ.get("GP_ALIYUN_SK", "")
DM_ACCOUNT = os.environ.get("GP_DM_ACCOUNT", "noreply@mail.ccbase.top")
DM_FROM_NAME = os.environ.get("GP_DM_FROM_NAME", "CC 游戏厅")

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")

app = FastAPI(title="CC 游戏厅", docs_url=None, redoc_url=None, openapi_url=None)
app.add_middleware(SessionMiddleware, secret_key=SECRET, https_only=True, same_site="lax", max_age=60 * 60 * 24 * 30)
templates = Jinja2Templates(directory=str(BASE / "templates"))
ALLOWED_ORIGIN = "https://games.ccbase.top"


@app.middleware("http")
async def csrf_origin_guard(request: Request, call_next):
    """跨站写操作防护：浏览器发起的 POST 必须来自本站 Origin/Referer"""
    if request.method in ("POST", "PUT", "PATCH", "DELETE"):
        origin = (request.headers.get("origin") or "").rstrip("/")
        if origin:
            if origin != ALLOWED_ORIGIN:
                return JSONResponse({"ok": False, "error": "bad_origin"}, status_code=403)
        else:
            ref = request.headers.get("referer") or ""
            if not ref.startswith(ALLOWED_ORIGIN + "/"):
                return JSONResponse({"ok": False, "error": "bad_referer"}, status_code=403)
    return await call_next(request)


@app.middleware("http")
async def no_store_html(request: Request, call_next):
    resp = await call_next(request)
    ct = resp.headers.get("content-type", "")
    if ct.startswith("text/html"):
        resp.headers["Cache-Control"] = "no-store"
    return resp


templates.env.filters["dt"] = lambda ts: time.strftime("%m-%d %H:%M", time.localtime(int(ts)))
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")


# ---------------- DB ----------------
def db():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db():
    Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    c = db()
    c.executescript(
        """
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            email TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            pw_hash TEXT NOT NULL,
            is_admin INTEGER DEFAULT 0,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS pending_reg(
            email TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            pw_hash TEXT NOT NULL,
            code TEXT NOT NULL,
            expires INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS games(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE NOT NULL,
            title TEXT NOT NULL,
            tagline TEXT DEFAULT '',
            description TEXT DEFAULT '',
            author_id INTEGER,
            author_name TEXT DEFAULT '官方',
            cover TEXT DEFAULT '',
            url TEXT NOT NULL,
            status TEXT DEFAULT 'approved',
            reject_reason TEXT DEFAULT '',
            plays INTEGER DEFAULT 0,
            created_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS ratings(
            game_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            score INTEGER NOT NULL,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY(game_id, user_id)
        );
        CREATE TABLE IF NOT EXISTS comments(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            game_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            content TEXT NOT NULL,
            created_at INTEGER NOT NULL,
            deleted INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS pending_reset(
            email TEXT PRIMARY KEY,
            code TEXT NOT NULL,
            expires INTEGER NOT NULL,
            sent_at INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS admin_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            admin_id INTEGER,
            admin_name TEXT,
            action TEXT,
            detail TEXT,
            ip TEXT
        );
        CREATE TABLE IF NOT EXISTS saves(
            user_id INTEGER PRIMARY KEY,
            data TEXT NOT NULL,
            updated_at INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS wishes(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            note TEXT DEFAULT '',
            nickname TEXT DEFAULT '游客',
            user_id INTEGER,
            likes INTEGER DEFAULT 0,
            status TEXT DEFAULT 'open',
            created_at INTEGER NOT NULL
        );
        """
    )
    pcols = {r[1] for r in c.execute("PRAGMA table_info(pending_reg)")}
    if "sent_at" not in pcols:
        c.execute("ALTER TABLE pending_reg ADD COLUMN sent_at INTEGER DEFAULT 0")
    rcols = {r[1] for r in c.execute("PRAGMA table_info(pending_reset)")}
    if "tries" not in rcols:
        c.execute("ALTER TABLE pending_reset ADD COLUMN tries INTEGER DEFAULT 0")
    if "tries" not in pcols:
        c.execute("ALTER TABLE pending_reg ADD COLUMN tries INTEGER DEFAULT 0")
    ucols = {r[1] for r in c.execute("PRAGMA table_info(users)")}
    if "session_version" not in ucols:
        c.execute("ALTER TABLE users ADD COLUMN session_version INTEGER DEFAULT 1")
    c.execute("CREATE TABLE IF NOT EXISTS wish_votes(wish_id INTEGER NOT NULL, ip TEXT NOT NULL, created_at INTEGER NOT NULL, PRIMARY KEY(wish_id, ip))")
    UPLOAD_TMP.mkdir(parents=True, exist_ok=True)
    # 初始 7 个官方游戏（合成大奶娃源码在 nailong/，部署到 /danaowa/）
    seed = [
        ("danaowa", "合成大奶娃", "休闲 · 合成", "两个相同的小奶娃碰到一起就会合成进化，越合越大——看看你能合出多大的奶娃。", "covers/danaowa.jpg"),
        ("number-gun", "数字枪", "射击 · 闯关", "左右拖动，把红门射成蓝门；武器进化、关底 BOSS、三档难度（普通 / 困难 / 噩梦）。", "covers/number-gun.jpg"),
        ("jianzhen", "剑阵 · 无界", "修仙 · 割草", "只动路就行，飞剑 / 雷链 / 护盾 / 陨星全自动；择宗立道，踏入传送门闯无尽秘境。", "covers/jianzhen.jpg"),
        ("gun-runner", "枪神冲冲冲", "枪战 · 守关", "废土大桥，带队守关。击碎补给传送带上的油桶换枪，顶住暴走丧尸领主。", "covers/gun-runner.jpg"),
        ("jimi", "神人基米斗 · 幸福镇街头霸主", "养成 · 街头", "捏猫、约架、种地、钓鱼（能钓起 72 吨鲸鲨）。建议横屏游玩。", "covers/jimi.jpg"),
        ("xiaobing", "小兵冲了又冲", "滑动 · 攻城", "左右滑动带蓝军前进，碰到白色小人就同化入队，穿倍增门壮大队伍，攻破终点红军大营。", "covers/xiaobing.jpg"),
        ("godworld", "创世微光 · 万人绘本上帝模拟器", "沙盒 · 上帝", "造人、赐福、洒雨、放天雷，看上万小人自己把世界过成故事，还有「世界编年史」。", "covers/godworld.jpg"),
    ]
    for slug, title, tagline, desc, cover in seed:
        row = c.execute("SELECT id FROM games WHERE slug=?", (slug,)).fetchone()
        if not row:
            c.execute(
                "INSERT INTO games(slug,title,tagline,description,author_id,author_name,cover,url,status,plays,created_at) VALUES(?,?,?,?,NULL,'官方',?,?, 'approved',0,?)",
                (slug, title, tagline, desc, cover, f"/{slug}/", int(time.time())),
            )
        else:
            c.execute("UPDATE games SET cover=? WHERE slug=? AND (cover IS NULL OR cover='')", (cover, slug))
    c.commit()
    c.close()


def hash_pw(pw: str, salt: str = None, rounds: int = PBKDF2_ROUNDS) -> str:
    salt = salt or secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), rounds)
    return f"pbkdf2${rounds}${salt}${dk.hex()}"


def _parse_hash(stored: str):
    """兼容旧格式 pbkdf2$salt$hex（12 万轮）与新格式 pbkdf2$rounds$salt$hex"""
    parts = (stored or "").split("$")
    if len(parts) == 3 and parts[0] == "pbkdf2":
        return 120000, parts[1], parts[2]
    if len(parts) == 4 and parts[0] == "pbkdf2":
        try:
            return int(parts[1]), parts[2], parts[3]
        except ValueError:
            return None
    return None


def check_pw(pw: str, stored: str) -> bool:
    p = _parse_hash(stored)
    if not p or len(pw) > PASSWORD_MAX:
        return False
    rounds, salt, hexdk = p
    dk = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), rounds)
    return secrets.compare_digest(dk.hex(), hexdk)


def pw_needs_upgrade(stored: str) -> bool:
    p = _parse_hash(stored)
    return (not p) or p[0] < PBKDF2_ROUNDS or len(p[1]) < 16


_FAKE_HASH = hash_pw("timing-equalizer-not-a-real-password")  # 用户不存在时也算一遍，抹平时序差


def mail_log(line: str):
    try:
        with open("/var/lib/games-portal/mail.log", "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {line}\n")
    except Exception:
        pass


def _dm_sign(params, sk):
    """阿里云 RPC 签名：POST&/&percentEncode(canonicalizedQueryString)，HMAC-SHA1"""
    def q(s):
        return urllib.parse.quote(str(s), safe="~")
    canon = "&".join(f"{q(k)}={q(v)}" for k, v in sorted(params.items()))
    to_sign = "POST&%2F&" + q(canon)
    return base64.b64encode(hmac.new((sk + "&").encode(), to_sign.encode(), hashlib.sha1).digest()).decode()


def _dm_send(to, subject, body):
    """阿里云邮件推送 API 发信（AccessKey，无需 SMTP 密码）"""
    params = {
        "AccessKeyId": ALIYUN_AK, "Action": "SingleSendMail", "Format": "JSON",
        "SignatureMethod": "HMAC-SHA1", "SignatureNonce": secrets.token_hex(16),
        "SignatureVersion": "1.0", "Version": "2015-11-23",
        "Timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "AccountName": DM_ACCOUNT, "AddressType": "1", "ReplyToAddress": "false",
        "ToAddress": to, "Subject": subject[:100], "TextBody": body, "FromAlias": DM_FROM_NAME,
    }
    params["Signature"] = _dm_sign(params, ALIYUN_SK)
    data = urllib.parse.urlencode(params, quote_via=urllib.parse.quote, safe="~").encode()
    req = urllib.request.Request("https://dm.aliyuncs.com/", data=data,
                                 headers={"Content-Type": "application/x-www-form-urlencoded"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(req, timeout=20) as r:
        txt = r.read().decode("utf-8", "ignore")
    if '"EnvId"' not in txt:
        raise RuntimeError("dm_failed " + txt[:200])
    return txt


def send_code_bg(email: str, code: str, kind: str = "reg"):
    """后台线程发信：立刻返回，不卡住页面；结果写 mail.log"""
    threading.Thread(target=send_code, args=(email, code, kind), daemon=True).start()


def send_code(email: str, code: str, kind: str = "reg"):
    if kind == "reset":
        subject = f"CC 游戏厅 · 找回密码验证码 {code}"
        body = (f"你的找回密码验证码是：{code}\n\n10 分钟内有效。如果这不是你本人操作，请忽略这封邮件，你的密码不会被修改。\n\n"
                f"—— CC 游戏厅 https://games.ccbase.top/")
    else:
        subject = f"CC 游戏厅 · 注册验证码 {code}"
        body = (f"你的注册验证码是：{code}\n\n10 分钟内有效。如果不是你本人操作，忽略这封邮件即可。\n\n"
                f"—— CC 游戏厅 https://games.ccbase.top/")
    try:
        if MAIL_PROVIDER == "aliyun" and ALIYUN_AK and ALIYUN_SK and DM_ACCOUNT:
            _dm_send(email, subject, body)
        else:
            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = SMTP_USER
            msg["To"] = email
            msg.set_content(body)
            ctx = ssl.create_default_context()
            with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, context=ctx, timeout=20) as s:
                s.login(SMTP_USER, SMTP_PASS)
                s.send_message(msg)
        mail_log(f"OK({MAIL_PROVIDER}) to={email}")
    except Exception as e:
        mail_log(f"FAIL({MAIL_PROVIDER}) to={email} {type(e).__name__}: {str(e)[:200]}")
        raise


_LOGIN_FAIL = {}        # (ip, email) -> [fail_count, first_ts, blocked_until]
_LOGIN_LOCK = threading.Lock()


def _client_ip(request: Request) -> str:
    """nginx realip 模块已把 $remote_addr 还原为访客真实 IP，并通过 X-Real-IP 传给后端；
    X-Forwarded-For 首段可被客户端伪造，不能用。"""
    xr = (request.headers.get("x-real-ip") or "").strip()
    if xr:
        return xr[:64]
    return request.client.host if request.client else "?"


def login_blocked(ip: str, email: str):
    key = (ip, email)
    with _LOGIN_LOCK:
        rec = _LOGIN_FAIL.get(key)
        if not rec:
            return 0
        now = time.time()
        if rec[2] > now:
            return int(rec[2] - now)
        if now - rec[1] > 600:      # 10 分钟窗口外，清零
            _LOGIN_FAIL.pop(key, None)
        return 0


def login_failed(ip: str, email: str):
    key = (ip, email)
    with _LOGIN_LOCK:
        now = time.time()
        rec = _LOGIN_FAIL.get(key)
        if not rec or now - rec[1] > 600:
            _LOGIN_FAIL[key] = [1, now, 0]
            return
        rec[0] += 1
        if rec[0] >= 10:
            rec[2] = now + 600      # 连续 10 次失败，锁 10 分钟
            rec[0] = 0
            rec[1] = now


def login_ok(ip: str, email: str):
    with _LOGIN_LOCK:
        _LOGIN_FAIL.pop((ip, email), None)


ADMIN_SESSION_MAX = 60 * 60 * 24 * 30  # 管理员敏感操作：跟登录会话同寿命（30 天），不额外要求重新验证

# ---- 简单内存限流（2 worker 各算各的，量级足够）----
_RL = {}
_RL_LOCK = threading.Lock()


def rate_ok(key: str, limit: int, window: int) -> bool:
    """窗口内最多 limit 次"""
    now = time.time()
    with _RL_LOCK:
        rec = _RL.get(key)
        if not rec or now - rec[0] > window:
            _RL[key] = [now, 1]
            if len(_RL) > 5000:            # 防字典无限增长
                for k in [k for k, v in _RL.items() if now - v[0] > 3600][:2000]:
                    _RL.pop(k, None)
            return True
        rec[1] += 1
        return rec[1] <= limit


_PLAY_SEEN = {}


def play_counted(slug: str, ip: str) -> bool:
    """同一 IP 同一游戏 10 分钟内只计一次游玩"""
    now = time.time()
    key = (slug, ip)
    with _RL_LOCK:
        last = _PLAY_SEEN.get(key) or 0
        if now - last < 600:
            return False
        _PLAY_SEEN[key] = now
        if len(_PLAY_SEEN) > 20000:
            _PLAY_SEEN.clear()
        return True


def admin_log(request: Request, u, action: str, detail: str = ""):
    try:
        c = db()
        c.execute("INSERT INTO admin_log(ts,admin_id,admin_name,action,detail,ip) VALUES(?,?,?,?,?,?)",
                  (int(time.time()), u["id"] if u else None, u["name"] if u else "",
                   action[:60], detail[:300], _client_ip(request)))
        c.commit(); c.close()
    except Exception:
        pass


def admin_fresh(request: Request) -> bool:
    at = request.session.get("admin_at") or 0
    return int(time.time()) - int(at) < ADMIN_SESSION_MAX


def require_admin(request: Request, fresh: bool = True):
    """返回 None 表示通过；否则返回重定向响应"""
    u = current_user(request)
    if not u or not u.get("is_admin"):
        return None, RedirectResponse("/login", 303)
    if fresh and not admin_fresh(request):
        request.session["flash"] = "管理员操作需要重新验证：请重新登录"
        return None, RedirectResponse("/login?reauth=1", 303)
    return u, None


# ---------------- helpers ----------------
def current_user(request: Request):
    uid = request.session.get("uid")
    if not uid:
        return None
    c = db()
    u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    c.close()
    if not u:
        return None
    d = dict(u)
    # 会话版本：改密/重置/退出后 +1，旧 cookie 立即失效（老 cookie 无 sv 视作 1，兼容上线前会话）
    if int(request.session.get("sv", 1) or 1) != int(d.get("session_version") or 1):
        return None
    return d


def bump_session_version(c, uid: int) -> int:
    c.execute("UPDATE users SET session_version=COALESCE(session_version,1)+1 WHERE id=?", (uid,))
    r = c.execute("SELECT session_version FROM users WHERE id=?", (uid,)).fetchone()
    return int(r["session_version"]) if r else 1


def game_stats(c, gid):
    r = c.execute("SELECT AVG(score) AS avg, COUNT(*) AS n FROM ratings WHERE game_id=?", (gid,)).fetchone()
    return (round(r["avg"], 1) if r["avg"] else 0, r["n"] or 0)


def list_games(status="approved", q="", author_id=None):
    c = db()
    sql = "SELECT g.*, (SELECT AVG(score) FROM ratings r WHERE r.game_id=g.id) AS avg_score, (SELECT COUNT(*) FROM ratings r WHERE r.game_id=g.id) AS rating_count, (SELECT COUNT(*) FROM comments m WHERE m.game_id=g.id AND m.deleted=0) AS comment_count FROM games g WHERE g.status=?"
    args = [status]
    if author_id is not None:
        sql += " AND g.author_id=?"
        args.append(author_id)
    if q:
        sql += " AND (g.title LIKE ? OR g.tagline LIKE ? OR g.description LIKE ?)"
        like = f"%{q}%"
        args += [like, like, like]
    sql += " ORDER BY g.id ASC" if author_id is None else " ORDER BY g.id DESC"
    rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    c.close()
    for g in rows:
        g["avg_score"] = round(g["avg_score"], 1) if g["avg_score"] else 0
        g["rating_shown"] = (g["rating_count"] or 0) >= RATING_MIN
        g["plays_shown"] = (g["plays"] or 0) >= PLAYS_MIN
        g["controls"] = CONTROLS.get(g["slug"], "")
    if author_id is None:
        # 公开列表按热度排：游玩次数降序；同量时主推游戏靠前，其余按上架顺序
        rows.sort(key=lambda g: (-(g["plays"] or 0), 0 if g["slug"] == FEATURED_SLUG else 1, g["id"]))
    return rows


def ctx(request, **kw):
    u = current_user(request)
    d = {"request": request, "user": u, "flash": request.session.pop("flash", None)}
    d.update(kw)
    return d


def flash(request, msg):
    request.session["flash"] = msg


def safe_next(next_url, default="/"):
    """登录/注册回跳地址校验：只放行站内绝对路径，防开放重定向。
    //evil.com、https://evil.com、反斜杠、空白/控制字符一律回退默认页。"""
    if not next_url or not isinstance(next_url, str):
        return default
    u = next_url.strip()
    if len(u) > 300 or not u.startswith("/") or u.startswith("//") or "\\" in u:
        return default
    if any(ord(ch) <= 32 or ord(ch) == 127 for ch in u):
        return default
    parts = urllib.parse.urlsplit(u)
    if parts.scheme or parts.netloc or not parts.path.startswith("/") or parts.path.startswith("//"):
        return default
    return parts.path + (("?" + parts.query) if parts.query else "")


def login_redirect(next_url=""):
    n = safe_next(next_url, "")
    return RedirectResponse("/login" + (("?next=" + urllib.parse.quote(n, safe="")) if n else ""), 303)


# ---------------- pages ----------------
init_db()


@app.get("/", response_class=HTMLResponse)
def home(request: Request, q: str = ""):
    q = q.strip()
    games = list_games("approved")  # 全部游戏（已按热度排序），前端实时过滤与服务端 ?q= 共用同一批卡片
    official = [g for g in games if g["author_id"] is None]
    community = [g for g in games if g["author_id"] is not None]
    ql = q.lower()
    for g in games:
        hay = f"{g['title']} {g['tagline']} {g['description']} {g['author_name']}".lower()
        g["search_text"] = hay
        g["matched"] = (not ql) or all(t in hay for t in ql.split())
    match_count = sum(1 for g in games if g["matched"])
    hot = games[0] if games and not q else None
    c = db()
    st = c.execute("SELECT (SELECT COUNT(*) FROM comments WHERE deleted=0) AS comments, (SELECT COALESCE(SUM(plays),0) FROM games WHERE status='approved') AS plays").fetchone()
    wish_rows = c.execute("SELECT * FROM wishes WHERE status='open' ORDER BY likes DESC, id DESC LIMIT 3").fetchall()
    wishes = [dict(w) for w in wish_rows]
    wish_count = c.execute("SELECT COUNT(*) FROM wishes WHERE status='open'").fetchone()[0]
    c.close()
    return templates.TemplateResponse(request, "index.html", ctx(request, official=official, community=community, q=q,
        featured=[], rest=games, hot=hot, match_count=match_count, recommended=games[:4],
        total_plays=st["plays"], total_comments=st["comments"], wishes=wishes, wish_count=wish_count))


@app.get("/g/{slug}", response_class=HTMLResponse)
def game_page(request: Request, slug: str):
    c = db()
    g = c.execute("SELECT * FROM games WHERE slug=?", (slug,)).fetchone()
    if not g or (g["status"] != "approved" and not (current_user(request) or {}).get("is_admin")):
        c.close()
        return templates.TemplateResponse(request, "404.html", ctx(request), status_code=404)
    g = dict(g)
    avg, cnt = game_stats(c, g["id"])
    comments = [dict(r) for r in c.execute(
        "SELECT m.*, u.name AS user_name, u.is_admin AS user_admin FROM comments m JOIN users u ON u.id=m.user_id WHERE m.game_id=? AND m.deleted=0 ORDER BY m.id DESC",
        (g["id"],)).fetchall()]
    my_rating = None
    u = current_user(request)
    if u:
        r = c.execute("SELECT score FROM ratings WHERE game_id=? AND user_id=?", (g["id"], u["id"])).fetchone()
        my_rating = r["score"] if r else None
    c.close()
    # 相关推荐：同标签（tagline 以 · 分段，任一段相同）优先，其余按热度（list_games 已按热度排）
    my_tags = {t.strip() for t in (g["tagline"] or "").split("·") if t.strip()}
    others = [x for x in list_games("approved") if x["slug"] != g["slug"]]
    others.sort(key=lambda x: 0 if my_tags & {t.strip() for t in (x["tagline"] or "").split("·") if t.strip()} else 1)
    return templates.TemplateResponse(request, "game.html", ctx(request, g=g, avg=avg, cnt=cnt, comments=comments, my_rating=my_rating,
        rating_shown=(cnt >= RATING_MIN), rating_min=RATING_MIN,
        controls=CONTROLS.get(g["slug"], ""), related=others[:4]))


@app.get("/play/{slug}", response_class=HTMLResponse)
def play_page(request: Request, slug: str):
    c = db()
    g = c.execute("SELECT * FROM games WHERE slug=?", (slug,)).fetchone()
    if not g or g["status"] != "approved":
        c.close()
        return templates.TemplateResponse(request, "404.html", ctx(request), status_code=404)
    if play_counted(slug, _client_ip(request)):
        c.execute("UPDATE games SET plays=plays+1 WHERE id=?", (g["id"],))
        c.commit()
    g = dict(g)
    g["controls"] = CONTROLS.get(g["slug"], "")
    nxt = c.execute(
        "SELECT slug, title, tagline, cover FROM games WHERE status='approved' AND id!=? "
        "ORDER BY plays DESC, CASE WHEN slug=? THEN 0 ELSE 1 END, id ASC LIMIT 1",
        (g["id"], FEATURED_SLUG)).fetchone()
    c.close()
    return templates.TemplateResponse(request, "play.html", ctx(request, g=g,
        next_game=dict(nxt) if nxt else None,
        portrait=g["slug"] in PORTRAIT_SLUGS))


@app.get("/register", response_class=HTMLResponse)
def register_page(request: Request, next: str = ""):
    return templates.TemplateResponse(request, "register.html", ctx(request, next_url=safe_next(next, "")))


@app.post("/register")
def register_submit(request: Request, email: str = Form(""), name: str = Form(""), password: str = Form(""), next: str = Form("")):
    nxt = safe_next(next, "")
    nxt_q = ("&next=" + urllib.parse.quote(nxt, safe="")) if nxt else ""
    reg_url = "/register" + (("?next=" + urllib.parse.quote(nxt, safe="")) if nxt else "")
    email = email.strip().lower()
    name = name.strip()[:20]
    if not EMAIL_RE.match(email):
        flash(request, "邮箱格式不对")
        return RedirectResponse(reg_url, 303)
    if len(password) < 8:
        flash(request, "密码至少 8 位")
        return RedirectResponse(reg_url, 303)
    if len(password) > PASSWORD_MAX:
        flash(request, "密码太长（最多 128 位）")
        return RedirectResponse(reg_url, 303)
    if not name:
        name = email.split("@")[0][:12]
    c = db()
    if c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone():
        c.close()
        flash(request, "这个邮箱已经注册过了，直接登录吧")
        return login_redirect(nxt)
    old = c.execute("SELECT sent_at FROM pending_reg WHERE email=?", (email,)).fetchone()
    now = int(time.time())
    if old is not None and now - int(old["sent_at"] or 0) < 60:
        left = 60 - (now - int(old["sent_at"] or 0))
        c.close()
        flash(request, f"验证码 60 秒内只能发一次，请 {left} 秒后再试")
        return RedirectResponse(f"/verify?email={urllib.parse.quote(email)}{nxt_q}", 303)
    code = f"{secrets.randbelow(1000000):06d}"
    c.execute("INSERT OR REPLACE INTO pending_reg(email,name,pw_hash,code,expires,sent_at) VALUES(?,?,?,?,?,?)",
              (email, name, hash_pw(password), code, now + 600, now))
    c.commit()
    c.close()
    send_code_bg(email, code)
    flash(request, f"验证码已发到 {email}，去邮箱收件箱看看（找不到翻下垃圾箱）")
    return RedirectResponse(f"/verify?email={urllib.parse.quote(email)}{nxt_q}", 303)


@app.get("/verify", response_class=HTMLResponse)
def verify_page(request: Request, email: str = "", next: str = ""):
    return templates.TemplateResponse(request, "verify.html", ctx(request, email=email, next_url=safe_next(next, "")))


@app.post("/verify/resend")
def verify_resend(request: Request, email: str = Form(...), next: str = Form("")):
    nxt = safe_next(next, "")
    nxt_q = ("&next=" + urllib.parse.quote(nxt, safe="")) if nxt else ""
    email = email.strip().lower()
    c = db()
    row = c.execute("SELECT * FROM pending_reg WHERE email=?", (email,)).fetchone()
    if not row:
        c.close()
        flash(request, "这个邮箱没有待验证的注册，请重新填一遍注册表单")
        return RedirectResponse("/register" + (("?next=" + urllib.parse.quote(nxt, safe="")) if nxt else ""), 303)
    now = int(time.time())
    if now - int(row["sent_at"] or 0) < 60:
        left = 60 - (now - int(row["sent_at"] or 0))
        c.close()
        flash(request, f"验证码 60 秒内只能发一次，请 {left} 秒后再试")
        return RedirectResponse(f"/verify?email={urllib.parse.quote(email)}{nxt_q}", 303)
    code = f"{secrets.randbelow(1000000):06d}"
    c.execute("UPDATE pending_reg SET code=?, expires=?, sent_at=? WHERE email=?", (code, now + 600, now, email))
    c.commit()
    c.close()
    send_code_bg(email, code)
    flash(request, "新的验证码已发送")
    return RedirectResponse(f"/verify?email={urllib.parse.quote(email)}{nxt_q}", 303)


@app.post("/verify")
def verify_submit(request: Request, email: str = Form(...), code: str = Form(...), next: str = Form("")):
    nxt = safe_next(next, "")
    nxt_q = ("&next=" + urllib.parse.quote(nxt, safe="")) if nxt else ""
    reg_url = "/register" + (("?next=" + urllib.parse.quote(nxt, safe="")) if nxt else "")
    email = email.strip().lower()
    code = code.strip()
    c = db()
    row = c.execute("SELECT * FROM pending_reg WHERE email=?", (email,)).fetchone()
    if not row:
        c.close()
        flash(request, "没有待验证的注册，请重新注册")
        return RedirectResponse(reg_url, 303)
    if row["expires"] < int(time.time()):
        c.close()
        flash(request, "验证码已过期，请重新注册获取")
        return RedirectResponse(reg_url, 303)
    if not secrets.compare_digest(str(row["code"]), code):
        tries = int(row["tries"] or 0) + 1
        if tries >= 5:
            c.execute("DELETE FROM pending_reg WHERE email=?", (email,))
            c.commit(); c.close()
            flash(request, "验证码错误次数太多，请重新注册获取")
            return RedirectResponse(reg_url, 303)
        c.execute("UPDATE pending_reg SET tries=? WHERE email=?", (tries, email))
        c.commit(); c.close()
        flash(request, "验证码不对")
        return RedirectResponse(f"/verify?email={urllib.parse.quote(email)}{nxt_q}", 303)
    is_admin = 1 if email in ADMIN_EMAILS else 0
    try:
        cur = c.execute("INSERT INTO users(email,name,pw_hash,is_admin,created_at) VALUES(?,?,?,?,?)",
                        (email, row["name"], row["pw_hash"], is_admin, int(time.time())))
        uid = cur.lastrowid
    except sqlite3.IntegrityError:
        c.close()
        flash(request, "这个邮箱已经注册过了")
        return login_redirect(nxt)
    c.execute("DELETE FROM pending_reg WHERE email=?", (email,))
    c.commit()
    c.close()
    request.session["uid"] = uid
    request.session["sv"] = 1
    flash(request, "注册成功，欢迎来到 CC 游戏厅")
    return RedirectResponse(nxt or "/", 303)


@app.get("/forgot", response_class=HTMLResponse)
def forgot_page(request: Request):
    return templates.TemplateResponse(request, "forgot.html", ctx(request))


@app.post("/forgot")
def forgot_submit(request: Request, email: str = Form(...)):
    email = email.strip().lower()
    c = db()
    u = c.execute("SELECT id FROM users WHERE email=?", (email,)).fetchone()
    if not u:
        c.close()
        flash(request, "如果这个邮箱注册过，重置验证码已经发出，请查收邮件")
        return RedirectResponse("/login", 303)
    now = int(time.time())
    row = c.execute("SELECT sent_at FROM pending_reset WHERE email=?", (email,)).fetchone()
    if row is not None and now - int(row["sent_at"] or 0) < 60:
        left = 60 - (now - int(row["sent_at"] or 0))
        c.close()
        flash(request, f"验证码 60 秒内只能发一次，请 {left} 秒后再试")
        return RedirectResponse(f"/reset?email={urllib.parse.quote(email)}", 303)
    code = f"{secrets.randbelow(1000000):06d}"
    c.execute("INSERT OR REPLACE INTO pending_reset(email,code,expires,sent_at) VALUES(?,?,?,?)",
              (email, code, now + 600, now))
    c.commit(); c.close()
    send_code_bg(email, code, "reset")
    flash(request, f"验证码已发到 {email}，去邮箱收件箱看看（找不到翻下垃圾箱）")
    return RedirectResponse(f"/reset?email={urllib.parse.quote(email)}", 303)


@app.get("/reset", response_class=HTMLResponse)
def reset_page(request: Request, email: str = ""):
    return templates.TemplateResponse(request, "reset.html", ctx(request, email=email))


@app.post("/reset")
def reset_submit(request: Request, email: str = Form(...), code: str = Form(...), password: str = Form(...), password2: str = Form("")):
    email = email.strip().lower(); code = code.strip()
    c = db()
    row = c.execute("SELECT * FROM pending_reset WHERE email=?", (email,)).fetchone()
    if not row or row["expires"] < int(time.time()):
        c.close()
        flash(request, "验证码已过期或不存在，请重新获取")
        return RedirectResponse("/forgot", 303)
    if not secrets.compare_digest(str(row["code"]), code):
        tries = (row["tries"] or 0) + 1
        if tries >= 5:
            c.execute("DELETE FROM pending_reset WHERE email=?", (email,))
            c.commit(); c.close()
            flash(request, "验证码错误次数太多，请重新获取")
            return RedirectResponse("/forgot", 303)
        c.execute("UPDATE pending_reset SET tries=? WHERE email=?", (tries, email))
        c.commit(); c.close()
        flash(request, "验证码不对")
        return RedirectResponse(f"/reset?email={urllib.parse.quote(email)}", 303)
    if len(password) < 8:
        c.close()
        flash(request, "新密码至少 8 位")
        return RedirectResponse(f"/reset?email={urllib.parse.quote(email)}", 303)
    if password2 and password != password2:
        c.close()
        flash(request, "两次输入的新密码不一致")
        return RedirectResponse(f"/reset?email={urllib.parse.quote(email)}", 303)
    if len(password) > PASSWORD_MAX:
        c.close()
        flash(request, "新密码太长（最多 128 位）")
        return RedirectResponse(f"/reset?email={urllib.parse.quote(email)}", 303)
    c.execute("UPDATE users SET pw_hash=?, session_version=COALESCE(session_version,1)+1 WHERE email=?", (hash_pw(password), email))
    c.execute("DELETE FROM pending_reset WHERE email=?", (email,))
    c.commit(); c.close()
    with _LOGIN_LOCK:
        for k in [k for k in _LOGIN_FAIL if k[1] == email]:
            _LOGIN_FAIL.pop(k, None)
    flash(request, "密码已重置，请用新密码登录")
    return RedirectResponse("/login", 303)


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str = ""):
    return templates.TemplateResponse(request, "login.html", ctx(request, next_url=safe_next(next, "")))


@app.post("/login")
def login_submit(request: Request, email: str = Form(...), password: str = Form(...), next: str = Form("")):
    nxt = safe_next(next, "")
    email = email.strip().lower()
    ip = _client_ip(request)
    left = login_blocked(ip, email)
    if left:
        flash(request, f"尝试次数太多，请 {left // 60 + 1} 分钟后再试")
        return login_redirect(nxt)
    c = db()
    u = c.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
    if not u:
        check_pw(password, _FAKE_HASH)       # 抹平“用户不存在”的时序差
        c.close()
        login_failed(ip, email)
        flash(request, "邮箱或密码不对")
        return login_redirect(nxt)
    if not check_pw(password, u["pw_hash"]):
        c.close()
        login_failed(ip, email)
        flash(request, "邮箱或密码不对")
        return login_redirect(nxt)
    if pw_needs_upgrade(u["pw_hash"]):        # 老哈希顺手升级到 600k 轮
        c.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(password), u["id"]))
        c.commit()
    sv = int(u["session_version"] or 1)
    c.close()
    login_ok(ip, email)
    request.session["uid"] = u["id"]
    request.session["sv"] = sv
    if u["is_admin"]:
        request.session["admin_at"] = int(time.time())
    return RedirectResponse(nxt or "/", 303)


@app.post("/logout")
def logout(request: Request):
    uid = request.session.get("uid")
    if uid:
        c = db()
        bump_session_version(c, int(uid))   # 退出后旧 cookie 立即失效（所有设备都要重新登录）
        c.commit(); c.close()
    request.session.clear()
    return RedirectResponse("/", 303)


@app.get("/submit", response_class=HTMLResponse)
def submit_page(request: Request, tab: str = "upload"):
    u = current_user(request)
    return templates.TemplateResponse(request, "submit.html", ctx(request, tab=tab if tab in ("upload", "wish") else "upload", need_login=not bool(u)))


@app.get("/terms", response_class=HTMLResponse)
def terms_page(request: Request):
    return templates.TemplateResponse(request, "terms.html", ctx(request))


@app.get("/privacy", response_class=HTMLResponse)
def privacy_page(request: Request):
    return templates.TemplateResponse(request, "privacy.html", ctx(request))


@app.get("/about", response_class=HTMLResponse)
def about_page(request: Request):
    return templates.TemplateResponse(request, "about.html", ctx(request))


@app.get("/wishes", response_class=HTMLResponse)
def wishes_page(request: Request):
    c = db()
    rows = c.execute("SELECT * FROM wishes WHERE status='open' ORDER BY likes DESC, id DESC").fetchall()
    done = c.execute("SELECT * FROM wishes WHERE status='done' ORDER BY id DESC LIMIT 10").fetchall()
    c.close()
    return templates.TemplateResponse(request, "wishes.html", ctx(request, wishes=[dict(r) for r in rows], done=[dict(r) for r in done]))


@app.post("/wish")
async def wish_post(request: Request, title: str = Form(...), note: str = Form(""), nickname: str = Form("")):
    title = title.strip()[:60]
    note = note.strip()[:300]
    if not title:
        flash(request, "想玩什么游戏？写个名字吧")
        return RedirectResponse("/submit?tab=wish", 303)
    if not rate_ok("wish:" + _client_ip(request), 3, 3600):
        flash(request, "许愿太频繁了，一小时最多 3 条，请过会儿再来")
        return RedirectResponse("/wishes", 303)
    u = current_user(request)
    nick = (nickname.strip()[:16] or (u["name"] if u else "游客"))
    c = db()
    c.execute("INSERT INTO wishes(title,note,nickname,user_id,likes,status,created_at) VALUES(?,?,?,?,0,'open',?)",
              (title, note, nick, u["id"] if u else None, int(time.time())))
    c.commit()
    c.close()
    flash(request, "愿望已收到，管理员会看到～")
    return RedirectResponse("/wishes", 303)


@app.post("/api/wish/{wid}/like")
def wish_like(request: Request, wid: int):
    liked = request.session.get("liked_wishes") or []
    ip = _client_ip(request)
    c = db()
    row = c.execute("SELECT id, likes FROM wishes WHERE id=? AND status='open'", (wid,)).fetchone()
    if not row:
        c.close()
        return JSONResponse({"ok": False, "error": "not_found"}, status_code=404)
    # 同一浏览器（session）+ 同一 IP 都只能记一票，换 cookie 也不能重复刷
    if wid in liked or c.execute("SELECT 1 FROM wish_votes WHERE wish_id=? AND ip=?", (wid, ip)).fetchone():
        c.close()
        return {"ok": True, "already": True, "likes": row["likes"]}
    c.execute("INSERT OR IGNORE INTO wish_votes(wish_id,ip,created_at) VALUES(?,?,?)", (wid, ip, int(time.time())))
    c.execute("UPDATE wishes SET likes=likes+1 WHERE id=?", (wid,))
    c.commit()
    likes = c.execute("SELECT likes FROM wishes WHERE id=?", (wid,)).fetchone()[0]
    c.close()
    liked.append(wid)
    request.session["liked_wishes"] = liked
    return {"ok": True, "likes": likes}


@app.post("/wish/{wid}/delete")
def wish_delete(request: Request, wid: int):
    u = current_user(request)
    c = db()
    row = c.execute("SELECT * FROM wishes WHERE id=?", (wid,)).fetchone()
    if not row:
        c.close()
        flash(request, "这条许愿不存在")
        return RedirectResponse("/wishes", 303)
    if not (u and (u.get("is_admin") or row["user_id"] == u["id"])):
        c.close()
        flash(request, "只能删自己的许愿")
        return RedirectResponse("/wishes", 303)
    c.execute("DELETE FROM wishes WHERE id=?", (wid,))
    c.commit()
    c.close()
    return RedirectResponse("/wishes", 303)


async def _read_limited(upload, limit: int):
    """分块读取上传文件，超过 limit 立即返回 None（不一次性读进内存）"""
    buf = bytearray()
    while True:
        chunk = await upload.read(1 << 20)
        if not chunk:
            break
        buf += chunk
        if len(buf) > limit:
            return None
    return bytes(buf)


def sniff_image(data: bytes) -> str:
    """按魔数判断图片类型，只接受常见位图（拒绝 SVG / HTML 伪装）"""
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    return ""


def slugify(title: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    if not base:
        base = "game"
    return base[:24]


@app.post("/submit")
async def submit_post(request: Request, title: str = Form(...), tagline: str = Form(""), description: str = Form(""),
                      file: UploadFile = File(...), cover: UploadFile = File(None)):
    u = current_user(request)
    if not u:
        return login_redirect("/submit")
    title = title.strip()[:40]
    tagline = tagline.strip()[:30]
    description = description.strip()[:500]
    if not title:
        flash(request, "标题不能为空")
        return RedirectResponse("/submit", 303)
    if not rate_ok(f"submit:{u['id']}", 5, 3600):
        flash(request, "投稿太频繁，请过一会再试")
        return RedirectResponse("/submit", 303)
    data = await _read_limited(file, MAX_UPLOAD)
    if data is None:
        flash(request, "文件太大（最多 8MB）")
        return RedirectResponse("/submit", 303)
    if b"<html" not in data[:4000].lower() and b"<!doctype" not in data[:4000].lower() and b"<body" not in data[:4000].lower():
        flash(request, "只能上传 HTML 单文件游戏")
        return RedirectResponse("/submit", 303)
    # 封面先校验再落盘（按魔数定类型），避免“游戏文件写了、封面被拒”留下孤儿
    cover_rel = ""
    cdata = None
    cover_ext = ""
    if cover and cover.filename:
        cdata = await _read_limited(cover, 3 * 1024 * 1024)
        if cdata is None:
            flash(request, "封面太大（最多 3MB）")
            return RedirectResponse("/submit", 303)
        cover_ext = sniff_image(cdata)
        if not cover_ext:
            flash(request, "封面只支持 JPG / PNG / WEBP / GIF 图片")
            return RedirectResponse("/submit", 303)
    slug = f"u-{slugify(title)}-{secrets.token_hex(6)}"
    # 待审核投稿先放 nginx 不直出的暂存目录，审核通过才移进 /var/www/games
    pdir = UPLOAD_TMP / slug
    pdir.mkdir(parents=True, exist_ok=True)
    (pdir / "index.html").write_bytes(data)
    if cover_ext:
        (MEDIA_ROOT / "covers").mkdir(parents=True, exist_ok=True)
        (MEDIA_ROOT / "covers" / (slug + cover_ext)).write_bytes(cdata)
        cover_rel = f"covers/{slug}{cover_ext}"
    c = db()
    c.execute(
        "INSERT INTO games(slug,title,tagline,description,author_id,author_name,cover,url,status,created_at) VALUES(?,?,?,?,?,?,?,?, 'pending', ?)",
        (slug, title, tagline, description, u["id"], u["name"], cover_rel, f"/{slug}/", int(time.time())),
    )
    c.commit()
    c.close()
    flash(request, "已提交，等管理员审核通过后会出现在首页")
    return RedirectResponse("/me", 303)


@app.get("/me", response_class=HTMLResponse)
def me_page(request: Request):
    u = current_user(request)
    if not u:
        return login_redirect("/me")
    mine = list_games("any", "", author_id=u["id"]) if False else []
    c = db()
    rows = c.execute("SELECT g.*, (SELECT AVG(score) FROM ratings r WHERE r.game_id=g.id) AS avg_score, (SELECT COUNT(*) FROM ratings r WHERE r.game_id=g.id) AS rating_count FROM games g WHERE g.author_id=? ORDER BY g.id DESC", (u["id"],)).fetchall()
    mine = [dict(r) for r in rows]
    c.close()
    return templates.TemplateResponse(request, "me.html", ctx(request, mine=mine))


@app.get("/me/password", response_class=HTMLResponse)
def me_password_page(request: Request):
    u = current_user(request)
    if not u:
        return RedirectResponse("/login", 303)
    return templates.TemplateResponse(request, "me_password.html", ctx(request))


@app.post("/me/password")
def me_password_submit(request: Request, old_password: str = Form(""), new_password: str = Form(""), new_password2: str = Form("")):
    u = current_user(request)
    if not u:
        return RedirectResponse("/login", 303)
    if not check_pw(old_password, u["pw_hash"]):
        flash(request, "当前密码不对")
        return RedirectResponse("/me/password", 303)
    if len(new_password) < 8:
        flash(request, "新密码至少 8 位")
        return RedirectResponse("/me/password", 303)
    if len(new_password) > PASSWORD_MAX:
        flash(request, "新密码太长（最多 128 位）")
        return RedirectResponse("/me/password", 303)
    if new_password != new_password2:
        flash(request, "两次输入的新密码不一致")
        return RedirectResponse("/me/password", 303)
    if new_password == old_password:
        flash(request, "新密码不能和当前密码相同")
        return RedirectResponse("/me/password", 303)
    c = db()
    c.execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(new_password), u["id"]))
    newsv = bump_session_version(c, u["id"])
    c.commit(); c.close()
    request.session["sv"] = newsv
    admin_log(request, u, "修改密码", f"user#{u['id']} 自助修改")
    flash(request, "密码已修改，下次请用新密码登录")
    return RedirectResponse("/me", 303)


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    u = current_user(request)
    if not u or not u.get("is_admin"):
        return RedirectResponse("/login", 303)
    if not request.session.get("admin_at"):
        request.session["admin_at"] = int(time.time())
    fresh = admin_fresh(request)
    pending = list_games("pending")
    rejected = list_games("rejected")
    approved = list_games("approved")
    c = db()
    wishes = [dict(r) for r in c.execute("SELECT * FROM wishes WHERE status='open' ORDER BY id DESC").fetchall()]
    wishes_done = [dict(r) for r in c.execute("SELECT * FROM wishes WHERE status='done' ORDER BY id DESC LIMIT 20").fetchall()]
    users = [dict(r) for r in c.execute(
        "SELECT id,name,email,is_admin,created_at FROM users ORDER BY id DESC LIMIT 200").fetchall()]
    comments = [dict(r) for r in c.execute(
        "SELECT m.id, m.content, m.created_at, u.name AS user_name, g.title AS game_title, g.slug AS game_slug "
        "FROM comments m JOIN users u ON u.id=m.user_id JOIN games g ON g.id=m.game_id "
        "WHERE m.deleted=0 ORDER BY m.id DESC LIMIT 60").fetchall()]
    st = c.execute("""SELECT
        (SELECT COUNT(*) FROM users) AS users,
        (SELECT COUNT(*) FROM users WHERE is_admin=1) AS admins,
        (SELECT COUNT(*) FROM users WHERE created_at > ?) AS new7,
        (SELECT COUNT(*) FROM games WHERE status='approved') AS games,
        (SELECT COUNT(*) FROM games WHERE status='pending') AS pending,
        (SELECT COUNT(*) FROM comments WHERE deleted=0) AS comments,
        (SELECT COUNT(*) FROM ratings) AS ratings,
        (SELECT COUNT(*) FROM wishes WHERE status='open') AS wishes,
        (SELECT COALESCE(SUM(plays),0) FROM games) AS plays""", (int(time.time()) - 7 * 86400,)).fetchone()
    stats = dict(st)
    logs = [dict(r) for r in c.execute("SELECT * FROM admin_log ORDER BY id DESC LIMIT 60").fetchall()]
    c.close()
    return templates.TemplateResponse(request, "admin.html", ctx(request, pending=pending, rejected=rejected, approved=approved,
        wishes=wishes, wishes_done=wishes_done, users=users, comments=comments, stats=stats, logs=logs, admin_fresh=fresh))


@app.post("/admin/comment/{cid}/delete")
def admin_comment_delete(request: Request, cid: int):
    u, resp = require_admin(request)
    if resp: return resp
    c = db()
    row = c.execute("SELECT content, game_id FROM comments WHERE id=?", (cid,)).fetchone()
    c.execute("UPDATE comments SET deleted=1 WHERE id=?", (cid,))
    c.commit(); c.close()
    admin_log(request, u, "删除评论", f"comment#{cid} {(row['content'][:80] if row else '')}")
    flash(request, "评论已删除")
    return RedirectResponse("/admin#comments", 303)


@app.post("/admin/user/{uid}/{action}")
def admin_user_action(request: Request, uid: int, action: str):
    u, resp = require_admin(request)
    if resp: return resp
    if uid == u["id"]:
        flash(request, "不能修改自己的管理员身份")
        return RedirectResponse("/admin#users", 303)
    c = db()
    row = c.execute("SELECT is_admin FROM users WHERE id=?", (uid,)).fetchone()
    if not row:
        c.close(); flash(request, "用户不存在")
        return RedirectResponse("/admin#users", 303)
    if action == "grant":
        c.execute("UPDATE users SET is_admin=1 WHERE id=?", (uid,)); flash(request, "已设为管理员")
    elif action == "revoke":
        c.execute("UPDATE users SET is_admin=0 WHERE id=?", (uid,)); flash(request, "已取消管理员")
    c.commit(); c.close()
    admin_log(request, u, f"用户 {action}", f"user#{uid}")
    return RedirectResponse("/admin#users", 303)


@app.post("/admin/wish/{wid}/{action}")
def admin_wish(request: Request, wid: int, action: str):
    u, resp = require_admin(request)
    if resp: return resp
    c = db()
    if action == "done":
        c.execute("UPDATE wishes SET status='done' WHERE id=?", (wid,))
        flash(request, "已标记为已完成")
    elif action == "open":
        c.execute("UPDATE wishes SET status='open' WHERE id=?", (wid,))
        flash(request, "已重新打开")
    elif action == "delete":
        c.execute("DELETE FROM wishes WHERE id=?", (wid,))
        flash(request, "已删除许愿")
    c.commit()
    c.close()
    admin_log(request, u, f"许愿 {action}", f"wish#{wid}")
    return RedirectResponse("/admin", 303)


@app.post("/admin/game/{gid}/{action}")
def admin_action(request: Request, gid: int, action: str, reason: str = Form("")):
    u, resp = require_admin(request)
    if resp: return resp
    c = db()
    row = c.execute("SELECT slug, cover, author_id FROM games WHERE id=?", (gid,)).fetchone()
    if action == "approve":
        if row and row["author_id"] is not None:
            src = UPLOAD_TMP / row["slug"]
            dst = GAMES_ROOT / row["slug"]
            if src.exists() and not dst.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.move(str(src), str(dst))
                except Exception:
                    pass
        c.execute("UPDATE games SET status='approved', reject_reason='' WHERE id=?", (gid,))
        flash(request, "已通过")
    elif action == "reject":
        c.execute("UPDATE games SET status='rejected', reject_reason=? WHERE id=?", (reason[:200] or "不符合要求", gid))
        flash(request, "已拒绝")
    elif action == "delete":
        if row and row["author_id"] is not None:   # 投稿游戏：删文件 + 封面；官方游戏只删 DB 记录
            for base in (GAMES_ROOT / row["slug"], UPLOAD_TMP / row["slug"]):
                try:
                    shutil.rmtree(base, ignore_errors=True)
                except Exception:
                    pass
            if row["cover"]:
                try:
                    (MEDIA_ROOT / row["cover"]).unlink(missing_ok=True)
                except Exception:
                    pass
        c.execute("DELETE FROM games WHERE id=?", (gid,))
        flash(request, "已删除")
    c.commit()
    c.close()
    admin_log(request, u, f"游戏 {action}", f"game#{gid} {reason[:80]}")
    return RedirectResponse("/admin", 303)


# ---------------- JSON API ----------------
@app.get("/api/save")
def api_save_get(request: Request):
    u = current_user(request)
    if not u:
        return JSONResponse({"ok": False, "error": "login_required"}, status_code=401)
    c = db()
    row = c.execute("SELECT data, updated_at FROM saves WHERE user_id=?", (u["id"],)).fetchone()
    c.close()
    if not row:
        return {"ok": True, "data": {}, "updated_at": 0}
    try:
        data = json.loads(row["data"])
    except Exception:
        data = {}
    return {"ok": True, "data": data, "updated_at": row["updated_at"]}


@app.post("/api/save")
async def api_save_post(request: Request):
    u = current_user(request)
    if not u:
        return JSONResponse({"ok": False, "error": "login_required"}, status_code=401)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "bad_json"}, status_code=400)
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, dict):
        return JSONResponse({"ok": False, "error": "bad_data"}, status_code=400)
    clean = {str(k)[:120]: str(v)[:20000] for k, v in list(data.items())[:200]}
    payload = json.dumps(clean, ensure_ascii=False)
    if len(payload) > 200000:
        return JSONResponse({"ok": False, "error": "too_large"}, status_code=413)
    c = db()
    c.execute("INSERT INTO saves(user_id,data,updated_at) VALUES(?,?,?) "
              "ON CONFLICT(user_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
              (u["id"], payload, int(time.time())))
    c.commit()
    c.close()
    return {"ok": True, "keys": len(clean)}


@app.post("/api/rate")
async def api_rate(request: Request):
    u = current_user(request)
    if not u:
        return JSONResponse({"ok": False, "error": "login_required"}, status_code=401)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "bad_json"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad"}, status_code=400)
    try:
        gid = int(body.get("game_id"))
        score = int(body.get("score"))
    except Exception:
        return JSONResponse({"ok": False, "error": "bad"}, status_code=400)
    if score < 1 or score > 5:
        return JSONResponse({"ok": False, "error": "bad"}, status_code=400)
    c = db()
    g = c.execute("SELECT id FROM games WHERE id=? AND status='approved'", (gid,)).fetchone()
    if not g:
        c.close()
        return JSONResponse({"ok": False, "error": "no_game"}, status_code=404)
    c.execute("INSERT INTO ratings(game_id,user_id,score,updated_at) VALUES(?,?,?,?) ON CONFLICT(game_id,user_id) DO UPDATE SET score=excluded.score, updated_at=excluded.updated_at",
              (gid, u["id"], score, int(time.time())))
    c.commit()
    avg, cnt = game_stats(c, gid)
    c.close()
    return {"ok": True, "avg": avg, "count": cnt, "my": score, "shown": cnt >= RATING_MIN, "min": RATING_MIN}


@app.post("/api/comment")
async def api_comment(request: Request):
    u = current_user(request)
    if not u:
        return JSONResponse({"ok": False, "error": "login_required"}, status_code=401)
    if not rate_ok(f"comment:{u['id']}", 5, 60) or not rate_ok("comment_ip:" + _client_ip(request), 15, 60):
        return JSONResponse({"ok": False, "error": "too_fast", "msg": "评论太快了，歇一会再发"}, status_code=429)
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"ok": False, "error": "bad_json"}, status_code=400)
    if not isinstance(body, dict):
        return JSONResponse({"ok": False, "error": "bad"}, status_code=400)
    try:
        gid = int(body.get("game_id"))
    except Exception:
        return JSONResponse({"ok": False, "error": "bad"}, status_code=400)
    content = str(body.get("content", "")).strip()[:500]
    if not content:
        return JSONResponse({"ok": False, "error": "empty"}, status_code=400)
    c = db()
    g = c.execute("SELECT id FROM games WHERE id=? AND status='approved'", (gid,)).fetchone()
    if not g:
        c.close()
        return JSONResponse({"ok": False, "error": "no_game"}, status_code=404)
    cur = c.execute("INSERT INTO comments(game_id,user_id,content,created_at) VALUES(?,?,?,?)", (gid, u["id"], content, int(time.time())))
    c.commit()
    cid = cur.lastrowid
    c.close()
    return {"ok": True, "id": cid, "user_name": u["name"], "content": content, "created_at": int(time.time())}


@app.post("/api/comment/{cid}/delete")
async def api_comment_delete(request: Request, cid: int):
    u = current_user(request)
    if not u:
        return JSONResponse({"ok": False, "error": "login_required"}, status_code=401)
    c = db()
    row = c.execute("SELECT * FROM comments WHERE id=?", (cid,)).fetchone()
    if not row:
        c.close()
        return JSONResponse({"ok": False, "error": "no_comment"}, status_code=404)
    if row["user_id"] != u["id"] and not u.get("is_admin"):
        c.close()
        return JSONResponse({"ok": False, "error": "forbidden"}, status_code=403)
    c.execute("UPDATE comments SET deleted=1 WHERE id=?", (cid,))
    c.commit()
    c.close()
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    init_db()
    uvicorn.run("main:app", host="127.0.0.1", port=int(os.environ.get("GP_PORT", "8047")), reload=False)
