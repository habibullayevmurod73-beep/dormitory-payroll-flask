# -*- coding: utf-8 -*-
"""Yotoqxona va avans hisob-kitobi — lokal web dastur (Flask + SQLite)."""
import io
import os
import re
import secrets
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
from markupsafe import Markup
from werkzeug.security import check_password_hash, generate_password_hash

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
DB_PATH = os.environ.get("YOTOQXONA_DB") or os.path.join(DATA, "yotoqxona.db")
BACKUP_DIR = os.path.join(DATA, "backups")
os.makedirs(BACKUP_DIR, exist_ok=True)


def _secret_key():
    p = os.path.join(DATA, "secret.key")
    if not os.path.exists(p):
        with open(p, "w") as f:
            f.write(secrets.token_hex(32))
    with open(p) as f:
        return f.read().strip()


app = Flask(__name__)
app.secret_key = _secret_key()
app.permanent_session_lifetime = timedelta(days=30)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, full_name TEXT,
  password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'vakil',
  active INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE IF NOT EXISTS departments(
  id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL, sort INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS workers(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, department_id INTEGER,
  phone TEXT, note TEXT, active INTEGER DEFAULT 1, created_at TEXT);
CREATE TABLE IF NOT EXISTS rooms(
  id INTEGER PRIMARY KEY, section TEXT NOT NULL, number INTEGER NOT NULL,
  capacity INTEGER NOT NULL DEFAULT 2, price INTEGER NOT NULL DEFAULT 500000,
  sort INTEGER DEFAULT 0, note TEXT);
CREATE TABLE IF NOT EXISTS residents(
  id INTEGER PRIMARY KEY, worker_id INTEGER NOT NULL, room_id INTEGER NOT NULL,
  price INTEGER NOT NULL, start_month TEXT NOT NULL, end_month TEXT,
  note TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS avans(
  id INTEGER PRIMARY KEY, worker_id INTEGER NOT NULL, month TEXT NOT NULL,
  amount INTEGER NOT NULL, date TEXT NOT NULL, user_id INTEGER, author TEXT,
  note TEXT, deleted INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS dorm_payments(
  id INTEGER PRIMARY KEY, worker_id INTEGER NOT NULL, month TEXT NOT NULL,
  amount INTEGER NOT NULL, method TEXT NOT NULL, avans_id INTEGER,
  date TEXT NOT NULL, user_id INTEGER, author TEXT, note TEXT,
  deleted INTEGER DEFAULT 0, created_at TEXT);
CREATE TABLE IF NOT EXISTS kassa(
  id INTEGER PRIMARY KEY, date TEXT NOT NULL, kind TEXT NOT NULL,
  amount INTEGER NOT NULL, category TEXT, note TEXT, user_id INTEGER,
  author TEXT, source TEXT DEFAULT 'manual', deleted INTEGER DEFAULT 0,
  created_at TEXT);
CREATE TABLE IF NOT EXISTS exemptions(
  id INTEGER PRIMARY KEY, worker_id INTEGER NOT NULL, start_month TEXT NOT NULL, end_month TEXT,
  reason TEXT, author TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS staff(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, position TEXT, start_month TEXT NOT NULL,
  aliases TEXT, active INTEGER DEFAULT 1, note TEXT, created_at TEXT);
CREATE TABLE IF NOT EXISTS staff_rates(
  id INTEGER PRIMARY KEY, staff_id INTEGER NOT NULL, from_month TEXT NOT NULL, salary INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS salary_alloc(
  id INTEGER PRIMARY KEY, kassa_id INTEGER NOT NULL, staff_id INTEGER NOT NULL, month TEXT NOT NULL,
  amount INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS ix_salloc_kassa ON salary_alloc(kassa_id);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, user_id INTEGER, author TEXT, action TEXT,
  details TEXT, at TEXT);
CREATE INDEX IF NOT EXISTS ix_res_worker ON residents(worker_id);
CREATE INDEX IF NOT EXISTS ix_avans_month ON avans(month);
CREATE INDEX IF NOT EXISTS ix_dp_month ON dorm_payments(month);
CREATE INDEX IF NOT EXISTS ix_dp_worker ON dorm_payments(worker_id);
"""

MONTHS = ["Yanvar", "Fevral", "Mart", "Aprel", "May", "Iyun", "Iyul",
          "Avgust", "Sentyabr", "Oktyabr", "Noyabr", "Dekabr"]
CHIQIM_CATS = ["Ish haqi", "Elektr", "Remont", "Tozalash", "Jihozlar",
               "Qarz qaytarish", "Boshqa"]
KIRIM_CATS = ["Qo'shimcha kirim", "Qarz olindi", "Qaytarildi"]
METHODS = {"avans": "Avansdan ushlandi", "naqd": "Naqd", "plastik": "Plastik"}
DORM_CAT = "Yotoqxona to'lovlari"


# ---------------------------------------------------------------- baza
def connect(path=DB_PATH):
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    migrations = [("dorm_payments", "avans_month", "TEXT"),
                  ("avans", "status", "TEXT NOT NULL DEFAULT 'approved'"),
                  ("avans", "dorm_req", "INTEGER NOT NULL DEFAULT 0"),
                  ("avans", "approved_by", "TEXT"),
                  ("avans", "approved_at", "TEXT"),
                  ("users", "department_id", "INTEGER"),
                  ("users", "can_edit", "INTEGER NOT NULL DEFAULT 0"),
                  ("departments", "avans_limit", "INTEGER"),
                  ("kassa", "salary_skip", "INTEGER NOT NULL DEFAULT 0")]
    for table, col, typ in migrations:
        if col not in [r[1] for r in con.execute(f"PRAGMA table_info({table})")]:
            con.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            con.commit()
    return con


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def _close_db(_exc):
    con = g.pop("db", None)
    if con is not None:
        con.close()


def q(sql, params=()):
    return db().execute(sql, params).fetchall()


def q1(sql, params=()):
    return db().execute(sql, params).fetchone()


def ex(sql, params=()):
    cur = db().execute(sql, params)
    db().commit()
    return cur.lastrowid


def now_str():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str():
    return date.today().isoformat()


_last_backup_day = None


def daily_backup():
    """Kuniga bir marta bazaning nusxasini data/backups ga saqlaydi."""
    global _last_backup_day
    day = today_str()
    if _last_backup_day == day or not os.path.exists(DB_PATH):
        return
    _last_backup_day = day
    target = os.path.join(BACKUP_DIR, f"yotoqxona_{day}.db")
    if not os.path.exists(target):
        shutil.copy2(DB_PATH, target)
    old = sorted(f for f in os.listdir(BACKUP_DIR) if re.fullmatch(r"yotoqxona_\d{4}-\d{2}-\d{2}\.db", f))
    for f in old[:-30]:                   # oxirgi 30 kunlik nusxa saqlanadi
        os.remove(os.path.join(BACKUP_DIR, f))


# ---------------------------------------------------------------- yordamchi
def money(n):
    if n is None or n == "":
        return "—"
    return f"{int(n):,}".replace(",", " ")


def parse_amount(text):
    s = (text or "").lower().strip()
    for junk in (" ", " ", "so'm", "som", "сум"):
        s = s.replace(junk, "")
    if not s:
        return None
    mult = 1
    for suf, mu in (("mln", 1_000_000), ("ming", 1000), ("m", 1_000_000), ("k", 1000)):
        if s.endswith(suf):
            s, mult = s[: -len(suf)], mu
            break
    s = s.replace(",", ".")
    if mult == 1:
        s = s.replace(".", "")
    try:
        v = float(s) * mult
    except ValueError:
        return None
    return int(round(v)) if v >= 0 else None


def norm_name(text):
    return " ".join((text or "").replace("ʻ", "'").replace("ʼ", "'")
                    .replace("‘", "'").replace("’", "'").split())


def name_key(text):
    return norm_name(text).lower()


def cur_month():
    return date.today().strftime("%Y-%m")


def valid_month(m):
    return bool(m and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m))


def month_arg():
    m = request.values.get("m")
    return m if valid_month(m) else cur_month()


def month_label(m):
    if not valid_month(m):
        return m or ""
    y, mm = m.split("-")
    return f"{MONTHS[int(mm) - 1]} {y}"


def month_add(m, n):
    y, mm = map(int, m.split("-"))
    t = y * 12 + mm - 1 + n
    return f"{t // 12:04d}-{t % 12 + 1:02d}"


def months_range(a, b):
    out = []
    while a <= b:
        out.append(a)
        a = month_add(a, 1)
    return out


def disp_date(s):
    if not s:
        return ""
    try:
        return datetime.strptime(s[:10], "%Y-%m-%d").strftime("%d.%m.%Y")
    except ValueError:
        return s


def parse_date(s):
    s = (s or "").strip()
    try:
        return datetime.strptime(s, "%Y-%m-%d").date().isoformat()
    except ValueError:
        return today_str()


ICONS = {
    "home": '<path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
    "bed": '<path d="M2 18v-8m0 4h20m0 4v-6a3 3 0 0 0-3-3h-8v5"/><circle cx="6.5" cy="11.5" r="1.8"/>',
    "wallet": '<path d="M3 7a2 2 0 0 1 2-2h13v4"/><path d="M3 7v11a2 2 0 0 0 2 2h15V9H5a2 2 0 0 1-2-2z"/><circle cx="16" cy="14.5" r="1.2"/>',
    "cash": '<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="12" cy="12" r="2.5"/><path d="M6 12h.01M18 12h.01"/>',
    "box": '<path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/>',
    "users": '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20a6.5 6.5 0 0 1 13 0"/><path d="M16 4.5a3.5 3.5 0 0 1 0 7M21.5 20a6.5 6.5 0 0 0-4-6"/>',
    "settings": '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    "plus": '<path d="M12 5v14M5 12h14"/>',
    "download": '<path d="M12 3v12m0 0-4-4m4 4 4-4M4 17v2a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-2"/>',
    "trash": '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 13a1 1 0 0 0 1 1h8a1 1 0 0 0 1-1l1-13M9 7V4h6v3"/>',
    "logout": '<path d="M15 4h4a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1h-4M10 17l-5-5 5-5M5 12h12"/>',
    "left": '<path d="m15 18-6-6 6-6"/>',
    "right": '<path d="m9 18 6-6-6-6"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "alert": '<path d="M12 3 2 20h20zM12 10v4M12 17h.01"/>',
    "check": '<path d="m5 12 5 5 9-10"/>',
    "edit": '<path d="M4 20h4L19 9l-4-4L4 16zM14 6l4 4"/>',
    "up": '<path d="M12 19V5m0 0-6 6m6-6 6 6"/>',
    "down": '<path d="M12 5v14m0 0-6-6m6 6 6-6"/>',
    "door": '<path d="M5 21V4a1 1 0 0 1 1-1h9l4 2v16M3 21h18M14 12h.01"/>',
    "chart": '<path d="M4 20V10M10 20V4M16 20v-7M22 20H2"/>',
    "staff": '<rect x="3" y="7" width="18" height="13" rx="2"/><path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2M3 13h18M12 12v2"/>',
    "print": '<path d="M6 9V3h12v6M6 18H4a1 1 0 0 1-1-1v-6a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v6a1 1 0 0 1-1 1h-2"/><rect x="6" y="14" width="12" height="7" rx="1"/>',
}


def icon(name, size=18):
    return Markup(
        f'<svg class="ic" width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" '
        f'stroke="currentColor" stroke-width="1.9" stroke-linecap="round" '
        f'stroke-linejoin="round" aria-hidden="true">{ICONS.get(name, "")}</svg>')


app.jinja_env.filters["money"] = money


def short_money(n):
    """Jadval kataklari uchun qisqa: 1,5 mln / 500 ming."""
    n = int(n or 0)
    if n >= 1_000_000:
        return f"{n / 1_000_000:.2f}".rstrip("0").rstrip(".").replace(".", ",") + " mln"
    if n >= 1000:
        return f"{n // 1000} ming"
    return str(n)


app.jinja_env.filters["mln"] = short_money
app.jinja_env.filters["ddate"] = disp_date
app.jinja_env.globals.update(icon=icon, month_label=month_label, month_add=month_add,
                             METHODS=METHODS, MONTHS=MONTHS)


def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


ROLES = {"admin": "Admin", "vakil": "Vakil", "bolim": "Bo'lim avanschisi", "yotoq": "Yotoqxona mas'uli"}
# Yotoqxona mas'uli ko'radigan sahifalar va (ruxsat berilsa) o'zgartiradigan amallar
YOTOQ_READ = {"dashboard", "rooms_page", "payments_page", "kassa_page", "worker_page", "settings_page", "logout",
              "password_change", "payments_excel", "kassa_excel", "salary_page"}
YOTOQ_WRITE = {"resident_add", "resident_leave", "resident_move", "resident_price", "resident_edit",
               "resident_delete", "room_save", "room_delete", "payment_add", "payment_edit", "payment_delete",
               "kassa_add", "kassa_edit", "kassa_delete", "exemption_add", "exemption_delete", "salary_pay",
               "staff_save", "staff_rate", "staff_rate_delete", "staff_toggle", "salary_link", "salary_link_all",
               "salary_skip", "salary_unlink", "staff_seed", "salary_skip_all"}
# Bo'lim avanschisi faqat shu sahifalarga kira oladi
BOLIM_PAGES = {"avans_page", "avans_add", "avans_delete", "avans_edit", "logout", "settings_page",
               "password_change"}


@app.context_processor
def _ctx():
    u = g.get("user")
    pending = 0
    if u and u["role"] == "admin":
        pending = q1("SELECT COUNT(*) c FROM avans WHERE deleted=0 AND status='pending'")["c"]
    return {"csrf_token": csrf_token, "me": u, "today": today_str(), "this_month": cur_month(),
            "ROLES": ROLES, "pending_count": pending, "is_bolim": bool(u and u["role"] == "bolim"),
            "is_yotoq": bool(u and u["role"] == "yotoq"), "can_write": can_write(),
            "is_manager": bool(u and (u["role"] == "admin" or (u["role"] == "yotoq" and u["can_edit"])))}


def can_write():
    """Yozuv qo'sha oladimi (faqat ko'radigan Yotoqxona mas'uli — yo'q)."""
    u = g.get("user")
    return bool(u and (u["role"] != "yotoq" or u["can_edit"]))


DEFAULT_AVANS_LIMIT = 3_000_000


def get_setting(key, default=None):
    r = q1("SELECT value FROM settings WHERE key=?", (key,))
    return r["value"] if r else default


def avans_limit():
    try:
        return int(get_setting("avans_limit", DEFAULT_AVANS_LIMIT))
    except (TypeError, ValueError):
        return DEFAULT_AVANS_LIMIT


def month_avans_total(wid, m):
    """Ishchining shu oy uchun oylikdan ushlanadigan jami: avanslar (kutilayotgan ham) + yotoqxona ushlanmasi."""
    a = q1("SELECT COALESCE(SUM(amount + CASE WHEN status='pending' THEN dorm_req ELSE 0 END),0) s "
           "FROM avans WHERE deleted=0 AND worker_id=? AND month=?", (wid, m))["s"]
    p = q1("SELECT COALESCE(SUM(amount),0) s FROM dorm_payments WHERE deleted=0 AND method='avans' "
           "AND worker_id=? AND COALESCE(avans_month,month)=?", (wid, m))["s"]
    return a + p


def worker_limit(wid):
    """Ishchining bo'limiga yozilgan limit; yozilmagan bo'lsa — umumiy limit."""
    r = q1("SELECT d.avans_limit FROM workers w LEFT JOIN departments d ON d.id=w.department_id WHERE w.id=?", (wid,))
    return r["avans_limit"] if r and r["avans_limit"] is not None else avans_limit()


def dept_limits():
    """{bo'lim nomi: amaldagi limit}"""
    gen = avans_limit()
    out = {d["name"]: (d["avans_limit"] if d["avans_limit"] is not None else gen) for d in q("SELECT * FROM departments")}
    out["Bo'limsiz"] = gen
    return out


def limit_warning(name, total, m, lim=None):
    lim = avans_limit() if lim is None else lim
    if lim and total > lim:
        return (f"⚠ Diqqat: {name}ning {month_label(m)} oyidagi jami avansi {money(total)} so'm — "
                f"belgilangan limit {money(lim)} so'mdan {money(total - lim)} so'm oshdi. "
                "Xodim shu oyda to'liq ishlamasa, bu avans bilan qarzga chiqishi mumkin.")
    return None


app.jinja_env.globals["avans_limit"] = avans_limit


def my_dept():
    """Bo'lim avanschisining bo'limi (boshqalar uchun None)."""
    u = g.get("user")
    if not u or u["role"] != "bolim":
        return None
    return q1("SELECT * FROM departments WHERE id=?", (u["department_id"],))


# ---------------------------------------------------------------- avtorizatsiya
def audit(action, details=""):
    u = g.get("user")
    ex("INSERT INTO audit(user_id,author,action,details,at) VALUES(?,?,?,?,?)",
       (u["id"] if u else None, author_name(), action, details, now_str()))


def author_name():
    u = g.get("user")
    if not u:
        return "Tizim"
    return u["full_name"] or u["username"]


@app.before_request
def _guard():
    g.user = None
    if request.endpoint in ("static",):
        return
    daily_backup()
    has_users = q1("SELECT 1 FROM users LIMIT 1")
    if request.endpoint == "setup":
        if has_users:
            return redirect(url_for("login"))
        return
    if not has_users:
        return redirect(url_for("setup"))
    uid = session.get("uid")
    if uid:
        g.user = q1("SELECT * FROM users WHERE id=? AND active=1", (uid,))
    if request.endpoint == "login":
        return
    if not g.user:
        return redirect(url_for("login", next=request.full_path))
    tok = request.form.get("_csrf")
    if request.method == "POST" and (not tok or tok != session.get("csrf")):
        abort(400)
    if g.user["role"] == "bolim" and request.endpoint not in BOLIM_PAGES:
        return redirect(url_for("avans_page"))
    if g.user["role"] == "yotoq":
        if request.endpoint in YOTOQ_WRITE and not g.user["can_edit"]:
            flash("Sizda faqat ko'rish huquqi bor.", "error")
            return back("dashboard")
        if request.endpoint not in YOTOQ_READ | YOTOQ_WRITE:
            return redirect(url_for("dashboard"))


def admin_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not g.user or g.user["role"] != "admin":
            flash("Bu amal faqat Admin uchun.", "error")
            return redirect(url_for("dashboard"))
        return fn(*a, **kw)
    return wrapper


def manager_required(fn):
    """Admin yoki o'zgartirish ruxsati bor Yotoqxona mas'uli."""
    @wraps(fn)
    def wrapper(*a, **kw):
        u = g.user
        if not u or not (u["role"] == "admin" or (u["role"] == "yotoq" and u["can_edit"])):
            flash("Bu amalga ruxsatingiz yo'q.", "error")
            return redirect(url_for("dashboard"))
        return fn(*a, **kw)
    return wrapper


def can_delete(row):
    """Admin hammasini, Vakil esa faqat o'zi bugun yozganini o'chira oladi."""
    u = g.get("user")
    if not u or not row:
        return False
    if u["role"] == "admin":
        return True
    if u["role"] == "yotoq":
        return bool(u["can_edit"])
    status = row["status"] if "status" in row.keys() else None
    if status == "approved" and u["role"] == "bolim":
        return False                      # tasdiqlangan avans qulflanadi
    if status == "pending":
        return row["user_id"] == u["id"]  # tasdiqlanmaguncha o'zi tuzata oladi
    return row["user_id"] == u["id"] and (row["created_at"] or "")[:10] == today_str()


app.jinja_env.globals["can_delete"] = can_delete


def back(default="dashboard", **kw):
    nxt = request.form.get("next") or request.args.get("next")
    if nxt and nxt.startswith("/") and not nxt.startswith("//"):
        return redirect(nxt)
    return redirect(url_for(default, **kw))


@app.route("/setup", methods=["GET", "POST"])
def setup():
    if request.method == "POST":
        username = request.form.get("username", "").strip().lower()
        full_name = request.form.get("full_name", "").strip() or "Admin"
        pw = request.form.get("password", "")
        if not username or len(pw) < 4:
            flash("Login va kamida 4 belgili parol kiriting.", "error")
        elif pw != request.form.get("password2"):
            flash("Parollar mos kelmadi.", "error")
        else:
            uid = ex("INSERT INTO users(username,full_name,password_hash,role,created_at) "
                     "VALUES(?,?,?,?,?)",
                     (username, full_name, generate_password_hash(pw), "admin", now_str()))
            session.permanent = True
            session["uid"] = uid
            flash("Admin yaratildi. Xush kelibsiz!", "success")
            return redirect(url_for("dashboard"))
    return render_template("setup.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        u = q1("SELECT * FROM users WHERE username=? AND active=1",
               (request.form.get("username", "").strip().lower(),))
        if u and check_password_hash(u["password_hash"], request.form.get("password", "")):
            session.clear()
            session.permanent = True
            session["uid"] = u["id"]
            nxt = request.args.get("next") or ""
            if nxt.startswith("/") and not nxt.startswith("//"):
                return redirect(nxt)
            return redirect(url_for("dashboard"))
        flash("Login yoki parol noto'g'ri.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------------------------------------------------------------- domen
def departments():
    return q("SELECT d.*, (SELECT COUNT(*) FROM workers w WHERE w.department_id=d.id AND w.active=1) cnt "
             "FROM departments d ORDER BY d.sort, d.name")


def dept_id(name, create=True):
    name = norm_name(name)
    if not name:
        return None
    for d in q("SELECT id,name FROM departments"):
        if name_key(d["name"]) == name.lower():
            return d["id"]
    if not create:
        return None
    return ex("INSERT INTO departments(name,sort) VALUES(?,100)", (name,))


def workers(active_only=True):
    return q("SELECT w.*, d.name dept FROM workers w LEFT JOIN departments d ON d.id=w.department_id "
             + ("WHERE w.active=1 " if active_only else "") + "ORDER BY w.name COLLATE NOCASE")


def find_worker(name):
    key = name_key(name)
    if not key:
        return None
    for w in q("SELECT * FROM workers WHERE active=1"):
        if name_key(w["name"]) == key:
            return w
    return None


def _fuzzy_key(text):
    """Imlo farqlarini tekislash: h→x, o'/u, apostroflar, otasining ismi qo'shimchalari."""
    s = norm_name(text).lower().replace("ʻ", "'").replace("`", "'").replace("h", "x")
    s = re.sub(r"\b(o'g'li|ogli|o'gli|qizi)\b", " ", s)
    s = s.replace("o'", "u").replace("'", "")
    return " ".join(re.sub(r"[^a-zа-яё0-9 ]", " ", s).split()[:2])


def similar_workers(name, dept_id_=None, limit=3):
    """Yangi ism kiritilganda ro'yxatdagi o'xshash ishchilar (takror yaratilmasin)."""
    import difflib
    k = _fuzzy_key(name)
    if not k:
        return []
    sql = "SELECT w.*, d.name dept FROM workers w LEFT JOIN departments d ON d.id=w.department_id WHERE w.active=1"
    params = ()
    if dept_id_:
        sql += " AND w.department_id=?"
        params = (dept_id_,)
    scored = []
    for w in q(sql, params):
        wk = _fuzzy_key(w["name"])
        r = difflib.SequenceMatcher(None, k, wk).ratio()
        # familiya o'xshash va ism bir xil boshlansa ham hisoblaymiz
        kp, wp = k.split(), wk.split()
        if len(kp) > 1 and len(wp) > 1 and kp[1][:4] == wp[1][:4] and \
                difflib.SequenceMatcher(None, kp[0], wp[0]).ratio() >= 0.75:
            r = max(r, 0.8)
        if r >= 0.78:
            scored.append((r, w))
    return [w for _, w in sorted(scored, key=lambda x: -x[0])[:limit]]


def duplicate_guard(name, dept_id_=None):
    """O'xshash ishchi bo'lsa va «yangi ishchi» tasdiqlanmagan bo'lsa — ogohlantirish matnini qaytaradi."""
    if request.form.get("confirm_new") == "1":
        return None
    sim = similar_workers(name, dept_id_)
    if not sim:
        return None
    no_dept = "bo'limsiz"
    names = "; ".join("«%s» (%s)" % (w["name"], w["dept"] or no_dept) for w in sim)
    return (f"«{name}» ro'yxatda yo'q, lekin shunga o'xshash ishchi bor: {names}. Shu odam bo'lsa — ismini ro'yxatdan "
            "tanlang. Haqiqatan yangi ishchi bo'lsa — «Ha, bu yangi ishchi» ni belgilab qayta saqlang.")


def get_worker(wid):
    return q1("SELECT w.*, d.name dept FROM workers w LEFT JOIN departments d ON d.id=w.department_id "
              "WHERE w.id=?", (wid,))


def active_resident(wid, m=None):
    m = m or cur_month()
    return q1("SELECT r.*, rm.section, rm.number room_no FROM residents r JOIN rooms rm ON rm.id=r.room_id "
              "WHERE r.worker_id=? AND r.start_month<=? AND (r.end_month IS NULL OR r.end_month>=?) "
              "ORDER BY r.start_month DESC LIMIT 1", (wid, m, m))


def worker_exemptions(wid):
    return q("SELECT * FROM exemptions WHERE worker_id=? ORDER BY start_month DESC", (wid,))


def is_exempt(exs, mm):
    """Shu oyda ishchi yotoqxona pulidan ozodmi."""
    return next((e for e in exs if e["start_month"] <= mm and (e["end_month"] is None or e["end_month"] >= mm)), None)


def month_due(res, exs, mm):
    """Ishchining mm oyi uchun to'lashi kerak bo'lgan summa (ozod bo'lsa 0)."""
    if is_exempt(exs, mm):
        return 0
    return sum(r["price"] for r in res if r["start_month"] <= mm and (r["end_month"] is None or r["end_month"] >= mm))


def worker_balance(wid, upto):
    """(to'langan - kerak) — manfiy bo'lsa qarz, musbat bo'lsa oldindan to'lagan."""
    due = 0
    exs = worker_exemptions(wid)
    for r in q("SELECT * FROM residents WHERE worker_id=? AND start_month<=?", (wid, upto)):
        end = min(r["end_month"] or upto, upto)
        due += sum(r["price"] for mm in months_range(r["start_month"], end) if not is_exempt(exs, mm))
    paid = q1("SELECT COALESCE(SUM(amount),0) s FROM dorm_payments WHERE worker_id=? AND deleted=0 "
              "AND month<=?", (wid, upto))["s"]
    return paid - due


def month_status(m):
    rows = q("""SELECT r.id rid, r.price, r.start_month, r.end_month, w.id wid, w.name, d.name dept,
                       rm.section, rm.number room_no, rm.id room_id
                FROM residents r JOIN workers w ON w.id=r.worker_id JOIN rooms rm ON rm.id=r.room_id
                LEFT JOIN departments d ON d.id=w.department_id
                WHERE r.start_month<=? AND (r.end_month IS NULL OR r.end_month>=?)
                ORDER BY r.start_month DESC""", (m, m))
    paid = {}
    methods = {}
    for p in q("SELECT worker_id, amount, method FROM dorm_payments WHERE deleted=0 AND month=?", (m,)):
        paid[p["worker_id"]] = paid.get(p["worker_id"], 0) + p["amount"]
        methods.setdefault(p["worker_id"], set()).add(p["method"])
    seen, out = set(), []
    for r in rows:
        if r["wid"] in seen:
            continue
        seen.add(r["wid"])
        d = dict(r)
        d["paid"] = paid.get(r["wid"], 0)
        d["methods"] = ", ".join(METHODS[x] for x in sorted(methods.get(r["wid"], [])))
        d["balance"] = worker_balance(r["wid"], m)
        ex_row = is_exempt(worker_exemptions(r["wid"]), m)
        d["exempt"] = bool(ex_row)
        d["exempt_reason"] = ex_row["reason"] if ex_row else ""
        d["due"] = 0 if ex_row else d["price"]
        if ex_row:
            d["status"], d["status_label"] = "exempt", "Ozod"
        elif d["paid"] >= d["price"]:
            d["status"], d["status_label"] = "paid", "To'landi"
        elif d["balance"] >= 0:
            d["status"], d["status_label"] = "paid", "Oldindan to'langan"
        elif d["paid"] > 0:
            d["status"], d["status_label"] = "partial", "Qisman"
        else:
            d["status"], d["status_label"] = "unpaid", "To'lanmagan"
        d["debt"] = max(0, -d["balance"])
        d["suggest"] = d["debt"] if d["debt"] else max(0, d["due"] - d["paid"])
        out.append(d)
    out.sort(key=lambda d: (d["section"], d["room_no"], d["name"]))
    collected = q1("SELECT COALESCE(SUM(amount),0) s FROM dorm_payments WHERE deleted=0 AND month=?",
                   (m,))["s"]
    summary = {
        "count": len(out),
        "expected": sum(d["due"] for d in out),
        "collected": collected,
        "debt": sum(d["debt"] for d in out),
        "paid_n": sum(1 for d in out if d["status"] == "paid"),
        "partial_n": sum(1 for d in out if d["status"] == "partial"),
        "unpaid_n": sum(1 for d in out if d["status"] == "unpaid"),
        "exempt_n": sum(1 for d in out if d["status"] == "exempt"),
    }
    return out, summary


def all_debtors(m):
    """Yotoqxonada yashagan (hozir yoki avval) va qarzi bor hamma."""
    out = []
    for r in q("SELECT DISTINCT worker_id FROM residents WHERE start_month<=?", (m,)):
        bal = worker_balance(r["worker_id"], m)
        if bal < 0:
            w = get_worker(r["worker_id"])
            out.append({"wid": w["id"], "name": w["name"], "dept": w["dept"], "debt": -bal,
                        "living": bool(active_resident(w["id"], m))})
    out.sort(key=lambda d: -d["debt"])
    return out


def kassa_ledger():
    rows = [dict(r) for r in q("SELECT * FROM kassa WHERE deleted=0")]
    # Har oyning tushumi eng ko'p pul tushgan sanaga qo'yiladi (kechikib to'lagan bitta odam butun oyni surmasin)
    main_day = {}
    for r in q("SELECT month, date, SUM(amount) s FROM dorm_payments WHERE deleted=0 GROUP BY month, date"):
        score = (r["date"] >= r["month"], r["s"])      # avvalo o'sha oy yoki undan keyingi sanalar
        if score > main_day.get(r["month"], ("", (False, -1)))[1]:
            main_day[r["month"]] = (r["date"], score)
    for r in q("SELECT month, SUM(amount) s, COUNT(DISTINCT worker_id) n "
               "FROM dorm_payments WHERE deleted=0 GROUP BY month"):
        rows.append({"id": None, "date": main_day[r["month"]][0], "kind": "kirim", "amount": r["s"],
                     "category": DORM_CAT, "author": "Avtomatik", "source": "dorm",
                     "month": r["month"], "user_id": None, "created_at": "",
                     "note": f"{month_label(r['month'])} — {r['n']} kishidan yig'ilgan"})
    rows.sort(key=lambda r: (r["date"], 1 if r["source"] == "dorm" else 0, r["id"] or 0))
    bal = 0
    for r in rows:
        bal += r["amount"] if r["kind"] == "kirim" else -r["amount"]
        r["balance"] = bal
    return rows, bal


def section_order():
    return [r["section"] for r in q("SELECT section, MIN(sort*1000+id) o FROM rooms GROUP BY section ORDER BY o")]


# ---------------------------------------------------------------- bosh sahifa
@app.route("/")
def dashboard():
    m = cur_month()
    rows, st = month_status(m)
    ledger, balance = kassa_ledger()
    cap = q1("SELECT COALESCE(SUM(capacity),0) s FROM rooms")["s"]
    av = q1("SELECT COALESCE(SUM(amount),0) s, COUNT(DISTINCT worker_id) n FROM avans WHERE deleted=0 AND status='approved' AND month=?",
            (m,))
    # 12 oylik kirim/chiqim grafigi
    months = [month_add(m, -i) for i in range(11, -1, -1)]
    chart = {mm: {"kirim": 0, "chiqim": 0} for mm in months}
    for r in ledger:
        mm = r["date"][:7]
        if mm in chart:
            chart[mm][r["kind"]] += r["amount"]
    peak = max([1] + [v["kirim"] for v in chart.values()] + [v["chiqim"] for v in chart.values()])
    chart_rows = [{"m": mm, "label": MONTHS[int(mm[5:]) - 1][:3], "kirim": chart[mm]["kirim"],
                   "chiqim": chart[mm]["chiqim"],
                   "kh": round(chart[mm]["kirim"] / peak * 100, 1),
                   "ch": round(chart[mm]["chiqim"] / peak * 100, 1)} for mm in months]
    year = m[:4]
    cats = {}
    for r in ledger:
        if r["kind"] == "chiqim" and r["date"][:4] == year:
            cats[r["category"] or "Boshqa"] = cats.get(r["category"] or "Boshqa", 0) + r["amount"]
    cat_total = sum(cats.values()) or 1
    cat_rows = sorted(({"name": k, "sum": v, "pct": round(v / cat_total * 100, 1)} for k, v in cats.items()),
                      key=lambda x: -x["sum"])
    recent = q("SELECT * FROM audit ORDER BY id DESC LIMIT 8")
    report_ready = month_add(m, -1) if (date.today().day <= 10 and g.user["role"] in ("admin", "vakil")) else None
    return render_template("dashboard.html", m=m, report_ready=report_ready, st=st, balance=balance, cap=cap, av=av,
                           chart_rows=chart_rows, cat_rows=cat_rows, year=year,
                           debtors=all_debtors(m)[:8], recent=recent,
                           unpaid=[r for r in rows if r["status"] in ("unpaid", "partial")][:8])


# ---------------------------------------------------------------- yotoqxona
@app.route("/yotoqxona")
def rooms_page():
    m = month_arg()
    rows, st = month_status(m)
    by_room = {}
    for r in rows:
        by_room.setdefault(r["room_id"], []).append(r)
    sections = []
    for sec in section_order():
        rms = []
        for rm in q("SELECT * FROM rooms WHERE section=? ORDER BY number", (sec,)):
            occ = by_room.get(rm["id"], [])
            rms.append({"room": rm, "occ": occ, "free": max(0, rm["capacity"] - len(occ))})
        sections.append({"name": sec, "rooms": rms,
                         "cap": sum(x["room"]["capacity"] for x in rms),
                         "occ": sum(len(x["occ"]) for x in rms)})
    free_rooms = [x["room"] for s in sections for x in s["rooms"] if x["free"] > 0]
    return render_template("rooms.html", m=m, st=st, sections=sections, free_rooms=free_rooms,
                           all_rooms=q("SELECT * FROM rooms ORDER BY section, number"),
                           workers=workers(), depts=departments(), section_names=section_order())


@app.route("/yotoqxona/joylash", methods=["POST"])
def resident_add():
    name = norm_name(request.form.get("name"))
    room = q1("SELECT * FROM rooms WHERE id=?", (request.form.get("room_id"),))
    start = request.form.get("start_month")
    if not name or not room or not valid_month(start):
        flash("Ism, xona va oyni to'g'ri kiriting.", "error")
        return back("rooms_page")
    w = find_worker(name)
    if not w:
        warn = duplicate_guard(name)
        if warn:
            flash(warn, "warn")
            return back("rooms_page")
        did = dept_id(request.form.get("dept") or "Boshqa")
        wid = ex("INSERT INTO workers(name,department_id,created_at) VALUES(?,?,?)", (name, did, now_str()))
        w = get_worker(wid)
    cur = active_resident(w["id"], start)
    if cur:
        flash(f"{w['name']} allaqachon {cur['section']}, {cur['room_no']}-xonada yashaydi. "
              "Ko'chirish uchun ishchi sahifasidan foydalaning.", "error")
        return back("rooms_page")
    price = parse_amount(request.form.get("price"))
    if price is None:
        price = room["price"]
    ex("INSERT INTO residents(worker_id,room_id,price,start_month,created_at) VALUES(?,?,?,?,?)",
       (w["id"], room["id"], price, start, now_str()))
    audit("Joylashtirildi", f"{w['name']} → {room['section']} {room['number']}-xona, {money(price)}")
    flash(f"{w['name']} {room['number']}-xonaga joylashtirildi.", "success")
    return back("rooms_page")


@app.route("/resident/<int:rid>/chiqar", methods=["POST"])
def resident_leave(rid):
    r = q1("SELECT * FROM residents WHERE id=?", (rid,))
    end = request.form.get("end_month")
    if r and valid_month(end) and end < r["start_month"]:
        # Oxirgi oy shu yozuvdan oldin: ishchi oldingi yozuv bo'yicha yashagan bo'lsa — bu yozuv ortiqcha
        prev = q1("SELECT * FROM residents WHERE worker_id=? AND id<>? AND start_month<=? AND end_month>=?",
                  (r["worker_id"], rid, end, end))
        if prev:
            ex("DELETE FROM residents WHERE id=?", (rid,))
            ex("DELETE FROM residents WHERE worker_id=? AND start_month>? AND id<>?",
               (r["worker_id"], end, prev["id"]))
            ex("UPDATE residents SET end_month=? WHERE id=?", (end, prev["id"]))
            w = get_worker(r["worker_id"])
            audit("Yotoqxonadan chiqdi", f"{w['name']}, oxirgi oy: {month_label(end)}")
            flash(f"{w['name']} yotoqxonadan chiqarildi ({month_label(end)} oxirgi oy).", "success")
            return back("rooms_page")
    if not r or not valid_month(end) or end < r["start_month"] or (r["end_month"] and end > r["end_month"]):
        flash(f"Oy noto'g'ri: bu yozuv {month_label(r['start_month']) if r else ''} dan boshlangan.", "error")
        return back("rooms_page")
    ex("UPDATE residents SET end_month=? WHERE id=?", (end, rid))
    w = get_worker(r["worker_id"])
    audit("Yotoqxonadan chiqdi", f"{w['name']}, oxirgi oy: {month_label(end)}")
    flash(f"{w['name']} yotoqxonadan chiqarildi ({month_label(end)} oxirgi oy).", "success")
    return back("rooms_page")


@app.route("/resident/<int:rid>/kochir", methods=["POST"])
def resident_move(rid):
    r = q1("SELECT * FROM residents WHERE id=?", (rid,))
    room = q1("SELECT * FROM rooms WHERE id=?", (request.form.get("room_id"),))
    m = request.form.get("month")
    if (not r or not room or not valid_month(m) or m < r["start_month"]
            or (r["end_month"] and m > r["end_month"])):
        flash("Ma'lumot noto'g'ri.", "error")
        return back("rooms_page")
    price = parse_amount(request.form.get("price"))
    if price is None:
        price = room["price"]
    if room["id"] == r["room_id"] and price == r["price"]:
        flash("Ishchi allaqachon shu xonada, shu narxda — o'zgarish yo'q.", "error")
        return back("rooms_page")
    if m == r["start_month"]:
        ex("UPDATE residents SET room_id=?, price=? WHERE id=?", (room["id"], price, rid))
    else:
        ex("UPDATE residents SET end_month=? WHERE id=?", (month_add(m, -1), rid))
        ex("INSERT INTO residents(worker_id,room_id,price,start_month,end_month,created_at) VALUES(?,?,?,?,?,?)",
           (r["worker_id"], room["id"], price, m, r["end_month"], now_str()))
    w = get_worker(r["worker_id"])
    audit("Ko'chirildi", f"{w['name']} → {room['section']} {room['number']}-xona ({month_label(m)} dan)")
    flash(f"{w['name']} {room['number']}-xonaga ko'chirildi.", "success")
    return back("rooms_page")


@app.route("/resident/<int:rid>/narx", methods=["POST"])
def resident_price(rid):
    r = q1("SELECT * FROM residents WHERE id=?", (rid,))
    price = parse_amount(request.form.get("price"))
    if not r or price is None:
        flash("Narx noto'g'ri.", "error")
        return back("rooms_page")
    ex("UPDATE residents SET price=? WHERE id=?", (price, rid))
    w = get_worker(r["worker_id"])
    audit("Narx o'zgardi", f"{w['name']}: {money(r['price'])} → {money(price)}")
    flash("Narx saqlandi.", "success")
    return back("rooms_page")


@app.route("/room/save", methods=["POST"])
@manager_required
def room_save():
    sec = norm_name(request.form.get("section"))
    try:
        num = int(request.form.get("number"))
        capacity = int(request.form.get("capacity"))
    except (TypeError, ValueError):
        flash("Xona raqami va o'rinlar sonini kiriting.", "error")
        return back("rooms_page")
    price = parse_amount(request.form.get("price")) or 0
    rid = request.form.get("id")
    if not sec:
        flash("Bo'limni kiriting.", "error")
        return back("rooms_page")
    if rid:
        ex("UPDATE rooms SET section=?, number=?, capacity=?, price=? WHERE id=?", (sec, num, capacity, price, rid))
        audit("Xona tahrirlandi", f"{sec} {num}-xona")
    else:
        ex("INSERT INTO rooms(section,number,capacity,price) VALUES(?,?,?,?)", (sec, num, capacity, price))
        audit("Xona qo'shildi", f"{sec} {num}-xona")
    flash("Xona saqlandi.", "success")
    return back("rooms_page")


@app.route("/room/<int:rid>/delete", methods=["POST"])
@manager_required
def room_delete(rid):
    if q1("SELECT 1 FROM residents WHERE room_id=?", (rid,)):
        flash("Bu xonada yashagan odamlar tarixi bor — o'chirib bo'lmaydi.", "error")
    else:
        ex("DELETE FROM rooms WHERE id=?", (rid,))
        flash("Xona o'chirildi.", "success")
    return back("rooms_page")


# ---------------------------------------------------------------- to'lovlar
def add_dorm_payment(wid, m, amount, method, d, note="", avans_id=None, avans_month=None):
    """To'lovni avval eng eski to'lanmagan oylarga, qolganini m oyiga yozadi."""
    res = q("SELECT * FROM residents WHERE worker_id=? AND start_month<=?", (wid, m))
    exs = worker_exemptions(wid)
    plan = []
    left = amount
    if res:
        paid = {r["month"]: r["s"] for r in q("SELECT month, SUM(amount) s FROM dorm_payments WHERE worker_id=? "
                                               "AND deleted=0 GROUP BY month", (wid,))}
        for mm in months_range(min(r["start_month"] for r in res), month_add(m, -1)):
            due = month_due(res, exs, mm)
            gap = due - paid.get(mm, 0)
            if gap > 0 and left > 0:
                take = min(gap, left)
                plan.append((mm, take))
                left -= take
    if left > 0:
        plan.append((m, left))
    for mm, amt in plan:
        ex("INSERT INTO dorm_payments(worker_id,month,amount,method,avans_id,avans_month,date,user_id,author,note,"
           "created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
           (wid, mm, amt, method, avans_id, avans_month, d, g.user["id"], author_name(), note, now_str()))
    return ", ".join(f"{month_label(mm)}: {money(amt)}" for mm, amt in plan)


@app.route("/tolovlar")
def payments_page():
    m = month_arg()
    rows, st = month_status(m)
    f = request.args.get("f", "all")
    if f == "paid":
        shown = [r for r in rows if r["status"] in ("paid", "exempt")]
    elif f == "debt":
        shown = [r for r in rows if r["status"] in ("unpaid", "partial")]
    else:
        shown = rows
    ids = {r["wid"] for r in rows}
    others = q("SELECT p.*, w.name FROM dorm_payments p JOIN workers w ON w.id=p.worker_id "
               "WHERE p.deleted=0 AND p.month=? ORDER BY p.date DESC, p.id DESC", (m,))
    extra = [p for p in others if p["worker_id"] not in ids]
    # Har bir yashovchining oxirgi to'lovlari — qatordan bekor qilish/tuzatish uchun
    wpays = {}
    if shown:
        marks = ",".join("?" * len(shown))
        for p in q(f"SELECT * FROM dorm_payments WHERE deleted=0 AND worker_id IN ({marks}) "
                   "ORDER BY month DESC, date DESC, id DESC", [r["wid"] for r in shown]):
            wpays.setdefault(p["worker_id"], []).append(p)
    return render_template("payments.html", m=m, rows=shown, st=st, f=f, extra=extra,
                           log=others, debtors=all_debtors(m), wpays=wpays)


@app.route("/tolov/add", methods=["POST"])
def payment_add():
    w = get_worker(request.form.get("worker_id"))
    m = request.form.get("month")
    amount = parse_amount(request.form.get("amount"))
    method = request.form.get("method")
    if not w or not valid_month(m) or not amount or method not in METHODS:
        flash("To'lov ma'lumotlari noto'g'ri.", "error")
        return back("payments_page", m=m)
    parts = add_dorm_payment(w["id"], m, amount, method, parse_date(request.form.get("date")),
                             request.form.get("note", "").strip())
    audit("Yotoqxona to'lovi", f"{w['name']}: {money(amount)} ({METHODS[method]}; {parts})")
    flash(f"{w['name']} — {money(amount)} so'm to'lov yozildi ({parts}).", "success")
    return back("payments_page", m=m)


@app.route("/tolov/<int:pid>/delete", methods=["POST"])
def payment_delete(pid):
    p = q1("SELECT * FROM dorm_payments WHERE id=?", (pid,))
    if not can_delete(p):
        flash("Bu yozuvni o'chirishga ruxsat yo'q.", "error")
        return back("payments_page")
    ex("UPDATE dorm_payments SET deleted=1 WHERE id=?", (pid,))
    w = get_worker(p["worker_id"])
    audit("To'lov o'chirildi", f"{w['name']}: {money(p['amount'])} ({month_label(p['month'])})")
    flash("To'lov o'chirildi.", "success")
    return back("payments_page", m=p["month"])


# ---------------------------------------------------------------- avans
def avans_groups(m, only_dept=None):
    """Bo'limlar bo'yicha avans jamlari. Tasdiqlanmaganlar alohida (pend) hisoblanadi."""
    data = {}

    def slot(wid):
        if wid not in data:
            w = get_worker(wid)
            data[wid] = {"wid": wid, "name": w["name"], "dept": w["dept"] or "Bo'limsiz", "avans": 0,
                         "dorm": 0, "pend": 0, "authors": [], "last": "", "n": 0, "items": []}
        return data[wid]

    for a in q("SELECT * FROM avans WHERE deleted=0 AND month=? ORDER BY date, id", (m,)):
        s = slot(a["worker_id"])
        if a["status"] == "pending":
            s["pend"] += a["amount"] + a["dorm_req"]
        else:
            s["avans"] += a["amount"]
        if a["amount"] > 0:              # 1-avans, 2-avans… sanasi bilan
            s["items"].append({"date": a["date"], "amount": a["amount"], "pending": a["status"] == "pending",
                               "author": a["author"]})
        s["n"] += 1
        s["last"] = max(s["last"], a["date"])
        if a["author"] and a["author"] not in s["authors"]:
            s["authors"].append(a["author"])
    for p in q("SELECT * FROM dorm_payments WHERE deleted=0 AND method='avans' AND COALESCE(avans_month,month)=?", (m,)):
        s = slot(p["worker_id"])
        s["dorm"] += p["amount"]
        s["last"] = max(s["last"], p["date"])
        if p["author"] and p["author"] not in s["authors"]:
            s["authors"].append(p["author"])
    groups = {}
    for s in data.values():
        s["jami"] = s["avans"] + s["dorm"]
        if only_dept and s["dept"] != only_dept:
            continue
        groups.setdefault(s["dept"], []).append(s)
    order = [d["name"] for d in departments()] + ["Bo'limsiz"]
    out = []
    for name in sorted(groups, key=lambda x: order.index(x) if x in order else 999):
        items = sorted(groups[name], key=lambda s: s["name"].lower())
        out.append({"name": name, "rows": items, "avans": sum(i["avans"] for i in items),
                    "dorm": sum(i["dorm"] for i in items), "jami": sum(i["jami"] for i in items),
                    "pend": sum(i["pend"] for i in items)})
    return out


@app.route("/avans")
def avans_page():
    m = month_arg()
    mine = my_dept()
    d = mine["name"] if mine else request.args.get("d", "")
    groups = avans_groups(m, only_dept=mine["name"] if mine else None)
    shown = [x for x in groups if not d or x["name"] == d]
    entries = q("""SELECT 'avans' kind, a.id, a.worker_id, a.amount, a.date, a.author, a.note, a.user_id, a.created_at,
                          w.name, COALESCE(dp.name,'Bo''limsiz') dept, NULL method, a.status, a.dorm_req,
                          a.approved_by, a.approved_at, a.month dmonth,
                          (SELECT COALESCE(SUM(p2.amount),0) FROM dorm_payments p2 WHERE p2.deleted=0 AND p2.avans_id=a.id) dorm_linked
                   FROM avans a JOIN workers w ON w.id=a.worker_id LEFT JOIN departments dp ON dp.id=w.department_id
                   WHERE a.deleted=0 AND a.month=?
                   UNION ALL
                   SELECT 'dorm', p.id, p.worker_id, p.amount, p.date, p.author, p.note, p.user_id, p.created_at,
                          w.name, COALESCE(dp.name,'Bo''limsiz'), p.method, 'approved', 0, NULL, NULL, p.month, 0
                   FROM dorm_payments p JOIN workers w ON w.id=p.worker_id LEFT JOIN departments dp ON dp.id=w.department_id
                   WHERE p.deleted=0 AND p.method='avans' AND COALESCE(p.avans_month,p.month)=?
                   ORDER BY 9 DESC""", (m, m))
    if d:
        entries = [e for e in entries if e["dept"] == d]
    pending = [e for e in entries if e["status"] == "pending"]
    # Avans formasi uchun: kim yotoqxonada va shu oy qancha to'lashi kerak
    rows, _ = month_status(m)
    dorm_info = {r["wid"]: {"price": r["price"], "paid": r["paid"], "suggest": r["suggest"], "exempt": r["exempt"],
                            "room": f"{r['section']}, {r['room_no']}-xona"} for r in rows}
    month_tot = {s["wid"]: s["jami"] + s["pend"] for gr in avans_groups(m) for s in gr["rows"]}
    dlim = dept_limits()
    wl = [{"id": w["id"], "name": w["name"], "dept": w["dept"] or "", "dorm": dorm_info.get(w["id"]),
           "total": month_tot.get(w["id"], 0), "limit": dlim.get(w["dept"] or "Bo'limsiz", 0)}
          for w in workers() if not mine or w["department_id"] == mine["id"]]
    return render_template("avans.html", m=m, d=d, groups=groups, shown=shown, entries=entries,
                           pending=pending, wl=wl, depts=[mine] if mine else departments(), mine=mine,
                           month_tot=month_tot, dlim=dlim,
                           total={"avans": sum(x["avans"] for x in shown), "dorm": sum(x["dorm"] for x in shown),
                                  "jami": sum(x["jami"] for x in shown), "pend": sum(x["pend"] for x in shown),
                                  "n": sum(len(x["rows"]) for x in shown)})


@app.route("/avans/add", methods=["POST"])
def avans_add():
    m = request.form.get("month")
    name = norm_name(request.form.get("name"))
    amount = parse_amount(request.form.get("amount")) or 0
    dorm_amount = parse_amount(request.form.get("dorm_amount")) or 0
    if request.form.get("dorm") != "1":
        dorm_amount = 0
    if not valid_month(m) or not name or (amount <= 0 and dorm_amount <= 0):
        flash("Ism va summani kiriting.", "error")
        return back("avans_page", m=m)
    mine = my_dept()
    w = find_worker(name)
    dept = mine["name"] if mine else norm_name(request.form.get("dept"))
    if mine and w and w["department_id"] != mine["id"]:
        flash(f"«{w['name']}» {mine['name']} bo'limida emas — unga avans yoza olmaysiz.", "error")
        return back("avans_page", m=m)
    if not w:
        if not dept:
            flash(f"«{name}» ro'yxatda yo'q. Yangi ishchi uchun bo'limni tanlang.", "error")
            return back("avans_page", m=m)
        warn = duplicate_guard(name, mine["id"] if mine else None)
        if warn:
            flash(warn, "warn")
            return back("avans_page", m=m)
        wid = ex("INSERT INTO workers(name,department_id,created_at) VALUES(?,?,?)",
                 (name, dept_id(dept), now_str()))
        w = get_worker(wid)
        audit("Yangi ishchi", f"{name} ({dept})")
    elif dept and not w["department_id"]:
        ex("UPDATE workers SET department_id=? WHERE id=?", (dept_id(dept), w["id"]))
    d = parse_date(request.form.get("date"))
    note = request.form.get("note", "").strip()

    if mine:
        # Bo'lim avanschisi yozgani Admin tasdiqlaguncha kutib turadi
        ex("INSERT INTO avans(worker_id,month,amount,date,user_id,author,note,created_at,status,dorm_req) "
           "VALUES(?,?,?,?,?,?,?,?,?,?)",
           (w["id"], m, amount, d, g.user["id"], author_name(), note, now_str(), "pending", dorm_amount))
        warn = limit_warning(w["name"], month_avans_total(w["id"], m), m, worker_limit(w["id"]))
        audit("Avans (tasdiqlash kutilmoqda)",
              f"{w['name']}: avans {money(amount)}, yotoqxona {money(dorm_amount)} ({month_label(m)})"
              + (" — LIMITDAN OSHDI" if warn else ""))
        flash(f"{w['name']}: {money(amount + dorm_amount)} so'm yozildi — Admin tasdiqlashini kutadi.", "success")
        if warn:
            flash(warn, "warn")
        return back("avans_page", m=m)

    aid = None
    if amount > 0:
        aid = ex("INSERT INTO avans(worker_id,month,amount,date,user_id,author,note,created_at,approved_by,approved_at) "
                 "VALUES(?,?,?,?,?,?,?,?,?,?)",
                 (w["id"], m, amount, d, g.user["id"], author_name(), note, now_str(), author_name(), now_str()))
    parts = ""
    if dorm_amount > 0:
        parts = add_dorm_payment(w["id"], m, dorm_amount, "avans", d, note, avans_id=aid, avans_month=m)
    warn = limit_warning(w["name"], month_avans_total(w["id"], m), m, worker_limit(w["id"]))
    audit("Avans", f"{w['name']}: avans {money(amount)}, yotoqxona {money(dorm_amount)} ({month_label(m)})"
          + (" — LIMITDAN OSHDI" if warn else ""))
    msg = f"{w['name']}: avans {money(amount)} so'm"
    if dorm_amount:
        msg += f", yotoqxona uchun {money(dorm_amount)} ushlandi ({parts})"
    flash(msg + ".", "success")
    if warn:
        flash(warn, "warn")
    return back("avans_page", m=m)


def approve_avans(a):
    ex("UPDATE avans SET status='approved', approved_by=?, approved_at=? WHERE id=?",
       (author_name(), now_str(), a["id"]))
    if a["dorm_req"] > 0:
        add_dorm_payment(a["worker_id"], a["month"], a["dorm_req"], "avans", a["date"], a["note"] or "",
                         avans_id=a["id"], avans_month=a["month"])
    w = get_worker(a["worker_id"])
    audit("Avans tasdiqlandi", f"{w['name']}: avans {money(a['amount'])}, yotoqxona {money(a['dorm_req'])} "
                               f"({month_label(a['month'])}, yozgan: {a['author']})")


@app.route("/avans/<int:aid>/tasdiq", methods=["POST"])
@admin_required
def avans_approve(aid):
    a = q1("SELECT * FROM avans WHERE id=? AND deleted=0 AND status='pending'", (aid,))
    if a:
        approve_avans(a)
        flash(f"Tasdiqlandi: {get_worker(a['worker_id'])['name']} — {money(a['amount'] + a['dorm_req'])} so'm.",
              "success")
    return back("avans_page")


@app.route("/avans/tasdiq-hammasi", methods=["POST"])
@admin_required
def avans_approve_all():
    m = request.form.get("month")
    d = request.form.get("d", "")
    rows = q("SELECT a.*, COALESCE(dp.name,'Bo''limsiz') dept FROM avans a JOIN workers w ON w.id=a.worker_id "
             "LEFT JOIN departments dp ON dp.id=w.department_id "
             "WHERE a.deleted=0 AND a.status='pending' AND a.month=? ORDER BY a.id", (m,))
    rows = [a for a in rows if not d or a["dept"] == d]
    for a in rows:
        approve_avans(a)
    flash(f"{len(rows)} ta avans tasdiqlandi — jami {money(sum(a['amount'] + a['dorm_req'] for a in rows))} so'm.",
          "success")
    return back("avans_page", m=m)


@app.route("/avans/<int:aid>/edit", methods=["POST"])
def avans_edit(aid):
    a = q1("SELECT * FROM avans WHERE id=? AND deleted=0", (aid,))
    admin = g.user["role"] == "admin"
    if not a or not (admin or (a["status"] == "pending" and can_delete(a))):
        flash("Tasdiqlangan avansni o'zgartirib bo'lmaydi.", "error")
        return back("avans_page")
    amount = parse_amount(request.form.get("amount")) or 0
    dorm = parse_amount(request.form.get("dorm_req")) or 0 if a["status"] == "pending" else a["dorm_req"]
    if amount <= 0 and dorm <= 0:
        flash("Summani kiriting.", "error")
        return back("avans_page", m=a["month"])
    month, d = a["month"], a["date"]
    if admin:                             # Admin oy va sanani ham o'zgartira oladi
        if valid_month(request.form.get("month")):
            month = request.form["month"]
        if request.form.get("date"):
            d = parse_date(request.form.get("date"))
    note = request.form.get("note", "").strip()
    ex("UPDATE avans SET amount=?, dorm_req=?, note=?, month=?, date=? WHERE id=?",
       (amount, dorm, note, month, d, aid))
    if month != a["month"]:
        ex("UPDATE dorm_payments SET avans_month=? WHERE avans_id=?", (month, aid))
    w = get_worker(a["worker_id"])
    extra = ""
    if a["status"] == "approved" and admin and request.form.get("dorm_req") is not None:
        # Tasdiqlangan avans: shu avansdan ushlangan yotoqxona pulini yangilash
        new_dorm = parse_amount(request.form.get("dorm_req")) or 0
        linked = q1("SELECT COALESCE(SUM(amount),0) s FROM dorm_payments WHERE deleted=0 AND avans_id=?", (aid,))["s"]
        if new_dorm != linked:
            ex("UPDATE dorm_payments SET deleted=1 WHERE avans_id=?", (aid,))
            if new_dorm > 0:
                extra = f"; yotoqxona {money(linked)} → {money(new_dorm)} ({add_dorm_payment(w['id'], month, new_dorm, 'avans', d, note, avans_id=aid, avans_month=month)})"
            else:
                extra = f"; yotoqxona {money(linked)} → 0"
    audit("Avans o'zgartirildi", f"{w['name']}: {money(a['amount'])} ({month_label(a['month'])}, {disp_date(a['date'])}) → "
                                 f"{money(amount)} ({month_label(month)}, {disp_date(d)}){extra}")
    flash("O'zgartirildi" + extra + ".", "success")
    return back("avans_page", m=month)


@app.route("/avans/<int:aid>/delete", methods=["POST"])
def avans_delete(aid):
    a = q1("SELECT * FROM avans WHERE id=?", (aid,))
    if not can_delete(a):
        flash("Bu yozuvni o'chirishga ruxsat yo'q (tasdiqlangan).", "error")
        return back("avans_page")
    ex("UPDATE avans SET deleted=1 WHERE id=?", (aid,))
    ex("UPDATE dorm_payments SET deleted=1 WHERE avans_id=?", (aid,))
    w = get_worker(a["worker_id"])
    audit("Avans o'chirildi", f"{w['name']}: {money(a['amount'])} ({month_label(a['month'])})")
    flash("Avans (va unga bog'langan yotoqxona ushlanmasi) o'chirildi.", "success")
    return back("avans_page", m=a["month"])


# ---------------------------------------------------------------- kassa
@app.route("/kassa")
def kassa_page():
    rows, balance = kassa_ledger()
    m = request.args.get("m", "")
    shown = [r for r in rows if not valid_month(m) or r["date"][:7] == m]
    k = sum(r["amount"] for r in shown if r["kind"] == "kirim")
    c = sum(r["amount"] for r in shown if r["kind"] == "chiqim")
    months = sorted({r["date"][:7] for r in rows}, reverse=True)
    cats = {}
    for r in shown:
        if r["kind"] == "chiqim":
            cats[r["category"] or "Boshqa"] = cats.get(r["category"] or "Boshqa", 0) + r["amount"]
    # oylikka bog'langan yozuvlar: «Oylik: Ali aka · Oktyabr 2026»
    sal = {}
    for a in q("SELECT a.kassa_id, a.month, s.name FROM salary_alloc a JOIN staff s ON s.id=a.staff_id ORDER BY a.month"):
        sal.setdefault(a["kassa_id"], {"name": a["name"], "months": []})["months"].append(month_label(a["month"]))
    return render_template("kassa.html", rows=list(reversed(shown)), balance=balance, m=m, k=k, c=c,
                           months=months, cats=sorted(cats.items(), key=lambda x: -x[1]),
                           chiqim_cats=CHIQIM_CATS, kirim_cats=KIRIM_CATS, sal=sal,
                           staff=[dict(s) | {"salary": rate_for(staff_rates(s["id"]), cur_month())}
                                  for s in staff_all(active_only=True)],
                           prev_month=month_add(cur_month(), -1))


@app.route("/kassa/add", methods=["POST"])
def kassa_add():
    kind = request.form.get("kind")
    amount = parse_amount(request.form.get("amount"))
    note = request.form.get("note", "").strip()
    cat = request.form.get("category") or "Boshqa"
    # «Ish haqi» chiqimida xodim tanlangan bo'lsa — oylikka bog'lanadi
    staff = None
    if kind == "chiqim" and cat == SALARY_CAT and request.form.get("staff_id"):
        staff = q1("SELECT * FROM staff WHERE id=?", (request.form.get("staff_id"),))
        sm = request.form.get("salary_month")
        try:
            n = max(1, min(12, int(request.form.get("n") or 1)))
        except ValueError:
            n = 1
        if not staff or not valid_month(sm):
            flash("Xodim va qaysi oy uchunligini tanlang.", "error")
            return back("kassa_page")
        months = [month_add(sm, i) for i in range(n)]
        period = month_label(months[0]) + (f" — {month_label(months[-1])}" if n > 1 else "")
        note = f"{staff['name']} — {period} oyligi" + (f" · {note}" if note else "")
    if kind not in ("kirim", "chiqim") or not amount or not note:
        flash("Summa va izohni kiriting.", "error")
        return back("kassa_page")
    kid = ex("INSERT INTO kassa(date,kind,amount,category,note,user_id,author,source,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
             (parse_date(request.form.get("date")), kind, amount, cat, note, g.user["id"], author_name(), "manual",
              now_str()))
    if staff:
        link_salary(kid, staff["id"], months, amount)
        audit("Oylik berildi", f"{staff['name']}: {money(amount)} ({period}) — kassadan")
        flash(f"{staff['name']}ga {money(amount)} so'm oylik yozildi ({period}) — «Oyliklar» jadvalida ham ko'rinadi.",
              "success")
        return back("kassa_page")
    audit("Kassa " + kind, f"{money(amount)} — {cat}: {note}")
    flash(f"Kassaga {kind} yozildi: {money(amount)} so'm.", "success")
    return back("kassa_page")


@app.route("/kassa/<int:kid>/delete", methods=["POST"])
def kassa_delete(kid):
    r = q1("SELECT * FROM kassa WHERE id=?", (kid,))
    if not can_delete(r):
        flash("Bu yozuvni o'chirishga ruxsat yo'q.", "error")
        return back("kassa_page")
    ex("UPDATE kassa SET deleted=1 WHERE id=?", (kid,))
    audit("Kassa yozuvi o'chirildi", f"{r['kind']} {money(r['amount'])} — {r['note']}")
    flash("Yozuv o'chirildi.", "success")
    return back("kassa_page")


# ---------------------------------------------------------------- yotoqxona xodimlari oyligi
SALARY_CAT = "Ish haqi"
SAL_WORDS = ("oylik", "oylig", "иш ҳақ", "иш хақ", "иш хаки", "иш ҳаки", "ish haq", "ish xaq")
MONTH_STEMS = {1: ("yanvar", "январ"), 2: ("fevral", "феврал"), 3: ("mart", "март"), 4: ("aprel", "апрел"),
               5: ("may", "май", "мая"), 6: ("iyun", "июн"), 7: ("iyul", "июл"), 8: ("avgust", "август"),
               9: ("sentyabr", "sentabr", "сентябр"), 10: ("oktyabr", "октябр"), 11: ("noyabr", "noytabr", "ноябр"),
               12: ("dekabr", "декабр")}
# kassa izohlaridan topilgan xodimlar (mahalliy staff_hints_local.py faylidan o'qiladi, git'ga kirmaydi)
try:
    from staff_hints_local import STAFF_HINTS
except ImportError:
    STAFF_HINTS = []


def hint_taken(aliases):
    """Taklif qilingan xodim allaqachon bormi (ismi o'zgartirilgan bo'lsa ham — kalit so'zlar bo'yicha)."""
    keys = [a.strip().lower() for a in aliases.split(",") if a.strip()]
    for s in staff_all():
        text = f"{s['name']} {s['aliases'] or ''}".lower()
        if any(k in text for k in keys):
            return True
    return False


def staff_all(active_only=False):
    return q("SELECT * FROM staff " + ("WHERE active=1 " if active_only else "") + "ORDER BY active DESC, id")


def staff_rates(sid):
    return q("SELECT * FROM staff_rates WHERE staff_id=? ORDER BY from_month", (sid,))


def rate_for(rates, m):
    r = [x["salary"] for x in rates if x["from_month"] <= m]
    return r[-1] if r else 0


def staff_paid(sid):
    """{oy: berilgan summa} — faqat o'chirilmagan kassa yozuvlari."""
    out = {}
    for a in q("SELECT a.month, a.amount FROM salary_alloc a JOIN kassa k ON k.id=a.kassa_id "
               "WHERE k.deleted=0 AND a.staff_id=?", (sid,)):
        out[a["month"]] = out.get(a["month"], 0) + a["amount"]
    return out


def staff_board(year):
    """Har bir xodim × 12 oy: kerak, berildi, holat; umumiy balans."""
    now = cur_month()
    out = []
    for s in staff_all():
        rates = staff_rates(s["id"])
        paid = staff_paid(s["id"])
        cells = []
        for i in range(1, 13):
            mm = f"{year}-{i:02d}"
            due = rate_for(rates, mm) if mm >= s["start_month"] else 0
            p = paid.get(mm, 0)
            if mm < s["start_month"] and not p:
                st = "none"
            elif mm >= now and not (due and p >= due):
                # joriy va keyingi oylar hali tugamagan — qarz emas
                st = "advance" if p else ("current" if mm == now else "future")
            elif due and p >= due:
                st = "over" if p > due else "paid"
            elif p:
                st = "partial"
            else:
                st = "unpaid" if due else "none"
            cells.append({"m": mm, "due": due, "paid": p, "st": st, "left": max(0, due - p)})
        last = month_add(now, -1)              # qarz faqat tugagan oylar bo'yicha
        due_all = sum(rate_for(rates, mm) for mm in months_range(s["start_month"], last)) if s["start_month"] <= last else 0
        paid_all = sum(v for k_, v in paid.items() if k_ >= s["start_month"])
        out.append({"s": s, "rates": rates, "cells": cells, "salary": rate_for(rates, now) or (rates[-1]["salary"] if rates else 0),
                    "balance": paid_all - due_all, "year_paid": sum(c["paid"] for c in cells),
                    "unpaid_months": [month_label(c["m"]) for c in cells if c["st"] in ("unpaid", "partial")]})
    return out


def staff_month(m):
    """Hisobot uchun: shu oy har bir faol xodimga qancha kerak va qancha berildi."""
    rows = []
    for s in staff_all(active_only=True):
        if m < s["start_month"]:
            continue
        due = rate_for(staff_rates(s["id"]), m)
        p = staff_paid(s["id"]).get(m, 0)
        rows.append({"name": s["name"], "position": s["position"], "due": due, "paid": p,
                     "st": "paid" if due and p >= due else ("partial" if p else "unpaid")})
    return rows


def find_months(note, d):
    """Izohdagi oy nomlarini topib, YYYY-MM ro'yxatini qaytaradi (yil to'lov sanasidan aniqlanadi)."""
    t = (note or "").lower().replace("ʻ", "'").replace("’", "'")
    found = []
    for i, stems in MONTH_STEMS.items():
        for st in stems:
            rx = r"(?<![a-zа-яёқғҳў'])" + re.escape(st) + (r"(?![a-zа-яёқғҳў])" if st in ("may", "май") else "")
            mt = re.search(rx, t)
            if mt:
                found.append((mt.start(), i))
                break
    pd = datetime.strptime(d[:10], "%Y-%m-%d")
    out = []
    for _, i in sorted(found):
        y = pd.year - 1 if i > pd.month + 1 else pd.year
        mm = f"{y}-{i:02d}"
        if mm not in out:
            out.append(mm)
    return out


def suggest_link(row, staff):
    t = (row["note"] or "").lower()
    hit = [s for s in staff if any(a.strip() and a.strip().lower() in t + " " for a in (s["aliases"] or s["name"]).split(","))]
    sal = any(w in t for w in SAL_WORDS)
    months = find_months(row["note"], row["date"])
    sid = hit[0]["id"] if len(hit) == 1 else None
    guess = False
    if sid and not months:
        months, guess = [month_add(row["date"][:7], -1)], True
    sure = bool(sid and sal and months and not guess)
    if sure and len(months) > 1:
        # bir necha oy: summa oyliklar yig'indisiga aynan teng bo'lsagina ishonamiz
        rates = staff_rates(sid)
        sure = all(rate_for(rates, mm) for mm in months) and sum(rate_for(rates, mm) for mm in months) == row["amount"]
    return {"sid": sid, "months": months, "sure": sure, "guess": guess, "sal": sal}


def unlinked_salary_rows():
    rows = q("SELECT * FROM kassa k WHERE deleted=0 AND kind='chiqim' AND category=? AND salary_skip=0 "
             "AND NOT EXISTS (SELECT 1 FROM salary_alloc a WHERE a.kassa_id=k.id) ORDER BY date DESC, id DESC",
             (SALARY_CAT,))
    staff = staff_all()
    return [dict(r) | {"sg": suggest_link(r, staff)} for r in rows]


def link_salary(kid, sid, months, amount):
    """Kassa yozuvini xodimning bir yoki bir necha oyiga teng bo'lib bog'laydi."""
    ex("DELETE FROM salary_alloc WHERE kassa_id=?", (kid,))
    part, rest = divmod(amount, len(months))
    for i, mm in enumerate(months):
        ex("INSERT INTO salary_alloc(kassa_id,staff_id,month,amount) VALUES(?,?,?,?)",
           (kid, sid, mm, part + (rest if i == len(months) - 1 else 0)))


def parse_months_text(text):
    out = []
    for p in re.split(r"[,\s;]+", text or ""):
        if valid_month(p) and p not in out:
            out.append(p)
    return out


@app.route("/oyliklar")
def salary_page():
    if g.user["role"] == "bolim":
        return redirect(url_for("avans_page"))
    try:
        year = int(request.args.get("y") or date.today().year)
    except ValueError:
        year = date.today().year
    board = staff_board(year)
    m = cur_month()
    pm = month_add(m, -1)                       # tugagan oxirgi oy
    pays = q("SELECT k.*, GROUP_CONCAT(a.month) months, s.name sname FROM kassa k JOIN salary_alloc a ON a.kassa_id=k.id "
             "JOIN staff s ON s.id=a.staff_id WHERE k.deleted=0 GROUP BY k.id ORDER BY k.date DESC, k.id DESC LIMIT 400")
    pboard = board if year == int(pm[:4]) else staff_board(int(pm[:4]))
    this_due = sum(b["cells"][int(pm[5:]) - 1]["due"] for b in pboard if b["s"]["active"])
    this_paid = sum(b["cells"][int(pm[5:]) - 1]["paid"] for b in pboard if b["s"]["active"])
    unl = unlinked_salary_rows() if (g.user["role"] == "admin" or (g.user["role"] == "yotoq" and g.user["can_edit"])) else []
    have = {s["name"].lower() for s in staff_all()}
    hints = []
    if g.user["role"] == "admin" or (g.user["role"] == "yotoq" and g.user["can_edit"]):
        rows = q("SELECT note, date FROM kassa WHERE deleted=0 AND kind='chiqim' AND category=?", (SALARY_CAT,))
        for idx, (name, pos, sal, al) in enumerate(STAFF_HINTS):
            if name.lower() in have or hint_taken(al):
                continue
            found = [mm for r in rows if any(a.strip() and a.strip() in (r["note"] or "").lower() for a in al.split(","))
                     and any(w in (r["note"] or "").lower() for w in SAL_WORDS) for mm in find_months(r["note"], r["date"])]
            start = max(min(found), f"{date.today().year}-01") if found else f"{date.today().year}-01"
            hints.append((idx, name, pos, sal, al, start))
    return render_template("salaries.html", board=board, year=year, m=m, pm=pm, pays=pays, unl=unl, hints=hints,
                           this_due=this_due, this_paid=this_paid,
                           debt=sum(-b["balance"] for b in board if b["balance"] < 0 and b["s"]["active"]),
                           staff=staff_all(active_only=True))


@app.route("/oylik/ber", methods=["POST"])
def salary_pay():
    if not can_write() or g.user["role"] == "bolim":
        flash("Ruxsat yo'q.", "error")
        return back("salary_page")
    s = q1("SELECT * FROM staff WHERE id=?", (request.form.get("staff_id") or 0,))
    m = request.form.get("month")
    amount = parse_amount(request.form.get("amount"))
    try:
        n = max(1, min(12, int(request.form.get("n") or 1)))
    except ValueError:
        n = 1
    if not s or not valid_month(m) or not amount:
        flash("Xodim, oy va summani kiriting.", "error")
        return back("salary_page")
    months = [month_add(m, i) for i in range(n)]
    period = month_label(months[0]) + (f" — {month_label(months[-1])}" if n > 1 else "")
    extra = request.form.get("note", "").strip()
    note = f"{s['name']} — {period} oyligi" + (f" · {extra}" if extra else "")
    kid = ex("INSERT INTO kassa(date,kind,amount,category,note,user_id,author,source,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
             (parse_date(request.form.get("date")), "chiqim", amount, SALARY_CAT, note, g.user["id"], author_name(),
              "manual", now_str()))
    link_salary(kid, s["id"], months, amount)
    audit("Oylik berildi", f"{s['name']}: {money(amount)} ({period})")
    flash(f"{s['name']}ga {money(amount)} so'm oylik berildi ({period}) — kassaga chiqim yozildi.", "success")
    return back("salary_page")


@app.route("/xodim/save", methods=["POST"])
@manager_required
def staff_save():
    name = norm_name(request.form.get("name"))
    start = request.form.get("start_month")
    sid = request.form.get("id")
    if not name or not valid_month(start):
        flash("Ism va boshlangan oyni kiriting.", "error")
        return back("salary_page")
    fields = (name, request.form.get("position", "").strip(), start,
              request.form.get("aliases", "").strip() or name.lower(), request.form.get("note", "").strip())
    if sid:
        ex("UPDATE staff SET name=?, position=?, start_month=?, aliases=?, note=? WHERE id=?", fields + (sid,))
        audit("Xodim tahrirlandi", name)
    else:
        salary = parse_amount(request.form.get("salary")) or 0
        sid = ex("INSERT INTO staff(name,position,start_month,aliases,note,created_at) VALUES(?,?,?,?,?,?)",
                 fields + (now_str(),))
        ex("INSERT INTO staff_rates(staff_id,from_month,salary) VALUES(?,?,?)", (sid, start, salary))
        audit("Xodim qo'shildi", f"{name}, oylik {money(salary)}")
    flash("Saqlandi.", "success")
    return back("salary_page")


@app.route("/xodim/tavsiya", methods=["POST"])
@manager_required
def staff_seed():
    added = []
    for i, (name, pos, sal, al) in enumerate(STAFF_HINTS):
        if request.form.get(f"use_{i}") != "1" or q1("SELECT 1 FROM staff WHERE lower(name)=?", (name.lower(),)) \
                or hint_taken(al):
            continue
        start = request.form.get(f"start_{i}") if valid_month(request.form.get(f"start_{i}")) else cur_month()
        amount = parse_amount(request.form.get(f"salary_{i}")) or sal
        sid = ex("INSERT INTO staff(name,position,start_month,aliases,created_at) VALUES(?,?,?,?,?)",
                 (norm_name(request.form.get(f"name_{i}")) or name, request.form.get(f"pos_{i}", pos).strip(), start,
                  al, now_str()))
        ex("INSERT INTO staff_rates(staff_id,from_month,salary) VALUES(?,?,?)", (sid, start, amount))
        added.append(name)
    if added:
        audit("Xodimlar qo'shildi", ", ".join(added))
        flash(f"{len(added)} ta xodim qo'shildi: {', '.join(added)}.", "success")
    return back("salary_page")


@app.route("/xodim/<int:sid>/rate", methods=["POST"])
@manager_required
def staff_rate(sid):
    m = request.form.get("from_month")
    amount = parse_amount(request.form.get("salary"))
    if not valid_month(m) or amount is None:
        flash("Oy va oylik summasini kiriting.", "error")
        return back("salary_page")
    ex("DELETE FROM staff_rates WHERE staff_id=? AND from_month=?", (sid, m))
    ex("INSERT INTO staff_rates(staff_id,from_month,salary) VALUES(?,?,?)", (sid, m, amount))
    s = q1("SELECT name FROM staff WHERE id=?", (sid,))
    audit("Oylik miqdori o'zgardi", f"{s['name']}: {month_label(m)} dan {money(amount)}")
    flash(f"{s['name']}: {month_label(m)} dan oylik {money(amount)} so'm.", "success")
    return back("salary_page")


@app.route("/xodim/rate/<int:rid>/delete", methods=["POST"])
@manager_required
def staff_rate_delete(rid):
    r = q1("SELECT * FROM staff_rates WHERE id=?", (rid,))
    if r and q1("SELECT COUNT(*) c FROM staff_rates WHERE staff_id=?", (r["staff_id"],))["c"] > 1:
        ex("DELETE FROM staff_rates WHERE id=?", (rid,))
        flash("O'chirildi.", "success")
    else:
        flash("Kamida bitta oylik miqdori qolishi kerak.", "error")
    return back("salary_page")


@app.route("/xodim/<int:sid>/toggle", methods=["POST"])
@manager_required
def staff_toggle(sid):
    ex("UPDATE staff SET active=1-active WHERE id=?", (sid,))
    s = q1("SELECT * FROM staff WHERE id=?", (sid,))
    audit("Xodim " + ("qaytarildi" if s["active"] else "ishdan bo'shadi"), s["name"])
    flash("Saqlandi.", "success")
    return back("salary_page")


@app.route("/oylik/bogla", methods=["POST"])
@manager_required
def salary_link():
    k = q1("SELECT * FROM kassa WHERE id=? AND deleted=0", (request.form.get("kassa_id") or 0,))
    s = q1("SELECT * FROM staff WHERE id=?", (request.form.get("staff_id") or 0,))
    months = parse_months_text(request.form.get("months"))
    if not k or not s or not months:
        flash("Xodimni va oy(lar)ni tanlang (masalan: 2026-10, 2026-11).", "error")
        return back("salary_page")
    link_salary(k["id"], s["id"], months, k["amount"])
    audit("Oylik bog'landi", f"{k['note']} → {s['name']}: {', '.join(month_label(x) for x in months)}")
    flash(f"Bog'landi: {s['name']} — {', '.join(month_label(x) for x in months)}.", "success")
    return back("salary_page")


@app.route("/oylik/bogla-hammasi", methods=["POST"])
@manager_required
def salary_link_all():
    n = 0
    for r in unlinked_salary_rows():
        if r["sg"]["sure"]:
            link_salary(r["id"], r["sg"]["sid"], r["sg"]["months"], r["amount"])
            n += 1
    audit("Oyliklar avtomatik bog'landi", f"{n} ta yozuv")
    flash(f"{n} ta kassa yozuvi xodimlar oyligiga bog'landi.", "success")
    return back("salary_page")


@app.route("/oylik/hammasi-emas", methods=["POST"])
@manager_required
def salary_skip_all():
    rows = unlinked_salary_rows()
    for r in rows:
        ex("UPDATE kassa SET salary_skip=1 WHERE id=?", (r["id"],))
    audit("Bog'lanmagan «Ish haqi» yozuvlari yopildi", f"{len(rows)} ta (kassada qoldi)")
    flash(f"{len(rows)} ta yozuv «oylik emas» deb belgilandi — kassada qoladi.", "success")
    return back("salary_page")


@app.route("/oylik/<int:kid>/emas", methods=["POST"])
@manager_required
def salary_skip(kid):
    ex("UPDATE kassa SET salary_skip=1 WHERE id=?", (kid,))
    flash("Belgilandi: bu yozuv xodim oyligi emas.", "success")
    return back("salary_page")


@app.route("/oylik/<int:kid>/ajrat", methods=["POST"])
@manager_required
def salary_unlink(kid):
    ex("DELETE FROM salary_alloc WHERE kassa_id=?", (kid,))
    ex("UPDATE kassa SET salary_skip=0 WHERE id=?", (kid,))
    flash("Bog'lanish olib tashlandi — yozuv «bog'lanmaganlar» ro'yxatiga qaytdi.", "success")
    return back("salary_page")


# ---------------------------------------------------------------- ishchilar
@app.route("/ishchilar")
def workers_page():
    m = cur_month()
    rows, _ = month_status(m)
    dorm = {r["wid"]: r for r in rows}
    av = {r["worker_id"]: r["s"] for r in q("SELECT worker_id, SUM(amount) s FROM avans WHERE deleted=0 AND status='approved' AND month=? "
                                            "GROUP BY worker_id", (m,))}
    archived = request.args.get("arxiv") == "1"
    ws = [w for w in workers(active_only=False) if bool(w["active"]) != archived]
    return render_template("workers.html", ws=ws, dorm=dorm, av=av, depts=departments(), m=m, archived=archived)


@app.route("/ishchi/save", methods=["POST"])
def worker_save():
    name = norm_name(request.form.get("name"))
    if not name:
        flash("Ismni kiriting.", "error")
        return back("workers_page")
    did = dept_id(request.form.get("dept")) if request.form.get("dept") else None
    phone = request.form.get("phone", "").strip()
    note = request.form.get("note", "").strip()
    wid = request.form.get("id")
    other = find_worker(name)
    if other and str(other["id"]) != str(wid or ""):
        flash(f"«{name}» nomli ishchi allaqachon bor.", "error")
        return back("workers_page")
    if wid:
        old = get_worker(wid)
        if g.user["role"] != "admin":
            did = old["department_id"]          # bo'limni faqat Admin o'zgartiradi
        ex("UPDATE workers SET name=?, department_id=?, phone=?, note=? WHERE id=?", (name, did, phone, note, wid))
        audit("Ishchi tahrirlandi", f"{old['name']} → {name}" if old["name"] != name else name)
        if did != old["department_id"]:
            new = q1("SELECT name FROM departments WHERE id=?", (did,)) if did else None
            audit("Bo'limga o'tkazildi", f"{name}: {old['dept'] or '—'} → {new['name'] if new else '—'}")
    else:
        wid = ex("INSERT INTO workers(name,department_id,phone,note,created_at) VALUES(?,?,?,?,?)",
                 (name, did, phone, note, now_str()))
        audit("Yangi ishchi", name)
    flash("Saqlandi.", "success")
    return back("worker_page", wid=wid)


@app.route("/ishchi/<int:wid>")
def worker_page(wid):
    w = get_worker(wid)
    if not w:
        abort(404)
    m = cur_month()
    res = q("SELECT r.*, rm.section, rm.number room_no FROM residents r JOIN rooms rm ON rm.id=r.room_id "
            "WHERE r.worker_id=? ORDER BY r.start_month DESC", (wid,))
    pays = q("SELECT * FROM dorm_payments WHERE worker_id=? AND deleted=0 ORDER BY month DESC, date DESC", (wid,))
    avs = q("SELECT * FROM avans WHERE worker_id=? AND deleted=0 AND status='approved' ORDER BY month DESC, date DESC", (wid,))
    ledger = []
    exs = worker_exemptions(wid)
    if res:
        first = min(r["start_month"] for r in res)
        last = max([m] + [p["month"] for p in pays])
        for mm in reversed(months_range(first, last)):
            paid = sum(p["amount"] for p in pays if p["month"] == mm)
            ledger.append({"m": mm, "due": month_due(res, exs, mm), "paid": paid, "exempt": bool(is_exempt(exs, mm))})
    return render_template("worker.html", w=w, res=res, pays=pays, avs=avs, ledger=ledger, exs=exs,
                           exempt_now=is_exempt(exs, m),
                           balance=worker_balance(wid, m), cur=active_resident(wid, m), m=m,
                           depts=departments(), rooms=q("SELECT * FROM rooms ORDER BY section, number"),
                           others=[x for x in workers() if x["id"] != wid])


@app.route("/ishchi/<int:wid>/arxiv", methods=["POST"])
@admin_required
def worker_archive(wid):
    w = get_worker(wid)
    ex("UPDATE workers SET active=? WHERE id=?", (0 if w["active"] else 1, wid))
    audit("Ishchi arxivlandi" if w["active"] else "Ishchi qaytarildi", w["name"])
    flash("Saqlandi.", "success")
    return redirect(url_for("worker_page", wid=wid))


@app.route("/ishchi/<int:wid>/merge", methods=["POST"])
@admin_required
def worker_merge(wid):
    src, dst = get_worker(wid), get_worker(request.form.get("target"))
    if not src or not dst or src["id"] == dst["id"]:
        flash("Birlashtirish uchun boshqa ishchini tanlang.", "error")
        return redirect(url_for("worker_page", wid=wid))
    for t in ("residents", "avans", "dorm_payments", "exemptions"):
        ex(f"UPDATE {t} SET worker_id=? WHERE worker_id=?", (dst["id"], src["id"]))
    if not dst["department_id"] and src["department_id"]:
        ex("UPDATE workers SET department_id=? WHERE id=?", (src["department_id"], dst["id"]))
    ex("UPDATE workers SET active=0, note=? WHERE id=?",
       (f"{dst['name']} bilan birlashtirildi", src["id"]))
    audit("Ishchilar birlashtirildi", f"{src['name']} → {dst['name']}")
    flash(f"«{src['name']}» yozuvlari «{dst['name']}» ga o'tkazildi.", "success")
    return redirect(url_for("worker_page", wid=dst["id"]))


# ---------------------------------------------------------------- sozlamalar
@app.route("/sozlamalar")
def settings_page():
    users = q("SELECT u.*, d.name dept FROM users u LEFT JOIN departments d ON d.id=u.department_id "
              "ORDER BY u.role, u.username") if g.user["role"] == "admin" else []
    log = q("SELECT * FROM audit ORDER BY id DESC LIMIT 150") if g.user["role"] == "admin" else []
    backups = sorted(os.listdir(BACKUP_DIR), reverse=True)[:10] if g.user["role"] == "admin" else []
    xbackups = excel_backups() if g.user["role"] == "admin" else []
    return render_template("settings.html", users=users, log=log, depts=departments(), backups=backups,
                           xbackups=xbackups, xdir=EXCEL_BACKUP_DIR, keep_days=KEEP_DAYS)


@app.route("/user/add", methods=["POST"])
@admin_required
def user_add():
    username = request.form.get("username", "").strip().lower()
    pw = request.form.get("password", "")
    role = request.form.get("role") if request.form.get("role") in ROLES else "vakil"
    dept = q1("SELECT * FROM departments WHERE id=?", (request.form.get("department_id") or 0,))
    if not re.fullmatch(r"[a-z0-9_.]{3,30}", username) or len(pw) < 4:
        flash("Login: kamida 3 ta lotin harf/raqam; parol: kamida 4 belgi.", "error")
    elif q1("SELECT 1 FROM users WHERE username=?", (username,)):
        flash("Bu login band.", "error")
    elif role == "bolim" and not dept:
        flash("Bo'lim avanschisi uchun bo'limni tanlang.", "error")
    else:
        ex("INSERT INTO users(username,full_name,password_hash,role,department_id,can_edit,created_at) "
           "VALUES(?,?,?,?,?,?,?)",
           (username, request.form.get("full_name", "").strip() or username, generate_password_hash(pw), role,
            dept["id"] if role == "bolim" else None, 1 if request.form.get("can_edit") == "1" else 0, now_str()))
        audit("Foydalanuvchi qo'shildi", f"{username} ({ROLES[role]}{', ' + dept['name'] if role == 'bolim' else ''})")
        flash("Foydalanuvchi qo'shildi.", "success")
    return redirect(url_for("settings_page"))


@app.route("/user/<int:uid>/reset", methods=["POST"])
@admin_required
def user_reset(uid):
    pw = request.form.get("password", "")
    if len(pw) < 4:
        flash("Parol kamida 4 belgi bo'lsin.", "error")
    else:
        ex("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(pw), uid))
        audit("Parol yangilandi", str(uid))
        flash("Parol yangilandi.", "success")
    return redirect(url_for("settings_page"))


@app.route("/user/<int:uid>/toggle", methods=["POST"])
@admin_required
def user_toggle(uid):
    if uid == g.user["id"]:
        flash("O'zingizni o'chira olmaysiz.", "error")
    else:
        ex("UPDATE users SET active=1-active WHERE id=?", (uid,))
        flash("Saqlandi.", "success")
    return redirect(url_for("settings_page"))


@app.route("/parol", methods=["POST"])
def password_change():
    if not check_password_hash(g.user["password_hash"], request.form.get("old", "")):
        flash("Eski parol noto'g'ri.", "error")
    elif len(request.form.get("new", "")) < 4 or request.form.get("new") != request.form.get("new2"):
        flash("Yangi parol kamida 4 belgi va ikkalasi bir xil bo'lsin.", "error")
    else:
        ex("UPDATE users SET password_hash=? WHERE id=?", (generate_password_hash(request.form["new"]), g.user["id"]))
        flash("Parolingiz yangilandi.", "success")
    return redirect(url_for("settings_page"))


@app.route("/sozlamalar/limit", methods=["POST"])
@admin_required
def limit_save():
    v = parse_amount(request.form.get("limit"))
    if v is None:
        flash("Umumiy limitni kiriting (0 — limit yo'q).", "error")
        return redirect(url_for("settings_page"))
    changes = []
    old = avans_limit()
    if v != old:
        ex("INSERT INTO settings(key,value) VALUES('avans_limit',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
           (str(v),))
        changes.append(f"Umumiy: {money(old)} → {money(v)}")
    for d in q("SELECT * FROM departments"):
        raw = request.form.get(f"dl_{d['id']}")
        if raw is None:
            continue
        new = parse_amount(raw) if raw.strip() else None     # bo'sh — umumiy limit amal qiladi
        if new != d["avans_limit"]:
            ex("UPDATE departments SET avans_limit=? WHERE id=?", (new, d["id"]))
            show = lambda x: "umumiy" if x is None else money(x)
            changes.append(f"{d['name']}: {show(d['avans_limit'])} → {show(new)}")
    if changes:
        audit("Avans limiti o'zgardi", "; ".join(changes))
        flash("Avans limitlari saqlandi: " + "; ".join(changes), "success")
    else:
        flash("O'zgarish yo'q.", "success")
    return redirect(url_for("settings_page"))


@app.route("/dept/add", methods=["POST"])
@admin_required
def dept_add():
    name = norm_name(request.form.get("name"))
    if name:
        dept_id(name)
        flash("Bo'lim qo'shildi.", "success")
    return redirect(url_for("settings_page"))


@app.route("/backup")
@admin_required
def backup_download():
    tmp = os.path.join(BACKUP_DIR, "_download.db")
    src = connect()
    dst = sqlite3.connect(tmp)
    src.backup(dst)
    dst.close()
    src.close()
    return send_file(tmp, as_attachment=True, download_name=f"yotoqxona_{today_str()}.db")


# ---------------------------------------------------------------- Excel
def _xl():
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    thin = Side(style="thin", color="B8C0CC")
    return Workbook, {"head": Font(bold=True, color="FFFFFF"), "bold": Font(bold=True),
                      "title": Font(bold=True, size=14),
                      "fill": PatternFill("solid", fgColor="4F46E5"),
                      "total": PatternFill("solid", fgColor="EEF2FF"),
                      "border": Border(left=thin, right=thin, top=thin, bottom=thin),
                      "center": Alignment(horizontal="center", vertical="center")}


def _table(ws, title, headers, rows, widths, money_cols=(), total=None, start=1):
    _, st = _xl()
    ws.cell(start, 1, title).font = st["title"]
    r0 = start + 1
    for i, h in enumerate(headers, 1):
        c = ws.cell(r0, i, h)
        c.font, c.fill, c.alignment, c.border = st["head"], st["fill"], st["center"], st["border"]
    for ri, row in enumerate(rows, r0 + 1):
        for ci, v in enumerate(row, 1):
            c = ws.cell(ri, ci, v)
            c.border = st["border"]
            if ci in money_cols and isinstance(v, (int, float)):
                c.number_format = "#,##0"
    end = r0 + len(rows)
    if total:
        end += 1
        for ci, v in enumerate(total, 1):
            c = ws.cell(end, ci, v)
            c.font, c.fill, c.border = st["bold"], st["total"], st["border"]
            if ci in money_cols and isinstance(v, (int, float)):
                c.number_format = "#,##0"
    for i, wdt in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = wdt
    return end


def _send(wb, name):
    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=name,
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _sheet_name(s, used):
    s = re.sub(r"[\[\]\*\?/\\:]", "", s)[:31].strip("'") or "List"
    base, i = s, 2
    while s in used:
        s = f"{base[:28]} {i}"
        i += 1
    used.add(s)
    return s


@app.route("/avans/excel")
def avans_excel():
    m = month_arg()
    d = request.args.get("d", "")
    groups = [x for x in avans_groups(m) if not d or x["name"] == d]
    for x in groups:                      # Excelga faqat tasdiqlanganlar
        x["rows"] = [s for s in x["rows"] if s["jami"] > 0]
    groups = [x for x in groups if x["rows"]]
    Workbook, _ = _xl()
    wb = Workbook()
    ws = wb.active
    ws.title = "UMUMIY"
    used = {"UMUMIY"}
    _table(ws, f"Umumiy — {month_label(m)}", ["Bo'lim", "Ishchilar", "Jami avans", "Yotoqxona", "Jami"],
           [[x["name"], len(x["rows"]), x["avans"], x["dorm"], x["jami"]] for x in groups],
           [24, 12, 16, 16, 16], money_cols=(3, 4, 5),
           total=["JAMI:", sum(len(x["rows"]) for x in groups), sum(x["avans"] for x in groups),
                  sum(x["dorm"] for x in groups), sum(x["jami"] for x in groups)])
    for x in groups:
        sh = wb.create_sheet(_sheet_name(f"{x['name']} Jami", used))
        _table(sh, f"{x['name']} — {month_label(m)} — JAMI",
               ["#", "Ishchi", "Jami avans", "Yotoqxona", "Jami", "Avanslar (sana bo'yicha)", "Kim yozdi", "Oxirgi sana", "Imzo"],
               [[i, s["name"], s["avans"] or None, s["dorm"] or None, s["jami"],
                 "; ".join(f"{k}) {disp_date(it['date'])[:5]} — {money(it['amount'])}"
                           for k, it in enumerate([it for it in s["items"] if not it["pending"]], 1))
                 if len([it for it in s["items"] if not it["pending"]]) > 1 else "",
                 ", ".join(s["authors"]), disp_date(s["last"]), ""] for i, s in enumerate(x["rows"], 1)],
               [5, 38, 15, 15, 15, 40, 16, 14, 16], money_cols=(3, 4, 5),
               total=["", "BO'LIM JAMI:", x["avans"], x["dorm"], x["jami"], "", "", "", ""])
        det = q("""SELECT w.name, a.amount, a.author, a.date FROM avans a JOIN workers w ON w.id=a.worker_id
                   WHERE a.deleted=0 AND a.status='approved' AND a.amount>0 AND a.month=?
                   ORDER BY w.name, a.date""", (m,))
        names = {s["name"] for s in x["rows"]}
        det = [r for r in det if r["name"] in names]
        sh2 = wb.create_sheet(_sheet_name(f"{x['name']} Batafsil", used))
        _table(sh2, f"{x['name']} — {month_label(m)} — BATAFSIL", ["#", "Ishchi", "Summa", "Kim yozdi", "Sana", "Imzo"],
               [[i, r["name"], r["amount"], r["author"], disp_date(r["date"]), ""] for i, r in enumerate(det, 1)],
               [5, 38, 15, 16, 14, 16], money_cols=(3,),
               total=["", "BO'LIM JAMI:", sum(r["amount"] for r in det), "", "", ""])
    return _send(wb, f"avans_{d or 'hammasi'}_{m}.xlsx".replace(" ", "_"))


@app.route("/tolovlar/excel")
def payments_excel():
    m = month_arg()
    rows, st = month_status(m)
    Workbook, _ = _xl()
    wb = Workbook()
    ws = wb.active
    ws.title = month_label(m)
    _table(ws, f"Yotoqxona to'lovlari — {month_label(m)}",
           ["#", "Ism", "Sex", "Xona", "Narx", "Shu oy to'landi", "Usul", "Umumiy qarz", "Holat"],
           [[i, r["name"], r["dept"] or "", f"{r['section']}, {r['room_no']}-xona", r["price"], r["paid"],
             r["methods"], r["debt"] or None, r["status_label"]] for i, r in enumerate(rows, 1)],
           [5, 36, 18, 24, 13, 15, 22, 14, 18], money_cols=(5, 6, 8),
           total=["", "JAMI", "", "", st["expected"], st["collected"], "", st["debt"], ""])
    return _send(wb, f"yotoqxona_tolovlar_{m}.xlsx")


@app.route("/kassa/excel")
def kassa_excel():
    rows, bal = kassa_ledger()
    Workbook, _ = _xl()
    wb = Workbook()
    ws = wb.active
    ws.title = "Kassa"
    _table(ws, f"Yotoqxona kassasi — qoldiq {money(bal)} so'm",
           ["Sana", "Kirim", "Chiqim", "Qoldiq", "Kategoriya", "Izoh", "Kim yozdi"],
           [[disp_date(r["date"]), r["amount"] if r["kind"] == "kirim" else None,
             r["amount"] if r["kind"] == "chiqim" else None, r["balance"], r["category"], r["note"], r["author"]]
            for r in rows],
           [12, 15, 15, 16, 20, 60, 14], money_cols=(2, 3, 4))
    return _send(wb, f"yotoqxona_kassa_{today_str()}.xlsx")


# ---------------------------------------------------------------- avtomatik Excel zaxira
EXCEL_BACKUP_DIR = os.environ.get("YOTOQXONA_ZAXIRA") or os.path.join(DATA, "zaxira_excel")
KEEP_DAYS = 30


def _slot(dt):
    """Kun ikki qismga bo'linadi: 1 — 00:00–11:59, 2 — 12:00–23:59."""
    return f"{dt:%Y-%m-%d}_{1 if dt.hour < 12 else 2}"


def excel_backups():
    if not os.path.isdir(EXCEL_BACKUP_DIR):
        return []
    out = []
    for f in sorted(os.listdir(EXCEL_BACKUP_DIR), reverse=True):
        mt = re.fullmatch(r"yotoqxona_(\d{4}-\d{2}-\d{2})_(\d{2})-(\d{2})(?:-\d{2})?\.xlsx", f)
        if mt:
            p = os.path.join(EXCEL_BACKUP_DIR, f)
            out.append({"name": f, "size": os.path.getsize(p),
                        "when": datetime.strptime(f"{mt[1]} {mt[2]}:{mt[3]}", "%Y-%m-%d %H:%M")})
    return out


def make_excel_backup():
    """Butun bazani bitta Excel faylga yozadi va 30 kundan eski zaxiralarni o'chiradi."""
    os.makedirs(EXCEL_BACKUP_DIR, exist_ok=True)
    Workbook, _ = _xl()
    wb = Workbook()
    now = datetime.now()

    ws = wb.active
    ws.title = "Ishchilar"
    _table(ws, f"Ishchilar — {now:%d.%m.%Y %H:%M}", ["#", "Ism", "Bo'lim", "Telefon", "Holat", "Izoh"],
           [[w["id"], w["name"], w["dept"] or "", w["phone"] or "", "faol" if w["active"] else "arxiv", w["note"] or ""]
            for w in workers(active_only=False)], [6, 40, 20, 16, 10, 40])

    _table(wb.create_sheet("Xonalar"), "Xonalar", ["Bo'lim", "Xona", "O'rinlar", "Narx"],
           [[r["section"], r["number"], r["capacity"], r["price"]] for r in q("SELECT * FROM rooms ORDER BY section, number")],
           [20, 8, 10, 14], money_cols=(4,))

    _table(wb.create_sheet("Yashash"), "Kim qayerda yashagan",
           ["Ishchi", "Bo'lim", "Xona", "Narx", "Qaysi oydan", "Qaysi oygacha"],
           [[r["name"], r["section"], r["number"], r["price"], month_label(r["start_month"]),
             month_label(r["end_month"]) if r["end_month"] else "hozirgacha"]
            for r in q("SELECT r.*, w.name, rm.section, rm.number FROM residents r JOIN workers w ON w.id=r.worker_id "
                       "JOIN rooms rm ON rm.id=r.room_id ORDER BY rm.section, rm.number, r.start_month")],
           [38, 16, 8, 13, 16, 16], money_cols=(4,))

    m = cur_month()
    rows, st = month_status(m)
    _table(wb.create_sheet("Joriy oy holati"), f"Yotoqxona — {month_label(m)}",
           ["Ism", "Bo'lim", "Xona", "Narx", "Shu oy to'landi", "Umumiy qarz", "Holat"],
           [[r["name"], r["dept"] or "", f"{r['section']}, {r['room_no']}-xona", r["price"], r["paid"], r["debt"] or None,
             r["status_label"]] for r in rows],
           [38, 18, 24, 13, 15, 14, 18], money_cols=(4, 5, 6),
           total=["JAMI", "", "", st["expected"], st["collected"], st["debt"], ""])

    _table(wb.create_sheet("Yotoqxona to'lovlari"), "Yotoqxona to'lovlari (barchasi)",
           ["Sana", "Ishchi", "Qaysi oy uchun", "Summa", "Usul", "Kim yozdi", "Izoh"],
           [[disp_date(p["date"]), p["name"], month_label(p["month"]), p["amount"], METHODS.get(p["method"], p["method"]),
             p["author"] or "", p["note"] or ""]
            for p in q("SELECT p.*, w.name FROM dorm_payments p JOIN workers w ON w.id=p.worker_id WHERE p.deleted=0 "
                       "ORDER BY p.month, p.date, w.name")],
           [12, 38, 16, 13, 22, 14, 36], money_cols=(4,))

    _table(wb.create_sheet("Avanslar"), "Avanslar (barchasi)",
           ["Sana", "Oy", "Ishchi", "Bo'lim", "Avans", "Yotoqxona (kutilmoqda)", "Holat", "Kim yozdi", "Tasdiqladi", "Izoh"],
           [[disp_date(a["date"]), month_label(a["month"]), a["name"], a["dept"] or "", a["amount"], a["dorm_req"] or None,
             "Tasdiqlangan" if a["status"] == "approved" else "Kutilmoqda", a["author"] or "", a["approved_by"] or "",
             a["note"] or ""]
            for a in q("SELECT a.*, w.name, d.name dept FROM avans a JOIN workers w ON w.id=a.worker_id "
                       "LEFT JOIN departments d ON d.id=w.department_id WHERE a.deleted=0 ORDER BY a.month, d.name, w.name")],
           [12, 16, 38, 18, 13, 14, 14, 14, 14, 30], money_cols=(5, 6))

    led, bal = kassa_ledger()
    _table(wb.create_sheet("Kassa"), f"Kassa — qoldiq {money(bal)} so'm",
           ["Sana", "Kirim", "Chiqim", "Qoldiq", "Kategoriya", "Izoh", "Kim yozdi"],
           [[disp_date(r["date"]), r["amount"] if r["kind"] == "kirim" else None,
             r["amount"] if r["kind"] == "chiqim" else None, r["balance"], r["category"], r["note"], r["author"]]
            for r in led], [12, 15, 15, 16, 20, 60, 14], money_cols=(2, 3, 4))

    _table(wb.create_sheet("Ozodlar"), "Yotoqxona pulidan ozod qilinganlar", ["Ishchi", "Qaysi oydan", "Qaysi oygacha", "Sabab"],
           [[e["name"], month_label(e["start_month"]), month_label(e["end_month"]) if e["end_month"] else "muddatsiz",
             e["reason"] or ""] for e in q("SELECT e.*, w.name FROM exemptions e JOIN workers w ON w.id=e.worker_id")],
           [38, 16, 16, 40])

    _table(wb.create_sheet("Jurnal"), "Amallar jurnali (oxirgi 2000)", ["Vaqt", "Kim", "Amal", "Tafsilot"],
           [[a["at"], a["author"], a["action"], a["details"]] for a in q("SELECT * FROM audit ORDER BY id DESC LIMIT 2000")],
           [20, 16, 28, 90])

    path = os.path.join(EXCEL_BACKUP_DIR, f"yotoqxona_{now:%Y-%m-%d_%H-%M-%S}.xlsx")
    tmp = path + ".tmp"
    wb.save(tmp)
    os.replace(tmp, path)
    limit = now - timedelta(days=KEEP_DAYS)
    for b in excel_backups():
        if b["when"] < limit:
            os.remove(os.path.join(EXCEL_BACKUP_DIR, b["name"]))
    return path


def backup_worker():
    """Fonda ishlaydi: har 10 daqiqada tekshiradi — kunning har yarmida Excel zaxira,
    har oy boshida o'tgan oy hisoboti."""
    import time
    while True:
        try:
            slot = _slot(datetime.now())
            if not any(_slot(b["when"]) == slot for b in excel_backups()):
                with app.app_context():
                    p = make_excel_backup()
                print(f" [{datetime.now():%d.%m %H:%M}] Avtomatik zaxira: {os.path.basename(p)}")
        except Exception as e:  # zaxira xatosi dasturni to'xtatmasin
            print(" Zaxira olishda xato:", e)
        try:
            prev = month_add(cur_month(), -1)
            if not os.path.exists(report_path(prev)):
                with app.app_context():
                    p = save_report_excel(prev)
                print(f" [{datetime.now():%d.%m %H:%M}] {month_label(prev)} hisoboti tayyor: {os.path.basename(p)}")
        except Exception as e:
            print(" Hisobot tayyorlashda xato:", e)
        time.sleep(600)


# ---------------------------------------------------------------- oylik hisobot
REPORT_DIR = os.environ.get("YOTOQXONA_HISOBOT") or os.path.join(DATA, "hisobotlar")


def report_path(m):
    return os.path.join(REPORT_DIR, f"hisobot_{m}.xlsx")


def pct(a, b):
    return round(a / b * 100) if b else 0


def quick_stats(m, led):
    """Taqqoslash va grafik uchun bir oyning asosiy raqamlari."""
    a = q1("SELECT COUNT(DISTINCT worker_id) n, COALESCE(SUM(amount),0) s FROM avans "
           "WHERE deleted=0 AND status='approved' AND amount>0 AND month=?", (m,))
    dorm = q1("SELECT COALESCE(SUM(amount),0) s FROM dorm_payments WHERE deleted=0 AND month=?", (m,))["s"]
    inside = [r for r in led if r["date"][:7] == m]
    short = ["Yan", "Fev", "Mar", "Apr", "May", "Iyun", "Iyul", "Avg", "Sen", "Okt", "Noy", "Dek"]
    return {"m": m, "label": short[int(m[5:]) - 1], "took": a["n"], "avans": a["s"], "dorm": dorm,
            "in": sum(r["amount"] for r in inside if r["kind"] == "kirim"),
            "out": sum(r["amount"] for r in inside if r["kind"] == "chiqim")}


def month_report(m):
    """Oy bo'yicha to'liq tahlil: avans, yotoqxona, kassa."""
    prev = month_add(m, -1)
    # --- avans
    groups = avans_groups(m)
    got = {s["wid"]: s for gr in groups for s in gr["rows"] if s["avans"] > 0}
    # avans olmaganlarga tez yozish uchun: yotoqxonadagi joyi va ushlanadigan summa
    dorm_rows = {r["wid"]: r for r in month_status(m)[0]}
    pending_w = {r["worker_id"] for r in q("SELECT worker_id FROM avans WHERE deleted=0 AND status='pending' AND month=?", (m,))}
    pend = q1("SELECT COUNT(*) n, COALESCE(SUM(amount+dorm_req),0) s FROM avans WHERE deleted=0 AND status='pending' "
              "AND month=?", (m,))
    dlim = dept_limits()
    # Faqat avans olinadigan bo'limlar hisoblanadi: shu oyda kamida 3 kishi avans olgan bo'limlar
    # (AUP, PVP kabi bittasi tasodifan olgan bo'limlar «olmaganlar» ro'yxatini chalg'itmasin)
    cnt = {}
    for s in got.values():
        cnt[s["dept"]] = cnt.get(s["dept"], 0) + 1
    av_depts = {dn for dn, n in cnt.items() if n >= 3}
    all_w = [w for w in workers() if (w["dept"] or "Bo'limsiz") in av_depts]
    got_other = {wid: s for wid, s in got.items() if s["dept"] not in av_depts}
    by_dept = {}
    people = [(w["id"], w["name"], w["dept"] or "Bo'limsiz") for w in all_w] + \
             [(wid, s["name"], s["dept"]) for wid, s in got_other.items()]
    for wid, wname, wdept in people:
        d = by_dept.setdefault(wdept, {"name": wdept, "total": 0, "took": 0,
                                       "avans": 0, "dorm": 0, "over": 0, "missing": []})
        d["total"] += 1
        s = got.get(wid)
        if s:
            d["took"] += 1
            d["avans"] += s["avans"]
            d["dorm"] += s["dorm"]
            lim = dlim.get(d["name"], 0)
            if lim and s["jami"] > lim:
                d["over"] += 1
        else:
            dr = dorm_rows.get(wid)
            d["missing"].append({"wid": wid, "name": wname, "dept": wdept, "pending": wid in pending_w,
                                 "room": f"{dr['section']}, {dr['room_no']}-xona" if dr else "",
                                 "dorm": dr["suggest"] if dr and not dr["exempt"] else 0})
    all_w = people
    depts = sorted(by_dept.values(), key=lambda d: (-d["avans"], d["name"]))
    for d in depts:
        d["pct"] = pct(d["took"], d["total"])
        d["avg"] = round(d["avans"] / d["took"]) if d["took"] else 0
        d["limit"] = dlim.get(d["name"], 0)
    over = sorted(({"name": s["name"], "dept": s["dept"], "jami": s["jami"], "limit": dlim.get(s["dept"], 0)}
                   for s in got.values() if dlim.get(s["dept"], 0) and s["jami"] > dlim.get(s["dept"], 0)),
                  key=lambda x: -x["jami"])
    top = sorted(got.values(), key=lambda s: -s["jami"])[:10]
    av_total = sum(s["avans"] for s in got.values())
    dorm_by_avans = sum(gr["dorm"] for gr in groups)
    prev_av = q1("SELECT COALESCE(SUM(amount),0) s FROM avans WHERE deleted=0 AND status='approved' AND month=?",
                 (prev,))["s"]
    # --- yotoqxona
    rows, st = month_status(m)
    _, pst = month_status(prev)
    paid = [r for r in rows if r["status"] == "paid"]
    partial = [r for r in rows if r["status"] == "partial"]
    unpaid = [r for r in rows if r["status"] == "unpaid"]
    exempt = [r for r in rows if r["status"] == "exempt"]
    methods = {k: q1("SELECT COALESCE(SUM(amount),0) s FROM dorm_payments WHERE deleted=0 AND month=? AND method=?",
                     (m, k))["s"] for k in METHODS}
    came = q("SELECT w.name, rm.section, rm.number FROM residents r JOIN workers w ON w.id=r.worker_id "
             "JOIN rooms rm ON rm.id=r.room_id WHERE r.start_month=? AND NOT EXISTS (SELECT 1 FROM residents r2 "
             "WHERE r2.worker_id=r.worker_id AND r2.end_month=?)", (m, prev))
    left = q("SELECT w.name, rm.section, rm.number FROM residents r JOIN workers w ON w.id=r.worker_id "
             "JOIN rooms rm ON rm.id=r.room_id WHERE r.end_month=? AND NOT EXISTS (SELECT 1 FROM residents r2 "
             "WHERE r2.worker_id=r.worker_id AND r2.start_month=?)", (m, month_add(m, 1)))
    cap = q1("SELECT COALESCE(SUM(capacity),0) s FROM rooms")["s"]
    # --- kassa
    led, _ = kassa_ledger()
    before = [r for r in led if r["date"][:7] < m]
    inside = [r for r in led if r["date"][:7] == m]
    start_bal = before[-1]["balance"] if before else 0
    end_bal = inside[-1]["balance"] if inside else start_bal
    k_in = sum(r["amount"] for r in inside if r["kind"] == "kirim")
    k_out = sum(r["amount"] for r in inside if r["kind"] == "chiqim")
    cats = {}
    for r in inside:
        if r["kind"] == "chiqim":
            cats[r["category"] or "Boshqa"] = cats.get(r["category"] or "Boshqa", 0) + r["amount"]
    cat_rows = sorted(cats.items(), key=lambda x: -x[1])
    cat_total = sum(cats.values()) or 1
    top_out = sorted((r for r in inside if r["kind"] == "chiqim"), key=lambda r: -r["amount"])[:5]
    # --- o'tgan oy bilan taqqoslash va 6 oylik trend
    trend = [quick_stats(month_add(m, -i), led) for i in range(5, -1, -1)]
    pq = trend[-2]
    peak = max([1] + [t["avans"] for t in trend] + [t["dorm"] for t in trend] + [t["out"] for t in trend])
    for t in trend:
        t["h_av"], t["h_dorm"], t["h_out"] = (round(t[k] / peak * 100, 1) for k in ("avans", "dorm", "out"))

    def delta(cur, old):
        return None if not old else round((cur - old) / old * 100)

    compare = [
        ("Avans olganlar (kishi)", len(got), pq["took"], "num"),
        ("Jami avans", av_total, pq["avans"], "money"),
        ("Yotoqxona: yig'ildi", st["collected"], pst["collected"], "money"),
        ("Yotoqxona: yig'ilish foizi", pct(st["collected"], st["expected"]), pct(pst["collected"], pst["expected"]), "pct"),
        ("Yotoqxona: umumiy qarz", st["debt"], pst["debt"], "money_bad"),
        ("Kassa: kirim", k_in, pq["in"], "money"),
        ("Kassa: chiqim", k_out, pq["out"], "money_bad"),
    ]
    compare = [{"name": n, "cur": c, "old": o, "kind": kd, "d": delta(c, o)} for n, c, o, kd in compare]
    return {
        "m": m, "prev": prev, "made": datetime.now(), "trend": trend, "compare": compare,
        "top_out": top_out, "cat_total": cat_total,
        "av": {"workers": len(all_w), "took": len(got), "pct": pct(len(got), len(all_w)), "total": av_total,
               "dorm": dorm_by_avans, "avg": round(av_total / len(got)) if got else 0, "prev": prev_av,
               "depts": depts, "over": over, "top": top, "pend_n": pend["n"], "pend_s": pend["s"]},
        "dorm": {"st": st, "pst": pst, "pct": pct(st["collected"], st["expected"]), "paid": paid,
                 "partial": partial, "unpaid": sorted(unpaid + partial, key=lambda r: -r["debt"]), "exempt": exempt,
                 "methods": methods, "came": came, "left": left, "cap": cap,
                 "debtors": all_debtors(m)},
        "kassa": {"start": start_bal, "end": end_bal, "in": k_in, "out": k_out, "cats": cat_rows,
                  "staff": staff_month(m),
                  "max_cat": cat_rows[0][1] if cat_rows else 1, "rows": inside},
    }


def save_report_excel(m):
    r = month_report(m)
    Workbook, st_ = _xl()
    wb = Workbook()
    ws = wb.active
    ws.title = "Umumiy"
    a, d, k = r["av"], r["dorm"], r["kassa"]
    _table(ws, f"{month_label(m)} — oylik hisobot", ["Ko'rsatkich", "Qiymat"], [
        ["Avans olgan ishchilar", f"{a['took']} / {a['workers']} ({a['pct']}%)"],
        ["Jami avans", a["total"]], ["Avansdan ushlangan yotoqxona puli", a["dorm"]],
        ["O'rtacha avans", a["avg"]], [f"O'tgan oy ({month_label(r['prev'])}) avansi", a["prev"]],
        ["Limitdan oshganlar", len(a["over"])], ["Tasdiqlanmagan avanslar", f"{a['pend_n']} ta, {money(a['pend_s'])}"],
        ["Yotoqxonada yashaganlar", d["st"]["count"]], ["Yotoqxona: yig'ilishi kerak", d["st"]["expected"]],
        ["Yotoqxona: yig'ildi", d["st"]["collected"]], ["Yig'ilish foizi", f"{d['pct']}%"],
        ["To'lagan / qisman / to'lamagan / ozod",
         f"{len(d['paid'])} / {len(d['partial'])} / {len([x for x in d['unpaid'] if x['status'] == 'unpaid'])} / {len(d['exempt'])}"],
        ["Umumiy yotoqxona qarzi", d["st"]["debt"]],
        ["Kassa: oy boshida", k["start"]], ["Kassa: kirim", k["in"]], ["Kassa: chiqim", k["out"]], ["Kassa: oy oxirida", k["end"]],
    ], [42, 30], money_cols=(2,))
    _table(wb.create_sheet("Avans bo'limlar"), "Bo'limlar bo'yicha avans",
           ["Bo'lim", "Ishchilar", "Avans olgan", "%", "Jami avans", "Yotoqxona", "Limitdan oshgan"],
           [[x["name"], x["total"], x["took"], f"{x['pct']}%", x["avans"], x["dorm"], x["over"]] for x in a["depts"]],
           [22, 11, 13, 8, 15, 14, 16], money_cols=(5, 6))
    _table(wb.create_sheet("Avans olmaganlar"), "Shu oy avans olmagan ishchilar", ["Bo'lim", "Ishchi"],
           [[x["name"], n["name"]] for x in a["depts"] for n in x["missing"]], [22, 42])
    _table(wb.create_sheet("Yotoqxona"), f"Yotoqxona to'lovlari — {month_label(m)}",
           ["Ism", "Bo'lim", "Xona", "Narx", "To'landi", "Umumiy qarz", "Holat"],
           [[x["name"], x["dept"] or "", f"{x['section']}, {x['room_no']}-xona", x["price"], x["paid"], x["debt"] or None,
             x["status_label"]] for x in d["paid"] + d["unpaid"] + d["exempt"]],
           [38, 18, 24, 13, 13, 14, 18], money_cols=(4, 5, 6))
    _table(wb.create_sheet("Qarzdorlar"), "Barcha yotoqxona qarzdorlari", ["Ism", "Bo'lim", "Qarz", "Holat"],
           [[x["name"], x["dept"] or "", x["debt"], "yashayapti" if x["living"] else "chiqib ketgan"] for x in d["debtors"]],
           [38, 18, 14, 16], money_cols=(3,))
    _table(wb.create_sheet("Kassa"), f"Kassa — {month_label(m)}",
           ["Sana", "Kirim", "Chiqim", "Qoldiq", "Kategoriya", "Izoh"],
           [[disp_date(x["date"]), x["amount"] if x["kind"] == "kirim" else None,
             x["amount"] if x["kind"] == "chiqim" else None, x["balance"], x["category"], x["note"]] for x in k["rows"]],
           [12, 14, 14, 15, 20, 60], money_cols=(2, 3, 4))
    os.makedirs(REPORT_DIR, exist_ok=True)
    path = report_path(m)
    wb.save(path + ".tmp")
    os.replace(path + ".tmp", path)
    return path


@app.route("/hisobot")
def report_page():
    if g.user["role"] not in ("admin", "vakil"):
        return redirect(url_for("dashboard"))
    m = request.args.get("m")
    m = m if valid_month(m) else month_add(cur_month(), -1)
    return render_template("report.html", r=month_report(m), m=m)


@app.route("/hisobot/excel")
def report_excel():
    if g.user["role"] not in ("admin", "vakil"):
        return redirect(url_for("dashboard"))
    m = month_arg()
    p = save_report_excel(m)
    return send_file(p, as_attachment=True, download_name=f"hisobot_{m}.xlsx")


@app.route("/zaxira/hozir", methods=["POST"])
@admin_required
def backup_now():
    p = make_excel_backup()
    audit("Zaxira olindi (Excel)", os.path.basename(p))
    flash(f"Zaxira olindi: {os.path.basename(p)}", "success")
    return redirect(url_for("settings_page"))


@app.route("/zaxira/<name>")
@admin_required
def backup_file(name):
    if not re.fullmatch(r"yotoqxona_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}(-\d{2})?\.xlsx", name):
        abort(404)
    p = os.path.join(EXCEL_BACKUP_DIR, name)
    if not os.path.exists(p):
        abort(404)
    return send_file(p, as_attachment=True, download_name=name)


# ---------------------------------------------------------------- yotoqxona pulidan ozod qilish
@app.route("/ishchi/<int:wid>/ozod", methods=["POST"])
@manager_required
def exemption_add(wid):
    w = get_worker(wid)
    start, end = request.form.get("start_month"), request.form.get("end_month") or None
    reason = request.form.get("reason", "").strip()
    if not w or not valid_month(start) or (end and (not valid_month(end) or end < start)):
        flash("Oylarni to'g'ri kiriting (oxirgi oy boshlanishdan oldin bo'lmasin).", "error")
        return back("worker_page", wid=wid)
    if not reason:
        flash("Ozod qilish sababini yozing.", "error")
        return back("worker_page", wid=wid)
    ex("INSERT INTO exemptions(worker_id,start_month,end_month,reason,author,created_at) VALUES(?,?,?,?,?,?)",
       (wid, start, end, reason, author_name(), now_str()))
    period = f"{month_label(start)} — {month_label(end) if end else 'muddatsiz'}"
    audit("Yotoqxona pulidan ozod qilindi", f"{w['name']}: {period}. Sabab: {reason}")
    flash(f"{w['name']} yotoqxona pulidan ozod qilindi ({period}).", "success")
    return back("worker_page", wid=wid)


@app.route("/ozod/<int:eid>/delete", methods=["POST"])
@manager_required
def exemption_delete(eid):
    e = q1("SELECT * FROM exemptions WHERE id=?", (eid,))
    if e:
        ex("DELETE FROM exemptions WHERE id=?", (eid,))
        w = get_worker(e["worker_id"])
        audit("Ozodlik bekor qilindi", f"{w['name']}: {month_label(e['start_month'])} — "
                                       f"{month_label(e['end_month']) if e['end_month'] else 'muddatsiz'}")
        flash("Ozodlik bekor qilindi — shu oylar uchun yotoqxona puli yana hisoblanadi.", "success")
    return back("workers_page")


# ---------------------------------------------------------------- bo'limga o'tkazish (Admin)
@app.route("/ishchilar/otkazish", methods=["POST"])
@admin_required
def workers_transfer():
    ids = [int(x) for x in request.form.getlist("wid") if x.isdigit()]
    name = norm_name(request.form.get("new_dept")) or norm_name(request.form.get("dept"))
    if not ids or not name:
        flash("Ishchilarni va bo'limni tanlang.", "error")
        return back("workers_page")
    did = dept_id(name)
    moved = []
    for wid in ids:
        w = get_worker(wid)
        if w and w["department_id"] != did:
            ex("UPDATE workers SET department_id=? WHERE id=?", (did, wid))
            audit("Bo'limga o'tkazildi", f"{w['name']}: {w['dept'] or '—'} → {name}")
            moved.append(w["name"])
    if moved:
        flash(f"{len(moved)} ta ishchi «{name}» bo'limiga o'tkazildi.", "success")
    else:
        flash(f"Tanlanganlar allaqachon «{name}» bo'limida.", "error")
    return back("workers_page")


@app.route("/dept/<int:did>/merge", methods=["POST"])
@admin_required
def dept_merge(did):
    src = q1("SELECT * FROM departments WHERE id=?", (did,))
    dst = q1("SELECT * FROM departments WHERE id=?", (request.form.get("target") or 0,))
    if not src or not dst or src["id"] == dst["id"]:
        flash("Qaysi bo'limga qo'shishni tanlang.", "error")
        return redirect(url_for("settings_page"))
    names = [r["name"] for r in q("SELECT name FROM workers WHERE department_id=?", (did,))]
    ex("UPDATE workers SET department_id=? WHERE department_id=?", (dst["id"], did))
    ex("UPDATE users SET department_id=? WHERE department_id=?", (dst["id"], did))
    ex("DELETE FROM departments WHERE id=?", (did,))
    audit("Bo'limlar birlashtirildi", f"{src['name']} → {dst['name']}: {', '.join(names)}")
    flash(f"«{src['name']}» ({len(names)} ishchi) «{dst['name']}» bo'limiga qo'shildi.", "success")
    return redirect(url_for("settings_page"))


# ---------------------------------------------------------------- tahrirlash (Admin)
@app.route("/tolov/<int:pid>/edit", methods=["POST"])
def payment_edit(pid):
    p = q1("SELECT * FROM dorm_payments WHERE id=? AND deleted=0", (pid,))
    if not can_delete(p):
        flash("Bu yozuvni o'zgartirishga ruxsat yo'q.", "error")
        return back("payments_page")
    amount = parse_amount(request.form.get("amount"))
    m = request.form.get("month")
    method = request.form.get("method")
    if not amount or not valid_month(m) or method not in METHODS:
        flash("Ma'lumot noto'g'ri.", "error")
        return back("payments_page", m=p["month"])
    ex("UPDATE dorm_payments SET amount=?, month=?, method=?, date=?, note=? WHERE id=?",
       (amount, m, method, parse_date(request.form.get("date")), request.form.get("note", "").strip(), pid))
    w = get_worker(p["worker_id"])
    audit("To'lov o'zgartirildi", f"{w['name']}: {money(p['amount'])} {month_label(p['month'])} → "
                                  f"{money(amount)} {month_label(m)} ({METHODS[method]})")
    flash("To'lov o'zgartirildi.", "success")
    return back("payments_page", m=m)


@app.route("/kassa/<int:kid>/edit", methods=["POST"])
def kassa_edit(kid):
    r = q1("SELECT * FROM kassa WHERE id=? AND deleted=0", (kid,))
    if not can_delete(r):
        flash("Bu yozuvni o'zgartirishga ruxsat yo'q.", "error")
        return back("kassa_page")
    kind = request.form.get("kind")
    amount = parse_amount(request.form.get("amount"))
    note = request.form.get("note", "").strip()
    if kind not in ("kirim", "chiqim") or not amount or not note:
        flash("Summa va izohni kiriting.", "error")
        return back("kassa_page")
    ex("UPDATE kassa SET date=?, kind=?, amount=?, category=?, note=? WHERE id=?",
       (parse_date(request.form.get("date")), kind, amount, request.form.get("category") or "Boshqa", note, kid))
    audit("Kassa yozuvi o'zgartirildi", f"{r['kind']} {money(r['amount'])} «{r['note']}» → {kind} {money(amount)} «{note}»")
    allocs = q("SELECT * FROM salary_alloc WHERE kassa_id=?", (kid,))
    if allocs and (sum(a["amount"] for a in allocs) != amount or kind != "chiqim"):
        if len(allocs) == 1 and kind == "chiqim":
            ex("UPDATE salary_alloc SET amount=? WHERE id=?", (amount, allocs[0]["id"]))
        else:
            ex("DELETE FROM salary_alloc WHERE kassa_id=?", (kid,))
            flash("Bu yozuv oylikka bog'langan edi — summa o'zgargani uchun «Oyliklar»da qayta bog'lang.", "warn")
    flash("Kassa yozuvi o'zgartirildi.", "success")
    return back("kassa_page")


@app.route("/resident/<int:rid>/edit", methods=["POST"])
@manager_required
def resident_edit(rid):
    r = q1("SELECT * FROM residents WHERE id=?", (rid,))
    room = q1("SELECT * FROM rooms WHERE id=?", (request.form.get("room_id"),))
    start, end = request.form.get("start_month"), request.form.get("end_month") or None
    price = parse_amount(request.form.get("price"))
    if not r or not room or not valid_month(start) or (end and (not valid_month(end) or end < start)) or price is None:
        flash("Ma'lumot noto'g'ri (oxirgi oy boshlanishdan oldin bo'lmasin).", "error")
        return back("rooms_page")
    ex("UPDATE residents SET room_id=?, price=?, start_month=?, end_month=? WHERE id=?",
       (room["id"], price, start, end, rid))
    w = get_worker(r["worker_id"])
    audit("Yashash yozuvi o'zgartirildi", f"{w['name']}: {room['section']} {room['number']}-xona, {money(price)}, "
                                          f"{month_label(start)} — {month_label(end) if end else 'hozirgacha'}")
    flash("Yashash ma'lumoti saqlandi.", "success")
    return back("rooms_page")


@app.route("/resident/<int:rid>/delete", methods=["POST"])
@manager_required
def resident_delete(rid):
    r = q1("SELECT * FROM residents WHERE id=?", (rid,))
    if r:
        ex("DELETE FROM residents WHERE id=?", (rid,))
        w = get_worker(r["worker_id"])
        audit("Yashash yozuvi o'chirildi", f"{w['name']}: {month_label(r['start_month'])} — "
                                           f"{month_label(r['end_month']) if r['end_month'] else 'hozirgacha'}")
        flash("Yashash yozuvi o'chirildi (bu oylar uchun yotoqxona puli hisoblanmaydi).", "success")
    return back("rooms_page")


@app.route("/ishchi/<int:wid>/delete", methods=["POST"])
@admin_required
def worker_delete(wid):
    w = get_worker(wid)
    used = any(q1(f"SELECT 1 FROM {t} WHERE worker_id=? {extra} LIMIT 1", (wid,)) for t, extra in
               (("residents", ""), ("avans", "AND deleted=0"), ("dorm_payments", "AND deleted=0")))
    if not w:
        abort(404)
    if used:
        flash("Bu ishchida avans/to'lov/yashash yozuvlari bor. Avval ularni o'chiring yoki «Arxivga olish»dan "
              "foydalaning.", "error")
        return redirect(url_for("worker_page", wid=wid))
    ex("DELETE FROM exemptions WHERE worker_id=?", (wid,))
    ex("DELETE FROM workers WHERE id=?", (wid,))
    audit("Ishchi o'chirildi", w["name"])
    flash(f"{w['name']} o'chirildi.", "success")
    return redirect(url_for("workers_page"))


@app.route("/user/<int:uid>/edit", methods=["POST"])
@admin_required
def user_edit(uid):
    u = q1("SELECT * FROM users WHERE id=?", (uid,))
    role = request.form.get("role")
    dept = q1("SELECT * FROM departments WHERE id=?", (request.form.get("department_id") or 0,))
    if not u or role not in ROLES or (role == "bolim" and not dept):
        flash("Ma'lumot noto'g'ri (bo'lim avanschisi uchun bo'limni tanlang).", "error")
    elif uid == g.user["id"] and role != "admin":
        flash("O'zingizni Admin huquqidan chiqara olmaysiz.", "error")
    else:
        can_edit = 1 if request.form.get("can_edit") == "1" else 0
        ex("UPDATE users SET full_name=?, role=?, department_id=?, can_edit=? WHERE id=?",
           (request.form.get("full_name", "").strip() or u["username"], role,
            dept["id"] if role == "bolim" else None, can_edit, uid))
        extra = (" — o'zgartira oladi" if can_edit else " — faqat ko'radi") if role == "yotoq" else ""
        audit("Foydalanuvchi o'zgartirildi", f"{u['username']}: {ROLES[role]}{extra}")
        flash("Saqlandi.", "success")
    return redirect(url_for("settings_page"))


@app.route("/dept/<int:did>/edit", methods=["POST"])
@admin_required
def dept_edit(did):
    name = norm_name(request.form.get("name"))
    other = dept_id(name, create=False) if name else None
    if not name or (other and other != did):
        flash("Nom bo'sh yoki shunday bo'lim bor.", "error")
    else:
        old = q1("SELECT name FROM departments WHERE id=?", (did,))
        ex("UPDATE departments SET name=? WHERE id=?", (name, did))
        audit("Bo'lim nomi o'zgardi", f"{old['name']} → {name}")
        flash("Bo'lim nomi o'zgartirildi.", "success")
    return redirect(url_for("settings_page"))


@app.route("/dept/<int:did>/delete", methods=["POST"])
@admin_required
def dept_delete(did):
    if q1("SELECT 1 FROM workers WHERE department_id=?", (did,)) or q1("SELECT 1 FROM users WHERE department_id=?", (did,)):
        flash("Bu bo'limda ishchilar (yoki unga biriktirilgan foydalanuvchi) bor — o'chirib bo'lmaydi.", "error")
    else:
        old = q1("SELECT name FROM departments WHERE id=?", (did,))
        ex("DELETE FROM departments WHERE id=?", (did,))
        audit("Bo'lim o'chirildi", old["name"] if old else str(did))
        flash("Bo'lim o'chirildi.", "success")
    return redirect(url_for("settings_page"))


app.jinja_env.globals["CHIQIM_CATS"] = CHIQIM_CATS
app.jinja_env.globals["KIRIM_CATS"] = KIRIM_CATS


@app.errorhandler(404)
def _404(_e):
    return render_template("message.html", title="Sahifa topilmadi", text="Bunday sahifa yo'q."), 404


@app.errorhandler(400)
def _400(_e):
    return render_template("message.html", title="Sahifa eskirgan",
                           text="Sahifani yangilab (F5), qaytadan urinib ko'ring."), 400


if __name__ == "__main__":
    with app.app_context():
        connect().close()
    port = int(os.environ.get("PORT", 8090))
    print("=" * 60)
    print(" Murod Hisob-kitob ishga tushdi")
    print(f" Shu kompyuterda:   http://localhost:{port}")
    print(f" Boshqa kompyuter:  http://<shu kompyuter IP manzili>:{port}")
    print(" To'xtatish uchun shu oynani yoping.")
    print(f" Excel zaxira: {EXCEL_BACKUP_DIR}  (kuniga 2 marta, {KEEP_DAYS} kun saqlanadi)")
    print("=" * 60)
    import threading
    threading.Thread(target=backup_worker, daemon=True).start()
    try:
        from waitress import serve  # type: ignore
        serve(app, host="0.0.0.0", port=port, threads=8)
    except ImportError:
        app.run(host="0.0.0.0", port=port, threaded=True, debug=False)
