#!/usr/bin/env python3
"""Etimokart sunucusu (Raspberry Pi 4B için).

Yalnızca Python standart kütüphanesini kullanır (pip kurulumu gerekmez).
Oyunu SUNUCU yönetir: kelimeyi sunucu verir, cevabı ve puanı sunucu hesaplar.
İstemci sunucuya "şu kadar puan ekle" diyemez; bu yüzden puan hilesi kapalıdır.

Ortam değişkenleri (hepsi isteğe bağlı):
  ETIMOKART_DB               veritabanı dosyası            (varsayılan: ./etimokart.db)
  ETIMOKART_HOST             dinlenecek adres              (varsayılan: 127.0.0.1)
  ETIMOKART_PORT             port                          (varsayılan: 8080)
  ETIMOKART_TRUST_PROXY      1 ise Cloudflare/Nginx arkasındaki gerçek IP başlığına güvenilir
  ETIMOKART_ALLOWED_ORIGINS  CORS izinli adresler, virgülle (ör. https://etimokart.com.tr)
"""
import collections
import hashlib
import hmac
import json
import os
import random
import re
import secrets
import sqlite3
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import data  # noqa: E402

VERSION = "1.0"

# ----------------------------------------------------------------------
#  AYARLAR
# ----------------------------------------------------------------------
DB_PATH = os.environ.get("ETIMOKART_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "etimokart.db"))
HOST = os.environ.get("ETIMOKART_HOST", "127.0.0.1")
PORT = int(os.environ.get("ETIMOKART_PORT", "8080"))
TRUST_PROXY = os.environ.get("ETIMOKART_TRUST_PROXY", "0") == "1"
ALLOWED_ORIGINS = [o.strip() for o in os.environ.get("ETIMOKART_ALLOWED_ORIGINS", "").split(",") if o.strip()]

# Yönetici hesapları: virgülle ayrılmış kullanıcı adları. Yönetici, normal giriş ekranından
# KENDİ şifresiyle girer (ayrı bir yönetici şifresi yoktur).
ADMINS = {a.strip().lower() for a in os.environ.get("ETIMOKART_ADMINS", "").split(",") if a.strip()}

# "Yönetici modu": sitedeki yönetici paneline bu şifreyle girilir (hesap gerekmez). Değiştirmek için
# ETIMOKART_ADMIN_PASSWORD ayarla (ör. /etc/etimokart.env) ve servisi yeniden başlat.
ADMIN_PASSWORD = os.environ.get("ETIMOKART_ADMIN_PASSWORD", "Etimokart-Admin-2026")
ADMIN_TOKEN_HOURS = 12

# İndirilebilir dosyalar (APK, EXE, DEB, ...). Klasöre dosya atmak yeterli, sunucuyu yeniden başlatmaya gerek yok.
DOWNLOAD_DIR = os.environ.get("ETIMOKART_DOWNLOAD_DIR", os.path.join(os.path.dirname(os.path.abspath(
    os.environ.get("ETIMOKART_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "etimokart.db")))), "indir"))
ADMIN_ONLY_EXT = (".aab",)      # yalnızca Yönetici modunda; klasördeki diğer tüm dosyalar herkese açıktır
DOWNLOADS_PER_HOUR = 60         # IP başına

MAX_BODY = 4096                 # bayt; daha büyük istekler reddedilir
TOKEN_DAYS = 30
NAME_MIN, NAME_MAX = 2, 20
PASS_MIN, PASS_MAX = 6, 72
LEVELS = ("kolay", "orta", "zor")

# Hile önleme: bir kelime gösterildikten sonra bu süreden önce gelen tahminler kabul edilmez
MIN_FIRST_GUESS = 1.2           # sn (kelime görünür görünmez)
MIN_GUESS_GAP = 0.4             # sn (arka arkaya tahminler arası)
GAME_IDLE_SECONDS = 2 * 3600    # bu kadar hareketsiz kalan oyun otomatik bitirilir (puanı hesaba işlenir)
DAILY_SCORE_CAP = int(os.environ.get("ETIMOKART_DAILY_SCORE_CAP", "20000"))   # 24 saatte toplam puana en çok eklenebilecek puan (0 = sınırsız)
MAX_SESSIONS_PER_USER = 10

# Kapışma
DUEL_ROUNDS = 10
ROUND_SECONDS = 20.0
BETWEEN_SECONDS = 3.0
COUNTDOWN_SECONDS = 3.0
WRONG_LOCK_SECONDS = 1.5
FORFEIT_SECONDS = 45.0          # bu kadar süre haber vermeyen oyuncu çekilmiş sayılır
INVITE_TTL = 300.0
DUEL_GOLD = {"win": 30, "lose": 5, "draw": 10}
DUEL_REWARD_PER_DAY = 10        # günde en çok bu kadar kapışmada altın verilir (arkadaşla hile yapmayı sınırlar)
MIN_ROUNDS_FOR_REWARD = 3       # bu kadar tur oynanmadan kapışmada galibiyet/altın sayılmaz (hemen çekilerek altın kasmayı engeller)
MAX_FRIENDS, MAX_PENDING = 100, 30


ERROR_LOG = os.environ.get("ETIMOKART_ERROR_LOG", os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "hata.log"))


EVENT_LOG = os.environ.get("ETIMOKART_EVENT_LOG", os.path.join(os.path.dirname(os.path.abspath(DB_PATH)), "olay.log"))
RING = collections.deque(maxlen=3000)      # yönetici modundaki "Loglar" sekmesi için son kayıtlar: (zaman, tür, metin)
RING_ACCESS = collections.deque(maxlen=1500)   # HTTP erişim kayıtları ayrı tutulur (sık yoklama olayları ezmesin)
RING_LOCK = threading.Lock()


def olay(kind, msg):
    """Sunucu olayı kaydı. kind: olay (kayıt/giriş/indirme), yonetici (yönetici işlemleri), erisim (HTTP istekleri), hata."""
    t = time.time()
    line = "%s [%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), kind, msg)
    with RING_LOCK:
        if kind == "erisim":
            RING_ACCESS.append((t, kind, str(msg)))
            return                      # erişim kayıtları yalnızca bellekte (journalctl'de zaten var)
        RING.append((t, kind, str(msg)))
        try:
            if os.path.exists(EVENT_LOG) and os.path.getsize(EVENT_LOG) > 2 * 1024 * 1024:
                os.replace(EVENT_LOG, EVENT_LOG + ".eski")
            with open(EVENT_LOG, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


def log_error(where, exc=None):
    """Beklenmeyen hatayı tam ayrıntısıyla (satır numaralarıyla) hem günlüğe (journalctl) hem hata.log dosyasına yazar."""
    text = "[%s] %s\n%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), where, traceback.format_exc() if exc is not None else "")
    sys.stderr.write(text)
    with RING_LOCK:
        RING.append((time.time(), "hata", where + ((" — " + repr(exc)) if exc is not None else "")))
    try:
        if os.path.exists(ERROR_LOG) and os.path.getsize(ERROR_LOG) > 1024 * 1024:
            os.replace(ERROR_LOG, ERROR_LOG + ".eski")
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(text + "\n")
    except OSError:
        pass

LOCK = threading.RLock()
_db = None


# ----------------------------------------------------------------------
#  YARDIMCILAR
# ----------------------------------------------------------------------
def tr_lower(text):
    if not text:
        return ""
    return text.replace("İ", "i").replace("I", "ı").lower().strip()


def now():
    return time.time()


class ApiError(Exception):
    def __init__(self, status, msg, code="error"):
        super().__init__(msg)
        self.status, self.msg, self.code = status, msg, code


def sha256(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


_KDF_SLOTS = threading.BoundedSemaphore(3)   # aynı anda en çok 3 scrypt (her biri ~16 MB bellek kullanır)


def _scrypt(pw, salt):
    with _KDF_SLOTS:
        return hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)


def hash_pw(pw):
    salt = os.urandom(16)
    return f"scrypt${salt.hex()}${_scrypt(pw, salt).hex()}"


_DUMMY_HASH = hash_pw("dummy-password-for-timing")


def check_pw(pw, stored):
    try:
        _, salt, digest = stored.split("$")
        h = _scrypt(pw, bytes.fromhex(salt))
        return hmac.compare_digest(h.hex(), digest)
    except (ValueError, TypeError, AttributeError):
        return False


class Limiter:
    """Bellekte basit hız sınırlayıcı: son `window` saniyede en fazla `limit` istek."""

    def __init__(self):
        self.hits, self.lock = {}, threading.Lock()

    def allow(self, key, limit, window):
        t = now()
        with self.lock:
            lst = [x for x in self.hits.get(key, ()) if t - x < window]
            ok = len(lst) < limit
            if ok:
                lst.append(t)
            self.hits[key] = lst
            if len(self.hits) > 20000:
                self.hits = {k: v for k, v in self.hits.items() if v and t - v[-1] < 3600}
            return ok

    def clear(self):
        with self.lock:
            self.hits.clear()


LIMITER = Limiter()
FAILS = {}   # (ip, kullanıcı) / kullanıcı -> (hata_sayısı, ilk_hata_zamanı, kilit_bitişi)
FAILS_LOCK = threading.Lock()


# ----------------------------------------------------------------------
#  VERİTABANI
# ----------------------------------------------------------------------
SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT NOT NULL,
  username_lc TEXT NOT NULL UNIQUE,
  pw_hash TEXT NOT NULL,
  created REAL NOT NULL,
  last_seen REAL NOT NULL DEFAULT 0,
  total_score INTEGER NOT NULL DEFAULT 0,
  best_score INTEGER NOT NULL DEFAULT 0,
  gold INTEGER NOT NULL DEFAULT 50,
  wins INTEGER NOT NULL DEFAULT 0,
  losses INTEGER NOT NULL DEFAULT 0,
  draws INTEGER NOT NULL DEFAULT 0,
  owned TEXT NOT NULL,
  active TEXT NOT NULL,
  banned INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS users_score_idx ON users(total_score DESC);
CREATE TABLE IF NOT EXISTS sessions(
  token_hash TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created REAL NOT NULL,
  expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS games(
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  level TEXT NOT NULL,
  lives_enabled INTEGER NOT NULL,
  lives INTEGER NOT NULL,
  score INTEGER NOT NULL DEFAULT 0,
  gold INTEGER NOT NULL DEFAULT 0,
  correct INTEGER NOT NULL DEFAULT 0,
  wrong INTEGER NOT NULL DEFAULT 0,
  pool TEXT NOT NULL,
  cur INTEGER NOT NULL,
  hint_used INTEGER NOT NULL DEFAULT 0,
  issued REAL NOT NULL,
  last_action REAL NOT NULL,
  status TEXT NOT NULL DEFAULT 'active',
  summary TEXT,
  gain INTEGER NOT NULL DEFAULT 0,
  finished_at REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS games_user_idx ON games(user_id, status);
CREATE TABLE IF NOT EXISTS friendships(
  a INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  b INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  requester INTEGER NOT NULL,
  status TEXT NOT NULL,
  created REAL NOT NULL,
  PRIMARY KEY(a, b),
  CHECK(a < b)
);
CREATE TABLE IF NOT EXISTS duels(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  a_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  b_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  level TEXT NOT NULL,
  status TEXT NOT NULL,
  created REAL NOT NULL,
  words TEXT NOT NULL,
  round INTEGER NOT NULL DEFAULT 0,
  round_started REAL NOT NULL DEFAULT 0,
  round_ended REAL,
  score_a INTEGER NOT NULL DEFAULT 0,
  score_b INTEGER NOT NULL DEFAULT 0,
  seen_a REAL NOT NULL DEFAULT 0,
  seen_b REAL NOT NULL DEFAULT 0,
  lock_a REAL NOT NULL DEFAULT 0,
  lock_b REAL NOT NULL DEFAULT 0,
  log TEXT NOT NULL DEFAULT '[]',
  winner INTEGER,
  finished REAL,
  reward_a INTEGER NOT NULL DEFAULT 0,
  reward_b INTEGER NOT NULL DEFAULT 0
);
"""


def db():
    global _db
    if _db is None:
        _db = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
        _db.row_factory = sqlite3.Row
        _db.execute("PRAGMA journal_mode=WAL")
        _db.execute("PRAGMA foreign_keys=ON")
        _db.execute("PRAGMA synchronous=NORMAL")
        _db.executescript(SCHEMA)
        cols = {r[1] for r in _db.execute("PRAGMA table_info(games)").fetchall()}     # eski veritabanı geçişi
        if "gain" not in cols:
            _db.execute("ALTER TABLE games ADD COLUMN gain INTEGER NOT NULL DEFAULT 0")
        if "finished_at" not in cols:
            _db.execute("ALTER TABLE games ADD COLUMN finished_at REAL NOT NULL DEFAULT 0")
        ucols = {r[1] for r in _db.execute("PRAGMA table_info(users)").fetchall()}
        if "banned" not in ucols:
            _db.execute("ALTER TABLE users ADD COLUMN banned INTEGER NOT NULL DEFAULT 0")
    return _db


def reset_db_connection():
    """Testler için: bağlantıyı kapatır (yeni DB_PATH ile yeniden açılır)."""
    global _db
    with LOCK:
        if _db is not None:
            _db.close()
        _db = None


# ----------------------------------------------------------------------
#  KELİMELER
# ----------------------------------------------------------------------
def _build_words():
    out = {}
    for level, lst in (("kolay", data.EASY_LIST), ("orta", data.MEDIUM_LIST), ("zor", data.HARD_LIST)):
        seen, words = set(), []
        for raw in lst:
            if raw in seen:
                continue
            seen.add(raw)
            steps = [p.strip() for p in raw.split("->") if p.strip()]
            if len(steps) >= 2:
                words.append(steps)
        out[level] = words
    return out


WORDS = _build_words()


def rank_info(score):
    cur, nxt = data.RANKS[0][1], (data.RANKS[1] if len(data.RANKS) > 1 else None)
    for i, (need, name) in enumerate(data.RANKS):
        if score >= need:
            cur = name
            nxt = data.RANKS[i + 1] if i + 1 < len(data.RANKS) else None
    return cur, nxt


# ----------------------------------------------------------------------
#  KULLANICI
# ----------------------------------------------------------------------
def default_owned():
    return {key: [items[0]["id"]] for key, _, items in data.SHOP}


def default_active():
    return {key: items[0]["id"] for key, _, items in data.SHOP}


NAME_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789çğıöşüÇĞİÖŞÜ _-.@")


def validate_username(name):
    if not isinstance(name, str):
        raise ApiError(400, "Kullanıcı adı geçersiz.", "bad_username")
    name = " ".join(name.split())
    if len(name) < NAME_MIN:
        raise ApiError(400, f"Kullanıcı adı en az {NAME_MIN} karakter olmalı.", "bad_username")
    if len(name) > NAME_MAX:
        raise ApiError(400, f"Kullanıcı adı en fazla {NAME_MAX} karakter olabilir.", "bad_username")
    if not all(ch in NAME_CHARS for ch in name):
        raise ApiError(400, "Kullanıcı adında sadece harf (a-z, Türkçe harfler), rakam, boşluk ve _ - . @ kullanılabilir.", "bad_username")
    return name


def validate_password(pw):
    if not isinstance(pw, str) or len(pw) < PASS_MIN:
        raise ApiError(400, f"Şifre en az {PASS_MIN} karakter olmalı.", "bad_password")
    if len(pw) > PASS_MAX:
        raise ApiError(400, f"Şifre en fazla {PASS_MAX} karakter olabilir.", "bad_password")
    return pw


def user_by_name(name):
    if not isinstance(name, str):
        return None
    row = db().execute("SELECT * FROM users WHERE username_lc=?", (tr_lower(" ".join(name.split())),)).fetchone()
    return row


def user_by_id(uid):
    return db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()


def new_session(uid):
    token = secrets.token_urlsafe(32)
    t = now()
    db().execute("INSERT INTO sessions(token_hash,user_id,created,expires) VALUES(?,?,?,?)",
                 (sha256(token), uid, t, t + TOKEN_DAYS * 86400))
    db().execute("DELETE FROM sessions WHERE user_id=? AND token_hash NOT IN "
                 "(SELECT token_hash FROM sessions WHERE user_id=? ORDER BY created DESC LIMIT ?)",
                 (uid, uid, MAX_SESSIONS_PER_USER))
    return token


def is_admin(u):
    return tr_lower(u["username"]) in {tr_lower(a) for a in ADMINS}


def public_user(u, with_private=False):
    total_players = db().execute("SELECT COUNT(*) FROM users").fetchone()[0]
    rank = db().execute("SELECT COUNT(*) FROM users WHERE total_score>?", (u["total_score"],)).fetchone()[0] + 1
    name, nxt = rank_info(u["total_score"])
    out = {"username": u["username"], "total_score": u["total_score"], "best_score": u["best_score"],
           "title": name, "next_title": {"need": nxt[0], "name": nxt[1]} if nxt else None,
           "rank": rank, "total_players": total_players,
           "wins": u["wins"], "losses": u["losses"], "draws": u["draws"]}
    if with_private:
        out["is_admin"] = is_admin(u)
        out["gold"] = u["gold"]
        out["owned"] = json.loads(u["owned"])
        out["active"] = json.loads(u["active"])
        out["pending_friend_requests"] = db().execute(
            "SELECT COUNT(*) FROM friendships WHERE status='pending' AND requester!=? AND (a=? OR b=?)",
            (u["id"], u["id"], u["id"])).fetchone()[0]
        out["pending_duel_invites"] = db().execute(
            "SELECT COUNT(*) FROM duels WHERE status='pending' AND b_id=? AND created>?",
            (u["id"], now() - INVITE_TTL)).fetchone()[0]
    return out


# ----------------------------------------------------------------------
#  İSTEK BAĞLAMI
# ----------------------------------------------------------------------
class Ctx:
    def __init__(self, method, path, query, body, ip, token):
        self.method, self.path, self.query, self.body, self.ip, self.token = method, path, query, body, ip, token
        self.user = None
        self.admin = False

    def need_str(self, key, maxlen=200):
        v = self.body.get(key)
        if not isinstance(v, str) or not v or len(v) > maxlen:
            raise ApiError(400, "Geçersiz istek.", "bad_request")
        return v


ROUTES = {}


def route(method, path, auth=True, limit=None):
    """limit = (adet, saniye): IP başına bu yol için ek sınır."""
    def deco(fn):
        ROUTES[(method, path)] = (fn, auth, limit)
        return fn
    return deco


# ----------------------------------------------------------------------
#  HESAP
# ----------------------------------------------------------------------
def _lock_state(keys):
    t = now()
    with FAILS_LOCK:
        for k, limit in keys:
            n, first, until = FAILS.get(k, (0, 0, 0))
            if until > t:
                return int(until - t) + 1
    return 0


def _register_fail(ip, lc):
    t = now()
    with FAILS_LOCK:
        for k, limit, lock_for in (((ip, lc), 5, 300), (lc, 30, 900)):
            n, first, until = FAILS.get(k, (0, t, 0))
            if t - first > 900 and until < t:          # eski hataları unut: 15 dakikada 5 hata
                n, first = 0, t
            n += 1
            if n >= limit:
                FAILS[k] = (0, t, t + lock_for)
            else:
                FAILS[k] = (n, first, until)
        if len(FAILS) > 20000:
            for k in [k for k, (n, f, u) in FAILS.items() if u < t and t - f > 900]:
                FAILS.pop(k, None)


def _clear_fails(ip, lc):
    with FAILS_LOCK:
        FAILS.pop((ip, lc), None)


@route("POST", "/api/register", auth=False, limit=(40, 3600))
def h_register(c):
    name = validate_username(c.body.get("username"))
    pw = validate_password(c.body.get("password"))
    pw_hash = hash_pw(pw)           # kilidin dışında (yavaş işlem)
    with LOCK:
        if user_by_name(name):
            raise ApiError(409, "Bu kullanıcı adı zaten alınmış.", "name_taken")
        t = now()
        try:
            cur = db().execute(
                "INSERT INTO users(username,username_lc,pw_hash,created,last_seen,owned,active) VALUES(?,?,?,?,?,?,?)",
                (name, tr_lower(name), pw_hash, t, t, json.dumps(default_owned()), json.dumps(default_active())))
        except sqlite3.IntegrityError:
            raise ApiError(409, "Bu kullanıcı adı zaten alınmış.", "name_taken")
        uid = cur.lastrowid
        token = new_session(uid)
        olay("olay", "Yeni kayıt: %s (%s)" % (name, c.ip))
        return {"token": token, "user": public_user(user_by_id(uid), True)}


@route("POST", "/api/login", auth=False, limit=(100, 600))
def h_login(c):
    name = c.body.get("username")
    pw = c.body.get("password")
    if not isinstance(name, str) or not isinstance(pw, str) or not name or not pw or len(pw) > 200:
        raise ApiError(400, "Kullanıcı adı ve şifreyi gir.", "bad_request")
    lc = tr_lower(" ".join(name.split()))
    wait = _lock_state([((c.ip, lc), 5), (lc, 30)])
    if wait:
        raise ApiError(429, f"Çok fazla hatalı deneme. {wait} saniye sonra tekrar dene.", "locked")
    with LOCK:
        row = user_by_name(name)
    ok = check_pw(pw, row["pw_hash"] if row else _DUMMY_HASH)   # kullanıcı yoksa da aynı süre harcanır
    if not row or not ok:
        _register_fail(c.ip, lc)
        olay("olay", "Başarısız giriş: %s (%s)" % (lc[:40], c.ip))
        raise ApiError(401, "Kullanıcı adı veya şifre hatalı.", "bad_credentials")
    _clear_fails(c.ip, lc)
    if row["banned"]:
        olay("olay", "Engelli hesap girmeyi denedi: %s (%s)" % (row["username"], c.ip))
        raise ApiError(403, "Hesabın yönetici tarafından engellendi.", "banned")
    olay("olay", "Giriş: %s (%s)" % (row["username"], c.ip))
    with LOCK:
        token = new_session(row["id"])
        db().execute("UPDATE users SET last_seen=? WHERE id=?", (now(), row["id"]))
        return {"token": token, "user": public_user(user_by_id(row["id"]), True)}


@route("POST", "/api/logout")
def h_logout(c):
    with LOCK:
        db().execute("DELETE FROM sessions WHERE token_hash=?", (sha256(c.token),))
    return {"ok": True}


@route("GET", "/api/me")
def h_me(c):
    with LOCK:
        return {"user": public_user(c.user, True)}


@route("POST", "/api/delete_account", limit=(5, 600))
def h_delete_account(c):
    pw = c.body.get("password")
    if not isinstance(pw, str) or not pw or len(pw) > 200:
        raise ApiError(400, "Şifreni gir.", "bad_request")
    wait = _lock_state([((c.ip, "del:" + c.user["username_lc"]), 5)])
    if wait:
        raise ApiError(429, f"Çok fazla hatalı deneme. {wait} saniye sonra tekrar dene.", "locked")
    if not check_pw(pw, c.user["pw_hash"]):
        _register_fail(c.ip, "del:" + c.user["username_lc"])
        raise ApiError(403, "Şifre hatalı.", "bad_credentials")
    with LOCK:
        db().execute("DELETE FROM users WHERE id=?", (c.user["id"],))     # oyun/oturum/arkadaşlık/kapışma zincirleme silinir
    return {"ok": True}


# ----------------------------------------------------------------------
#  YÖNETİCİ MODU (şifreyle girilir; ayrıca ETIMOKART_ADMINS hesapları da yetkilidir)
# ----------------------------------------------------------------------
ADMIN_TOKENS = {}                 # sha256(token) -> bitiş zamanı (bellekte; servis yeniden başlayınca yönetici modundan çıkılır)
ADMIN_LOCK = threading.Lock()
DOWNLOAD_TICKETS = {}             # bilet -> (dosya adı, bitiş)  — AAB gibi yönetici dosyaları için 60 sn'lik tek kullanımlık bağlantı


def admin_token_ok(token):
    if not token:
        return False
    h, t = sha256(token), now()
    with ADMIN_LOCK:
        for k in [k for k, v in ADMIN_TOKENS.items() if v < t]:
            ADMIN_TOKENS.pop(k, None)
        return h in ADMIN_TOKENS


def _need_admin(c):
    if not getattr(c, "admin", False):
        raise ApiError(403, "Bu işlem için Yönetici modu gerekli.", "forbidden")


def _admin_log(c, msg):
    olay("yonetici", "%s (%s)" % (msg, c.ip))


def _admin_target(c):
    name = c.need_str("username", 40)
    u = user_by_name(name)
    if not u:
        raise ApiError(404, "Böyle bir oyuncu bulunamadı.", "no_user")
    return u


def _catalog():
    return {key: {"title": title, "items": [{"id": it["id"], "name": it["name"], "price": it["price"]} for it in items]}
            for key, title, items in data.SHOP}


def _shop_lookup(item_id):
    for key, _, items in data.SHOP:
        for i, it in enumerate(items):
            if it["id"] == item_id:
                return key, i, it
    return None


@route("POST", "/api/admin/login", auth=False, limit=(30, 600))
def h_admin_login(c):
    pw = c.body.get("password")
    if not isinstance(pw, str) or not pw or len(pw) > 200:
        raise ApiError(400, "Yönetici şifresini gir.", "bad_request")
    wait = _lock_state([((c.ip, "yonetici-modu"), 5)])
    if wait:
        raise ApiError(429, f"Çok fazla hatalı deneme. {wait} saniye sonra tekrar dene.", "locked")
    if not ADMIN_PASSWORD or not hmac.compare_digest(sha256(pw), sha256(ADMIN_PASSWORD)):
        _register_fail(c.ip, "yonetici-modu")
        olay("yonetici", "HATALI yönetici şifresi denemesi (%s)" % c.ip)
        raise ApiError(403, "Yönetici şifresi hatalı.", "bad_credentials")
    _clear_fails(c.ip, "yonetici-modu")
    token = secrets.token_urlsafe(32)
    with ADMIN_LOCK:
        ADMIN_TOKENS[sha256(token)] = now() + ADMIN_TOKEN_HOURS * 3600
    olay("yonetici", "Yönetici moduna giriş (%s)" % c.ip)
    return {"token": token, "expires_in": ADMIN_TOKEN_HOURS * 3600}


@route("POST", "/api/admin/logout", auth="admin")
def h_admin_logout(c):
    _need_admin(c)
    with ADMIN_LOCK:
        ADMIN_TOKENS.pop(sha256(c.token), None)
    olay("yonetici", "Yönetici modundan çıkış (%s)" % c.ip)
    return {"ok": True}


@route("GET", "/api/admin/stats", auth="admin", limit=(120, 60))
def h_admin_stats(c):
    _need_admin(c)
    with LOCK:
        q = lambda sql, a=(): db().execute(sql, a).fetchone()[0]
        return {"users": q("SELECT COUNT(*) FROM users"),
                "active_24h": q("SELECT COUNT(*) FROM users WHERE last_seen>?", (now() - 86400,)),
                "games": q("SELECT COUNT(*) FROM games"),
                "duels": q("SELECT COUNT(*) FROM duels"),
                "banned": q("SELECT COUNT(*) FROM users WHERE banned=1"),
                "total_gold": q("SELECT COALESCE(SUM(gold),0) FROM users"),
                "version": VERSION}


@route("GET", "/api/admin/users", auth="admin", limit=(120, 60))
def h_admin_users(c):
    _need_admin(c)
    search = tr_lower(c.query.get("q", [""])[0])[:40]
    with LOCK:
        rows = db().execute(
            "SELECT username,total_score,best_score,gold,wins,losses,draws,created,last_seen,banned FROM users "
            "WHERE username_lc LIKE ? ORDER BY last_seen DESC LIMIT 100", ("%" + search + "%",)).fetchall()
    return {"users": [dict(r) for r in rows]}


@route("GET", "/api/admin/user", auth="admin", limit=(120, 60))
def h_admin_user(c):
    _need_admin(c)
    u = user_by_name(c.query.get("username", [""])[0][:40])
    if not u:
        raise ApiError(404, "Böyle bir oyuncu bulunamadı.", "no_user")
    with LOCK:
        out = {k: u[k] for k in ("username", "total_score", "best_score", "gold", "wins", "losses", "draws", "created", "last_seen", "banned")}
        out["owned"] = json.loads(u["owned"])
        out["active"] = json.loads(u["active"])
        out["sessions"] = db().execute("SELECT COUNT(*) FROM sessions WHERE user_id=? AND expires>?", (u["id"], now())).fetchone()[0]
        out["title"] = rank_info(u["total_score"])[0]
    return {"user": out, "catalog": _catalog()}


@route("POST", "/api/admin/gold", auth="admin", limit=(120, 600))
def h_admin_gold(c):
    _need_admin(c)
    u = _admin_target(c)
    amount = c.body.get("amount")
    if not isinstance(amount, int) or isinstance(amount, bool) or not -100000 <= amount <= 100000:
        raise ApiError(400, "Miktar -100000 ile 100000 arasında tam sayı olmalı.", "bad_request")
    with LOCK:
        new_gold = max(0, u["gold"] + amount)
        db().execute("UPDATE users SET gold=? WHERE id=?", (new_gold, u["id"]))
    _admin_log(c, "Altın: %s %+d → %d" % (u["username"], amount, new_gold))
    return {"ok": True, "gold": new_gold, "message": f"{u['username']} altını: {new_gold}"}


@route("POST", "/api/admin/score", auth="admin", limit=(120, 600))
def h_admin_score(c):
    """Toplam puanı artırır/düşürür (puan kırma): {username, amount} ya da kesin değer için {username, set}."""
    _need_admin(c)
    u = _admin_target(c)
    amount, setv = c.body.get("amount"), c.body.get("set")
    for v in (amount, setv):
        if v is not None and (not isinstance(v, int) or isinstance(v, bool) or not -10_000_000 <= v <= 10_000_000):
            raise ApiError(400, "Puan tam sayı olmalı.", "bad_request")
    if (amount is None) == (setv is None):
        raise ApiError(400, "Ya 'amount' ya da 'set' ver.", "bad_request")
    with LOCK:
        new = max(0, setv if setv is not None else u["total_score"] + amount)
        db().execute("UPDATE users SET total_score=? WHERE id=?", (new, u["id"]))
        _LB_CACHE["t"] = 0
    _admin_log(c, "Puan: %s %d → %d" % (u["username"], u["total_score"], new))
    return {"ok": True, "total_score": new, "message": f"{u['username']} toplam puanı: {new}"}


@route("POST", "/api/admin/item", auth="admin", limit=(120, 600))
def h_admin_item(c):
    """Eşya verir/alır: {username, item_id, action: "give"|"take"}."""
    _need_admin(c)
    u = _admin_target(c)
    action = c.body.get("action")
    if action not in ("give", "take"):
        raise ApiError(400, "action 'give' ya da 'take' olmalı.", "bad_request")
    found = _shop_lookup(c.need_str("item_id", 60))
    if not found:
        raise ApiError(404, "Böyle bir eşya yok.", "no_item")
    key, idx, it = found
    with LOCK:
        owned, active = json.loads(u["owned"]), json.loads(u["active"])
        lst = owned.setdefault(key, [])
        if action == "give":
            if it["id"] in lst:
                raise ApiError(409, "Oyuncu bu eşyaya zaten sahip.", "already_owned")
            lst.append(it["id"])
            msg = f"{u['username']} oyuncusuna «{it['name']}» verildi."
        else:
            if idx == 0:
                raise ApiError(400, "Varsayılan (ücretsiz) eşya geri alınamaz.", "bad_request")
            if it["id"] not in lst:
                raise ApiError(409, "Oyuncuda bu eşya yok.", "not_owned")
            lst.remove(it["id"])
            if active.get(key) == it["id"]:
                active[key] = default_active()[key]
            msg = f"{u['username']} oyuncusundan «{it['name']}» alındı."
        db().execute("UPDATE users SET owned=?, active=? WHERE id=?", (json.dumps(owned), json.dumps(active), u["id"]))
    _admin_log(c, "Eşya %s: %s ← %s" % (action, u["username"], it["id"]))
    return {"ok": True, "owned": owned, "active": active, "message": msg}


@route("POST", "/api/admin/ban", auth="admin", limit=(120, 600))
def h_admin_ban(c):
    """Hesabı engeller/engeli kaldırır: {username, banned: true|false}. Engellenenin oturumları kapanır."""
    _need_admin(c)
    u = _admin_target(c)
    banned = c.body.get("banned")
    if not isinstance(banned, bool):
        raise ApiError(400, "banned true/false olmalı.", "bad_request")
    with LOCK:
        db().execute("UPDATE users SET banned=? WHERE id=?", (1 if banned else 0, u["id"]))
        if banned:
            db().execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))
        _LB_CACHE["t"] = 0
    _admin_log(c, "%s: %s" % ("ENGEL" if banned else "Engel kaldırıldı", u["username"]))
    return {"ok": True, "message": f"{u['username']} {'engellendi' if banned else 'engeli kaldırıldı'}."}


@route("POST", "/api/admin/reset_password", auth="admin", limit=(60, 600))
def h_admin_reset_password(c):
    _need_admin(c)
    u = _admin_target(c)
    pw = c.need_str("new_password", PASS_MAX)
    validate_password(pw)
    with LOCK:
        db().execute("UPDATE users SET pw_hash=? WHERE id=?", (hash_pw(pw), u["id"]))
        db().execute("DELETE FROM sessions WHERE user_id=?", (u["id"],))    # eski oturumlar kapanır
    _admin_log(c, "Şifre sıfırlandı: %s" % u["username"])
    return {"ok": True, "message": f"{u['username']} için yeni şifre ayarlandı."}


@route("POST", "/api/admin/delete_user", auth="admin", limit=(60, 600))
def h_admin_delete_user(c):
    _need_admin(c)
    u = _admin_target(c)
    if c.user is not None and u["id"] == c.user["id"]:
        raise ApiError(400, "Kendi hesabını burada silemezsin.", "self")
    with LOCK:
        db().execute("DELETE FROM users WHERE id=?", (u["id"],))
        _LB_CACHE["t"] = 0
    _admin_log(c, "Oyuncu SİLİNDİ: %s" % u["username"])
    return {"ok": True, "message": f"{u['username']} silindi."}


@route("GET", "/api/admin/logs", auth="admin", limit=(120, 60))
def h_admin_logs(c):
    """Sunucu günlüğü. ?kind=hepsi|olay|yonetici|erisim|hata  &n=satır sayısı (en çok 1000)  &q=süzgeç metni"""
    _need_admin(c)
    kind = c.query.get("kind", ["hepsi"])[0]
    if kind not in ("hepsi", "olay", "yonetici", "erisim", "hata"):
        raise ApiError(400, "Geçersiz tür.", "bad_request")
    try:
        n = max(1, min(1000, int(c.query.get("n", ["300"])[0])))
    except ValueError:
        n = 300
    q = c.query.get("q", [""])[0][:60].lower()
    with RING_LOCK:
        items = sorted(list(RING) + (list(RING_ACCESS) if kind == "erisim" else []), key=lambda x: x[0])
    lines = []
    for t, k, msg in items:
        if kind != "hepsi" and k != kind:
            continue
        line = "%s [%s] %s" % (time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)), k, msg)
        if q and q not in line.lower():
            continue
        lines.append(line)
    out = {"lines": lines[-n:], "kind": kind}
    if kind in ("hepsi", "hata"):        # son hata ayrıntıları (hata.log kuyruğu: satır numaralı izler)
        try:
            with open(ERROR_LOG, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 20000))
                out["error_log_tail"] = f.read().decode("utf-8", "replace").splitlines()[-120:]
        except OSError:
            out["error_log_tail"] = []
    return out


# ----------------------------------------------------------------------
#  İNDİRMELER (APK herkese açık; AAB yalnızca yönetici modunda)
# ----------------------------------------------------------------------
def _list_downloads(include_admin):
    out = []
    try:
        names = sorted(os.listdir(DOWNLOAD_DIR))
    except OSError:
        return out
    for name in names:
        low = name.lower()
        admin_only = low.endswith(ADMIN_ONLY_EXT)
        if name.startswith("."):
            continue
        if admin_only and not include_admin:
            continue
        p = os.path.join(DOWNLOAD_DIR, name)
        if os.path.isfile(p) and not os.path.islink(p):
            out.append({"name": name, "size": os.path.getsize(p), "admin_only": admin_only})
    return out


@route("GET", "/api/downloads", auth=False, limit=(120, 60))
def h_downloads(c):
    return {"files": _list_downloads(False)}


@route("GET", "/api/admin/downloads", auth="admin", limit=(120, 60))
def h_admin_downloads(c):
    _need_admin(c)
    return {"files": _list_downloads(True)}


@route("POST", "/api/admin/download_ticket", auth="admin", limit=(60, 600))
def h_admin_download_ticket(c):
    """Yönetici dosyası için 60 sn geçerli, tek kullanımlık indirme bağlantısı üretir."""
    _need_admin(c)
    name = c.need_str("name", 200)
    if not any(f["name"] == name for f in _list_downloads(True)):
        raise ApiError(404, "Dosya bulunamadı.", "not_found")
    t = now()
    with ADMIN_LOCK:
        for k in [k for k, v in DOWNLOAD_TICKETS.items() if v[1] < t]:
            DOWNLOAD_TICKETS.pop(k, None)
        ticket = secrets.token_urlsafe(24)
        DOWNLOAD_TICKETS[ticket] = (name, t + 60)
    return {"url": "/api/download/%s?t=%s" % (urllib.parse.quote(name), ticket)}


def _use_ticket(ticket, name):
    t = now()
    with ADMIN_LOCK:
        v = DOWNLOAD_TICKETS.pop(ticket, None)
    return bool(v) and v[0] == name and v[1] >= t


# ----------------------------------------------------------------------
#  OYUN (sunucu yönetimli)
# ----------------------------------------------------------------------
def _new_id():
    return secrets.token_hex(12)


def _game_row(c, gid):
    if not isinstance(gid, str) or len(gid) > 40:
        raise ApiError(400, "Geçersiz istek.", "bad_request")
    g = db().execute("SELECT * FROM games WHERE id=? AND user_id=?", (gid, c.user["id"])).fetchone()
    if not g:
        raise ApiError(404, "Oyun bulunamadı.", "no_game")
    if g["status"] != "active":
        raise ApiError(409, "Bu oyun bitti.", "game_over")
    return g


def _word_payload(g, pool=None, hint_used=None):
    pool = json.loads(g["pool"]) if pool is None else pool
    steps = WORDS[g["level"]][g["cur"]]
    hint = g["hint_used"] if hint_used is None else hint_used
    shown = steps[:-1] if hint else steps[:1]
    return {"id": g["cur"] + 1, "shown": shown, "can_hint": (not hint) and len(steps) > 2,
            "remaining": len(pool) + 1}


def _finish_game(g, reason, answer=None):
    """Oyunu bitirir, puanı kullanıcıya İŞLER (tek sefer). Özeti döndürür."""
    u = user_by_id(g["user_id"])
    t = now()
    old_title = rank_info(u["total_score"])[0]
    gain = max(0, g["score"])
    capped = False
    if DAILY_SCORE_CAP > 0:                         # 24 saatte en çok DAILY_SCORE_CAP puan eklenir (bot/kasma sınırı)
        used = db().execute("SELECT COALESCE(SUM(gain),0) FROM games WHERE user_id=? AND status='finished' AND finished_at>?",
                            (u["id"], t - 86400)).fetchone()[0]
        room = max(0, DAILY_SCORE_CAP - used)
        if gain > room:
            gain, capped = room, True
    total = u["total_score"] + gain
    record = g["score"] > u["best_score"]
    best = g["score"] if record else u["best_score"]
    db().execute("UPDATE users SET total_score=?, best_score=? WHERE id=?", (total, best, u["id"]))
    new_title = rank_info(total)[0]
    summary = {"score": g["score"], "gold": g["gold"], "correct": g["correct"], "wrong": g["wrong"],
               "best": best, "total": total, "record": bool(record and g["score"] > 0),
               "rank_up": new_title if new_title != old_title else None, "reason": reason,
               "gain": gain, "capped": capped}
    if capped:
        summary["note"] = "Günlük puan sınırına ulaştın; kalan puanlar toplama eklenmedi."
    if answer:
        summary["answer"] = answer
    db().execute("UPDATE games SET status='finished', summary=?, gain=?, finished_at=? WHERE id=?",
                 (json.dumps(summary), gain, t, g["id"]))
    return summary


def _pick_next(g, pool):
    """Havuzdan sıradaki kelimeyi seçer. Havuz bittiyse None."""
    if not pool:
        return None
    return pool.pop(0)


@route("POST", "/api/game/start", limit=(60, 600))
def h_game_start(c):
    level = c.body.get("level")
    lives_enabled = bool(c.body.get("lives", True))
    if level not in LEVELS:
        raise ApiError(400, "Geçersiz seviye.", "bad_level")
    with LOCK:
        # açık kalmış eski oyunları bitir (puanı sunucu işler)
        for g in db().execute("SELECT * FROM games WHERE user_id=? AND status='active'", (c.user["id"],)).fetchall():
            _finish_game(g, "Yeni oyun başlatıldı.")
        order = list(range(len(WORDS[level])))
        random.shuffle(order)
        cur = order.pop(0)
        gid, t = _new_id(), now()
        db().execute(
            "INSERT INTO games(id,user_id,level,lives_enabled,lives,pool,cur,issued,last_action) VALUES(?,?,?,?,?,?,?,?,?)",
            (gid, c.user["id"], level, 1 if lives_enabled else 0, data.LIVES[level], json.dumps(order), cur, t, t))
        g = db().execute("SELECT * FROM games WHERE id=?", (gid,)).fetchone()
        return {"game_id": gid, "level": level, "lives_enabled": lives_enabled, "lives": g["lives"],
                "score": 0, "gold": 0, "word": _word_payload(g, order)}


def _too_fast(g):
    t = now()
    if t - g["issued"] < MIN_FIRST_GUESS or t - g["last_action"] < MIN_GUESS_GAP:
        raise ApiError(429, "Çok hızlı! Biraz bekle.", "too_fast")


def _advance(g, pool):
    """Sıradaki kelime dizini; havuz bittiyse None."""
    return _pick_next(g, pool)


@route("POST", "/api/game/guess", limit=(120, 60))
def h_game_guess(c):
    guess = c.body.get("guess")
    if not isinstance(guess, str) or len(guess) > 60:
        raise ApiError(400, "Geçersiz istek.", "bad_request")
    with LOCK:
        g = _game_row(c, c.body.get("game_id"))
        _too_fast(g)
        guess_lc = tr_lower(guess)
        if not guess_lc:
            return {"result": "empty"}
        steps = WORDS[g["level"]][g["cur"]]
        pool = json.loads(g["pool"])
        t = now()
        level = g["level"]
        if guess_lc == tr_lower(steps[-1]):
            correct = g["correct"] + 1
            earned = 0
            if level == "kolay":
                earned = 10 if correct % 2 == 0 else 0
            elif level == "orta":
                earned = 10
            else:
                earned = 20
            score, gold = g["score"] + data.POINTS_CORRECT, g["gold"] + earned
            if earned:
                db().execute("UPDATE users SET gold=gold+? WHERE id=?", (earned, c.user["id"]))
            nxt = _advance(g, pool)
            if nxt is None:
                db().execute("UPDATE games SET score=?,gold=?,correct=?,last_action=? WHERE id=?",
                             (score, gold, correct, t, g["id"]))
                g = db().execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
                summary = _finish_game(g, "Tebrikler! Bu seviyedeki tüm kelimeleri tamamladın!")
                return {"result": "correct", "gold": earned, "score": score, "lives": g["lives"],
                        "finished": True, "summary": summary, "word": None}
            db().execute("UPDATE games SET score=?,gold=?,correct=?,pool=?,cur=?,hint_used=0,issued=?,last_action=? WHERE id=?",
                         (score, gold, correct, json.dumps(pool), nxt, t, t, g["id"]))
            g = db().execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
            return {"result": "correct", "gold": earned, "score": score, "lives": g["lives"],
                    "finished": False, "word": _word_payload(g, pool)}
        # yanlış
        penalty = data.WRONG_PENALTY[level]
        score, wrong = g["score"] - penalty, g["wrong"] + 1
        lives = g["lives"]
        if g["lives_enabled"]:
            lives -= 1
        db().execute("UPDATE games SET score=?,wrong=?,lives=?,last_action=? WHERE id=?",
                     (score, wrong, lives, t, g["id"]))
        g = db().execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
        if g["lives_enabled"] and lives <= 0:
            summary = _finish_game(g, f"Canların bitti! Doğru cevap: {steps[-1]}", steps[-1])
            return {"result": "gameover", "penalty": penalty, "score": score, "lives": 0,
                    "answer": steps[-1], "finished": True, "summary": summary}
        return {"result": "wrong", "penalty": penalty, "score": score, "lives": lives, "finished": False}


@route("POST", "/api/game/hint", limit=(120, 60))
def h_game_hint(c):
    with LOCK:
        g = _game_row(c, c.body.get("game_id"))
        _too_fast(g)
        steps = WORDS[g["level"]][g["cur"]]
        if g["hint_used"] or len(steps) <= 2:
            raise ApiError(409, "Bu kelime için ipucu kullanılamaz.", "no_hint")
        score = g["score"] - data.POINTS_HINT
        db().execute("UPDATE games SET hint_used=1, score=?, last_action=? WHERE id=?", (score, now(), g["id"]))
        g = db().execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
        return {"score": score, "word": _word_payload(g)}


@route("POST", "/api/game/reveal", limit=(120, 60))
def h_game_reveal(c):
    with LOCK:
        g = _game_row(c, c.body.get("game_id"))
        _too_fast(g)
        steps = WORDS[g["level"]][g["cur"]]
        pool = json.loads(g["pool"])
        t = now()
        score = g["score"] - data.POINTS_REVEAL
        lives = g["lives"] - 1 if g["lives_enabled"] else g["lives"]
        db().execute("UPDATE games SET score=?,lives=?,last_action=? WHERE id=?", (score, lives, t, g["id"]))
        g = db().execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
        if g["lives_enabled"] and lives <= 0:
            summary = _finish_game(g, f"Canların bitti! Doğru cevap: {steps[-1]}", steps[-1])
            return {"result": "gameover", "answer": steps[-1], "score": score, "lives": 0,
                    "finished": True, "summary": summary}
        nxt = _advance(g, pool)
        if nxt is None:
            summary = _finish_game(g, "Tebrikler! Bu seviyedeki tüm kelimeleri tamamladın!")
            return {"result": "revealed", "answer": steps[-1], "score": score, "lives": lives,
                    "finished": True, "summary": summary, "word": None}
        db().execute("UPDATE games SET pool=?,cur=?,hint_used=0,issued=?,last_action=? WHERE id=?",
                     (json.dumps(pool), nxt, t, t, g["id"]))
        g = db().execute("SELECT * FROM games WHERE id=?", (g["id"],)).fetchone()
        return {"result": "revealed", "answer": steps[-1], "score": score, "lives": lives,
                "finished": False, "word": _word_payload(g, pool)}


@route("POST", "/api/game/finish", limit=(60, 600))
def h_game_finish(c):
    gid = c.body.get("game_id")
    if not isinstance(gid, str) or len(gid) > 40:
        raise ApiError(400, "Geçersiz istek.", "bad_request")
    with LOCK:
        g = db().execute("SELECT * FROM games WHERE id=? AND user_id=?", (gid, c.user["id"])).fetchone()
        if not g:
            raise ApiError(404, "Oyun bulunamadı.", "no_game")
        if g["status"] == "finished":                       # tekrar çağrılırsa aynı özet döner, puan bir daha eklenmez
            return {"summary": json.loads(g["summary"] or "{}")}
        return {"summary": _finish_game(g, "Oyun sonlandırıldı.")}


# ----------------------------------------------------------------------
#  SIRALAMA TABLOSU
# ----------------------------------------------------------------------
_LB_CACHE = {"t": 0, "rows": []}


@route("GET", "/api/leaderboard", auth=False, limit=(120, 60))
def h_leaderboard(c):
    with LOCK:
        if now() - _LB_CACHE["t"] > 10:
            rows = db().execute(
                "SELECT username,total_score,best_score,wins FROM users ORDER BY total_score DESC, username_lc ASC LIMIT 100"
            ).fetchall()
            _LB_CACHE["rows"] = [dict(r) for r in rows]
            _LB_CACHE["t"] = now()
        return _LB_CACHE["rows"]


# ----------------------------------------------------------------------
#  MAĞAZA
# ----------------------------------------------------------------------
def _find_item(item_id):
    for key, title, items in data.SHOP:
        for it in items:
            if it["id"] == item_id:
                return key, it
    return None, None


@route("GET", "/api/shop")
def h_shop(c):
    with LOCK:
        u = user_by_id(c.user["id"])
        owned, active = json.loads(u["owned"]), json.loads(u["active"])
        cats = []
        for key, title, items in data.SHOP:
            cats.append({"key": key, "title": title, "items": [
                {**it, "owned": it["id"] in owned.get(key, []), "active": active.get(key) == it["id"]} for it in items]})
        return {"gold": u["gold"], "categories": cats}


def _shop_item_from_body(c):
    item_id = c.body.get("item_id")
    if not isinstance(item_id, str) or len(item_id) > 40:
        raise ApiError(400, "Geçersiz istek.", "bad_request")
    key, item = _find_item(item_id)
    if not item:
        raise ApiError(404, "Böyle bir ürün yok.", "no_item")
    return key, item


@route("POST", "/api/shop/buy", limit=(60, 600))
def h_shop_buy(c):
    key, item = _shop_item_from_body(c)
    with LOCK:
        u = user_by_id(c.user["id"])
        owned, active = json.loads(u["owned"]), json.loads(u["active"])
        if item["id"] in owned.get(key, []):
            raise ApiError(409, "Bu ürüne zaten sahipsin.", "already_owned")
        if u["gold"] < item["price"]:
            raise ApiError(402, f"Yetersiz altın: {item['price']} gerekli, sende {u['gold']} var.", "no_gold")
        owned.setdefault(key, []).append(item["id"])
        active[key] = item["id"]
        db().execute("UPDATE users SET gold=gold-?, owned=?, active=? WHERE id=?",
                     (item["price"], json.dumps(owned), json.dumps(active), u["id"]))
        return {"message": f"'{item['name']}' satın alındı ve kullanılıyor.", "user": public_user(user_by_id(u["id"]), True)}


@route("POST", "/api/shop/equip", limit=(120, 600))
def h_shop_equip(c):
    key, item = _shop_item_from_body(c)
    with LOCK:
        u = user_by_id(c.user["id"])
        owned, active = json.loads(u["owned"]), json.loads(u["active"])
        if item["id"] not in owned.get(key, []):
            raise ApiError(403, "Bu ürüne sahip değilsin.", "not_owned")
        active[key] = item["id"]
        db().execute("UPDATE users SET active=? WHERE id=?", (json.dumps(active), u["id"]))
        return {"message": f"'{item['name']}' kullanılıyor.", "user": public_user(user_by_id(u["id"]), True)}


# ----------------------------------------------------------------------
#  ARKADAŞLAR
# ----------------------------------------------------------------------
def _pair(x, y):
    return (x, y) if x < y else (y, x)


def _friendship(x, y):
    a, b = _pair(x, y)
    return db().execute("SELECT * FROM friendships WHERE a=? AND b=?", (a, b)).fetchone()


def _target_user(c):
    name = c.body.get("username")
    if not isinstance(name, str) or not name or len(name) > 60:
        raise ApiError(400, "Kullanıcı adı gir.", "bad_request")
    other = user_by_name(" ".join(name.split()))
    if not other:
        raise ApiError(404, "Böyle bir oyuncu bulunamadı.", "no_user")
    if other["id"] == c.user["id"]:
        raise ApiError(400, "Kendini arkadaş ekleyemezsin.", "self")
    return other


def _friend_entry(u):
    return {"username": u["username"], "total_score": u["total_score"], "title": rank_info(u["total_score"])[0],
            "online": now() - u["last_seen"] < 90, "wins": u["wins"], "losses": u["losses"]}


@route("GET", "/api/friends")
def h_friends(c):
    me = c.user["id"]
    with LOCK:
        rows = db().execute("SELECT * FROM friendships WHERE a=? OR b=?", (me, me)).fetchall()
        friends, incoming, outgoing = [], [], []
        for r in rows:
            other = user_by_id(r["b"] if r["a"] == me else r["a"])
            if not other:
                continue
            e = _friend_entry(other)
            if r["status"] == "accepted":
                friends.append(e)
            elif r["requester"] == me:
                outgoing.append(e)
            else:
                incoming.append(e)
        friends.sort(key=lambda e: (not e["online"], tr_lower(e["username"])))
        return {"friends": friends, "incoming": incoming, "outgoing": outgoing}


@route("POST", "/api/friends/request", limit=(40, 600))
def h_friend_request(c):
    other = _target_user(c)
    me = c.user["id"]
    with LOCK:
        fr = _friendship(me, other["id"])
        if fr:
            if fr["status"] == "accepted":
                raise ApiError(409, "Zaten arkadaşsınız.", "already_friends")
            if fr["requester"] == me:
                raise ApiError(409, "İstek zaten gönderilmiş.", "already_sent")
            db().execute("UPDATE friendships SET status='accepted' WHERE a=? AND b=?", _pair(me, other["id"]))
            return {"status": "accepted", "message": f"{other['username']} ile arkadaş oldunuz!"}
        n = db().execute("SELECT COUNT(*) FROM friendships WHERE requester=? AND status='pending'", (me,)).fetchone()[0]
        if n >= MAX_PENDING:
            raise ApiError(429, "Çok fazla bekleyen isteğin var.", "too_many")
        a, b = _pair(me, other["id"])
        db().execute("INSERT INTO friendships(a,b,requester,status,created) VALUES(?,?,?,'pending',?)", (a, b, me, now()))
        return {"status": "pending", "message": f"{other['username']} adlı oyuncuya istek gönderildi."}


@route("POST", "/api/friends/accept", limit=(60, 600))
def h_friend_accept(c):
    other = _target_user(c)
    me = c.user["id"]
    with LOCK:
        fr = _friendship(me, other["id"])
        if not fr or fr["status"] != "pending" or fr["requester"] == me:
            raise ApiError(404, "Bu oyuncudan bekleyen istek yok.", "no_request")
        n = db().execute("SELECT COUNT(*) FROM friendships WHERE status='accepted' AND (a=? OR b=?)", (me, me)).fetchone()[0]
        if n >= MAX_FRIENDS:
            raise ApiError(409, "Arkadaş listesi dolu.", "too_many")
        db().execute("UPDATE friendships SET status='accepted' WHERE a=? AND b=?", _pair(me, other["id"]))
        return {"message": f"{other['username']} ile arkadaş oldunuz!"}


@route("POST", "/api/friends/decline", limit=(60, 600))
def h_friend_decline(c):
    other = _target_user(c)
    me = c.user["id"]
    with LOCK:
        fr = _friendship(me, other["id"])
        if not fr or fr["status"] != "pending":
            raise ApiError(404, "Bu oyuncudan bekleyen istek yok.", "no_request")
        db().execute("DELETE FROM friendships WHERE a=? AND b=?", _pair(me, other["id"]))
        return {"message": "İstek kaldırıldı."}


@route("POST", "/api/friends/remove", limit=(60, 600))
def h_friend_remove(c):
    other = _target_user(c)
    with LOCK:
        db().execute("DELETE FROM friendships WHERE a=? AND b=?", _pair(c.user["id"], other["id"]))
        return {"message": "Arkadaşlıktan çıkarıldı."}


# ----------------------------------------------------------------------
#  CANLI KAPIŞMA  (istemci ~1 sn'de bir /api/duel/state çağırır)
# ----------------------------------------------------------------------
def _side(d, uid):
    return "a" if d["a_id"] == uid else "b"


def _duel_for(c, duel_id):
    if not isinstance(duel_id, int) or isinstance(duel_id, bool) or not (0 < duel_id < 2 ** 62):
        raise ApiError(400, "Geçersiz istek.", "bad_request")
    d = db().execute("SELECT * FROM duels WHERE id=?", (duel_id,)).fetchone()
    if not d or c.user["id"] not in (d["a_id"], d["b_id"]):
        raise ApiError(404, "Kapışma bulunamadı.", "no_duel")
    return d


def _finish_duel(d, winner_side, reason=None):
    """winner_side: 'a' | 'b' | None (berabere). Altın ve istatistikleri işler.
    reason: None (normal bitiş) | 'forfeit' (çekilme/ayrılma) | 'abandoned' (iki taraf da yok)."""
    t = now()
    a, b = d["a_id"], d["b_id"]
    played = len(json.loads(d["log"]))
    enough = played >= min(MIN_ROUNDS_FOR_REWARD, DUEL_ROUNDS)

    def reward(uid, kind):
        cnt = db().execute(
            "SELECT COUNT(*) FROM duels WHERE finished>? AND status='finished' AND ((a_id=? AND reward_a>0) OR (b_id=? AND reward_b>0))",
            (t - 86400, uid, uid)).fetchone()[0]
        return DUEL_GOLD[kind] if cnt < DUEL_REWARD_PER_DAY else 0

    if reason == "abandoned":                      # iki taraf da yok: istatistik ve ödül yok
        kinds = {a: None, b: None}
    elif winner_side is None:
        kinds = {a: "draw", b: "draw"}
    elif winner_side == "a":
        kinds = {a: "win", b: "lose"}
    else:
        kinds = {a: "lose", b: "win"}
    if reason == "forfeit" and not enough:         # çok erken çekilme: kazanana galibiyet/altın yazılmaz (kasma engeli)
        for uid in (a, b):
            if kinds[uid] == "win":
                kinds[uid] = None
    gold = {a: 0, b: 0}
    for uid, kind in kinds.items():
        if kind is None:
            continue
        if reason == "forfeit" and (kind == "lose" or not enough):   # çekilen altın alamaz
            continue
        gold[uid] = reward(uid, kind)
    winner_id = a if winner_side == "a" else b if winner_side == "b" else None
    db().execute("UPDATE duels SET status='finished', finished=?, winner=?, reward_a=?, reward_b=? WHERE id=?",
                 (t, winner_id, gold[a], gold[b], d["id"]))
    for uid, kind in kinds.items():
        if kind is None:
            continue
        col = {"win": "wins", "lose": "losses", "draw": "draws"}[kind]
        db().execute(f"UPDATE users SET {col}={col}+1, gold=gold+? WHERE id=?", (gold[uid], uid))


def _tick(d):
    """Zamana bağlı durum geçişlerini uygular (süre bitti, sıradaki tur, çekilme...)."""
    for _ in range(DUEL_ROUNDS * 3 + 5):          # güvenlik: sonsuz döngü olmasın
        t = now()
        if d["status"] == "pending":
            if t - d["created"] > INVITE_TTL:
                db().execute("UPDATE duels SET status='expired' WHERE id=?", (d["id"],))
            return db().execute("SELECT * FROM duels WHERE id=?", (d["id"],)).fetchone()
        if d["status"] != "active":
            return d
        # çekilme: bir tarafın haber vermemesi
        stale_a = t - d["seen_a"] > FORFEIT_SECONDS
        stale_b = t - d["seen_b"] > FORFEIT_SECONDS
        if stale_a and stale_b:
            _finish_duel(d, None, "abandoned")
        elif stale_a:
            _finish_duel(d, "b", "forfeit")
        elif stale_b:
            _finish_duel(d, "a", "forfeit")
        else:
            changed = False
            if d["round_ended"] is None and t >= d["round_started"] + ROUND_SECONDS:
                log = json.loads(d["log"])
                steps = WORDS[d["level"]][json.loads(d["words"])[d["round"]]]
                log.append({"answer": steps[-1], "winner": None})
                db().execute("UPDATE duels SET round_ended=?, log=? WHERE id=?",
                             (d["round_started"] + ROUND_SECONDS, json.dumps(log), d["id"]))
                changed = True
            else:
                ended = d["round_ended"]
                if ended is not None and t >= ended + BETWEEN_SECONDS:
                    if d["round"] + 1 >= DUEL_ROUNDS:
                        w = "a" if d["score_a"] > d["score_b"] else "b" if d["score_b"] > d["score_a"] else None
                        _finish_duel(d, w)
                    else:
                        db().execute("UPDATE duels SET round=round+1, round_started=?, round_ended=NULL, lock_a=0, lock_b=0 WHERE id=?",
                                     (ended + BETWEEN_SECONDS, d["id"]))
                        changed = True
                    if not changed:
                        d = db().execute("SELECT * FROM duels WHERE id=?", (d["id"],)).fetchone()
                        continue
            if not changed:
                return d
        d = db().execute("SELECT * FROM duels WHERE id=?", (d["id"],)).fetchone()
        if d["status"] != "active":
            return d
    return d


def _duel_view(d, uid):
    t = now()
    me = _side(d, uid)
    opp = "b" if me == "a" else "a"
    opp_id = d["b_id"] if me == "a" else d["a_id"]
    opp_user = user_by_id(opp_id)
    view = {"id": d["id"], "status": d["status"], "level": d["level"], "total": DUEL_ROUNDS,
            "round": d["round"] + 1, "me": user_by_id(uid)["username"],
            "opponent": opp_user["username"] if opp_user else "?",
            "my_score": d[f"score_{me}"], "opp_score": d[f"score_{opp}"], "server_time": t,
            "log": json.loads(d["log"])}
    if d["status"] == "pending":
        view["phase"] = "pending"
        view["invited_by_me"] = (me == "a")
        view["expires_in"] = max(0.0, INVITE_TTL - (t - d["created"]))
    elif d["status"] == "active":
        if t < d["round_started"]:
            view["phase"] = "countdown"
            view["starts_in"] = d["round_started"] - t
        elif d["round_ended"] is None:
            view["phase"] = "round"
            idx = json.loads(d["words"])[d["round"]]
            view["word"] = {"id": idx + 1, "shown": WORDS[d["level"]][idx][:1]}
            view["time_left"] = max(0.0, ROUND_SECONDS - (t - d["round_started"]))
            view["locked_for"] = max(0.0, d[f"lock_{me}"] - t)
        else:
            view["phase"] = "between"
            view["next_in"] = max(0.0, d["round_ended"] + BETWEEN_SECONDS - t)
            last = view["log"][-1] if view["log"] else {}
            view["last"] = {"answer": last.get("answer"),
                            "winner": ("me" if last.get("winner") == me else "opp" if last.get("winner") == opp else None)}
    else:
        view["phase"] = d["status"]       # finished | declined | expired | cancelled
        if d["status"] == "finished":
            view["result"] = ("draw" if d["winner"] is None else "win" if d["winner"] == uid else "lose")
            view["gold"] = d[f"reward_{me}"]
    return view


def _load_duel(c, duel_id, touch=True):
    """Kapışmayı yükler, 'görüldü' damgasını yazar ve zaman geçişlerini uygular."""
    d = _duel_for(c, duel_id)
    if touch and d["status"] == "active":
        db().execute(f"UPDATE duels SET seen_{_side(d, c.user['id'])}=? WHERE id=?", (now(), d["id"]))
        d = db().execute("SELECT * FROM duels WHERE id=?", (d["id"],)).fetchone()
    return _tick(d)


def _has_active_duel(uid):
    return db().execute("SELECT 1 FROM duels WHERE status='active' AND (a_id=? OR b_id=?)", (uid, uid)).fetchone() is not None


@route("POST", "/api/duel/invite", limit=(30, 600))
def h_duel_invite(c):
    other = _target_user(c)
    level = c.body.get("level")
    if level not in LEVELS:
        raise ApiError(400, "Geçersiz seviye.", "bad_level")
    me = c.user["id"]
    with LOCK:
        fr = _friendship(me, other["id"])
        if not fr or fr["status"] != "accepted":
            raise ApiError(403, "Sadece arkadaşlarına meydan okuyabilirsin.", "not_friends")
        if _has_active_duel(me):
            raise ApiError(409, "Devam eden bir kapışman var.", "busy")
        if _has_active_duel(other["id"]):
            raise ApiError(409, f"{other['username']} şu an başka bir kapışmada.", "opp_busy")
        # eski bekleyen davetlerimi iptal et
        db().execute("UPDATE duels SET status='cancelled' WHERE a_id=? AND status='pending'", (me,))
        ids = list(range(len(WORDS[level])))
        words = random.sample(ids, DUEL_ROUNDS)
        t = now()
        cur = db().execute(
            "INSERT INTO duels(a_id,b_id,level,status,created,words,seen_a,seen_b) VALUES(?,?,?,'pending',?,?,?,?)",
            (me, other["id"], level, t, json.dumps(words), t, t))
        return {"duel_id": cur.lastrowid, "message": f"{other['username']} adlı oyuncuya kapışma daveti gönderildi."}


@route("GET", "/api/duels")
def h_duels(c):
    me = c.user["id"]
    with LOCK:
        t = now()
        incoming = []
        for d in db().execute("SELECT * FROM duels WHERE b_id=? AND status='pending' AND created>?", (me, t - INVITE_TTL)).fetchall():
            u = user_by_id(d["a_id"])
            incoming.append({"id": d["id"], "from": u["username"], "level": d["level"],
                             "expires_in": max(0.0, INVITE_TTL - (t - d["created"]))})
        act = db().execute("SELECT id FROM duels WHERE status='active' AND (a_id=? OR b_id=?)", (me, me)).fetchone()
        hist = []
        for d in db().execute("SELECT * FROM duels WHERE status='finished' AND (a_id=? OR b_id=?) ORDER BY finished DESC LIMIT 10", (me, me)).fetchall():
            side = _side(d, me)
            opp = user_by_id(d["b_id"] if side == "a" else d["a_id"])
            hist.append({"opponent": opp["username"] if opp else "?", "level": d["level"],
                         "my_score": d[f"score_{side}"], "opp_score": d["score_b" if side == "a" else "score_a"],
                         "result": "draw" if d["winner"] is None else "win" if d["winner"] == me else "lose"})
        return {"incoming": incoming, "active": act["id"] if act else None, "history": hist}


@route("POST", "/api/duel/accept", limit=(60, 600))
def h_duel_accept(c):
    with LOCK:
        d = _duel_for(c, c.body.get("duel_id"))
        me = c.user["id"]
        d = _tick(d)
        if d["status"] != "pending" or d["b_id"] != me:
            raise ApiError(409, "Bu davet artık geçerli değil.", "invalid_invite")
        if _has_active_duel(me) or _has_active_duel(d["a_id"]):
            raise ApiError(409, "Oyunculardan biri başka bir kapışmada.", "busy")
        t = now()
        db().execute("UPDATE duels SET status='active', round=0, round_started=?, round_ended=NULL, seen_a=?, seen_b=? WHERE id=?",
                     (t + COUNTDOWN_SECONDS, t, t, d["id"]))
        return {"duel_id": d["id"]}


@route("POST", "/api/duel/decline", limit=(60, 600))
def h_duel_decline(c):
    with LOCK:
        d = _duel_for(c, c.body.get("duel_id"))
        if d["status"] != "pending" or d["b_id"] != c.user["id"]:
            raise ApiError(409, "Bu davet artık geçerli değil.", "invalid_invite")
        db().execute("UPDATE duels SET status='declined' WHERE id=?", (d["id"],))
        return {"message": "Davet reddedildi."}


@route("POST", "/api/duel/cancel", limit=(60, 600))
def h_duel_cancel(c):
    with LOCK:
        d = _duel_for(c, c.body.get("duel_id"))
        if d["status"] == "pending" and d["a_id"] == c.user["id"]:
            db().execute("UPDATE duels SET status='cancelled' WHERE id=?", (d["id"],))
            return {"message": "Davet iptal edildi."}
        if d["status"] == "active":                  # aktif kapışmayı bırakan yenilmiş sayılır
            side = _side(d, c.user["id"])
            _finish_duel(d, "b" if side == "a" else "a", "forfeit")
            return {"message": "Kapışmadan çekildin."}
        raise ApiError(409, "İptal edilecek bir şey yok.", "invalid")


@route("GET", "/api/duel/state", limit=(300, 60))
def h_duel_state(c):
    try:
        duel_id = int(c.query.get("duel_id", ["x"])[0])
    except (ValueError, TypeError):
        raise ApiError(400, "Geçersiz istek.", "bad_request")
    with LOCK:
        d = _load_duel(c, duel_id)
        return _duel_view(d, c.user["id"])


@route("POST", "/api/duel/guess", limit=(200, 60))
def h_duel_guess(c):
    guess = c.body.get("guess")
    if not isinstance(guess, str) or len(guess) > 60:
        raise ApiError(400, "Geçersiz istek.", "bad_request")
    with LOCK:
        d = _load_duel(c, c.body.get("duel_id"))
        me = _side(d, c.user["id"])
        t = now()
        if d["status"] != "active" or t < d["round_started"] or d["round_ended"] is not None:
            return {"result": "late"}
        if t - d["round_started"] < MIN_FIRST_GUESS:
            raise ApiError(429, "Çok hızlı! Biraz bekle.", "too_fast")
        if t < d[f"lock_{me}"]:
            return {"result": "locked", "locked_for": d[f"lock_{me}"] - t}
        guess_lc = tr_lower(guess)
        if not guess_lc:
            return {"result": "empty"}
        steps = WORDS[d["level"]][json.loads(d["words"])[d["round"]]]
        if guess_lc == tr_lower(steps[-1]):
            log = json.loads(d["log"])
            log.append({"answer": steps[-1], "winner": me})
            db().execute(f"UPDATE duels SET score_{me}=score_{me}+1, round_ended=?, log=? WHERE id=?",
                         (t, json.dumps(log), d["id"]))
            return {"result": "correct"}
        db().execute(f"UPDATE duels SET lock_{me}=? WHERE id=?", (t + WRONG_LOCK_SECONDS, d["id"]))
        return {"result": "wrong", "locked_for": WRONG_LOCK_SECONDS}


# ----------------------------------------------------------------------
#  SİSTEM
# ----------------------------------------------------------------------
@route("GET", "/api/health", auth=False)
def h_health(c):
    return {"ok": True, "version": VERSION}


# ----------------------------------------------------------------------
#  HTTP
# ----------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Etimokart"
    sys_version = ""
    timeout = 10                       # yavaş (slowloris) bağlantıları kes

    def log_message(self, fmt, *args):  # erişim günlüğü: gizli bilgi (token) yazılmaz
        msg = "%s %s" % (self.client_ip(), fmt % args)
        msg = re.sub(r"([?&](?:t|token)=)[^&\s\"]+", r"\1***", msg)       # indirme bileti günlüğe yazılmaz
        olay("erisim", msg)
        if os.environ.get("ETIMOKART_QUIET") != "1":
            sys.stderr.write(msg + "\n")

    def _send_file(self, parsed, query):
        """GET /api/download/<dosya>: büyük dosyayı parça parça gönderir (Range destekli). .aab için yönetici bileti şart."""
        name = urllib.parse.unquote(parsed.path[len("/api/download/"):])
        ip = self.client_ip()
        if not LIMITER.allow(("indir", ip), DOWNLOADS_PER_HOUR, 3600):
            raise ApiError(429, "Çok fazla indirme isteği. Biraz sonra tekrar dene.", "rate_limited")
        low = name.lower()
        if "/" in name or "\\" in name or name.startswith("."):
            raise ApiError(404, "Dosya bulunamadı.", "not_found")
        path = os.path.join(DOWNLOAD_DIR, name)
        if not os.path.isfile(path) or os.path.islink(path):
            raise ApiError(404, "Dosya bulunamadı.", "not_found")
        if low.endswith(ADMIN_ONLY_EXT):
            ticket = query.get("t", [""])[0]
            if not _use_ticket(ticket, name):
                olay("yonetici", "Yetkisiz yönetici dosyası isteği: %s (%s)" % (name, ip))
                raise ApiError(403, "Bu dosya yalnızca Yönetici modunda indirilebilir.", "forbidden")
        size = os.path.getsize(path)
        start, end, status = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng and rng.startswith("bytes=") and "," not in rng:
            a, _, b = rng[6:].partition("-")
            try:
                if a == "":
                    start = max(0, size - int(b))
                else:
                    start = int(a)
                    end = min(size - 1, int(b)) if b else size - 1
            except ValueError:
                start, end = 0, size - 1
            if start > end or start >= size:
                self.send_response(416)
                self.send_header("Content-Range", "bytes */%d" % size)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            status = 206
        ctype = "application/vnd.android.package-archive" if low.endswith(".apk") else "application/octet-stream"
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        if status == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        self.send_header("Content-Disposition", "attachment; filename*=UTF-8''" + urllib.parse.quote(name))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command == "HEAD":
            return
        if start == 0:
            olay("olay", "İndirme: %s (%s)" % (name, ip))
        self.connection.settimeout(120)
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            while left > 0:
                chunk = f.read(min(256 * 1024, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def client_ip(self):
        ip = self.client_address[0]
        if TRUST_PROXY and ip in ("127.0.0.1", "::1"):
            # Cloudflare her istekte CF-Connecting-IP ekler (istemci bunu sahtelemeye çalışsa da ezilir).
            # Yedek olarak X-Forwarded-For'un SAĞDAKİ (proxy'nin gördüğü) değeri alınır; soldaki sahtelenebilir.
            fwd = self.headers.get("CF-Connecting-IP") or (self.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
            if fwd:
                return fwd[:64]
        return ip

    def _headers(self, status, length, origin):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        if origin and origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Max-Age", "600")
            self.send_header("Vary", "Origin")
        self.end_headers()

    def _send(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._headers(status, len(body), self.headers.get("Origin"))
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_OPTIONS(self):
        self._headers(204, 0, self.headers.get("Origin"))

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _read_body(self, method):
        """Gövdeyi HER ZAMAN, başka bir şey yapmadan önce okur: okunmamış gövde keep-alive bağlantısını bozardı."""
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            raise ApiError(411, "Content-Length gerekli.", "length_required")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            raise ApiError(400, "Geçersiz istek.", "bad_request")
        if length < 0 or length > MAX_BODY:
            self.close_connection = True
            raise ApiError(413, "İstek çok büyük.", "too_large")
        if method != "POST" and length:                 # GET'te gövde beklenmez; bağlantıyı kapatıp devam et
            self.close_connection = True
        return self.rfile.read(length) if length else b""

    def _handle(self, method):
        try:
            ip = self.client_ip()
            raw = self._read_body(method)
            if not LIMITER.allow(("all", ip), 1500, 60):
                raise ApiError(429, "Çok fazla istek. Biraz yavaşla.", "rate_limited")
            parsed = urllib.parse.urlparse(self.path)
            if method == "GET" and parsed.path.startswith("/api/download/"):
                self._send_file(parsed, urllib.parse.parse_qs(parsed.query))
                return
            entry = ROUTES.get((method, parsed.path))
            if not entry:
                raise ApiError(404, "Bulunamadı.", "not_found")
            fn, auth, limit = entry
            if limit and not LIMITER.allow((parsed.path, ip), limit[0], limit[1]):
                raise ApiError(429, "Çok fazla istek. Biraz sonra tekrar dene.", "rate_limited")

            body = {}
            if method == "POST" and raw:
                try:
                    body = json.loads(raw.decode("utf-8"))
                except (ValueError, UnicodeDecodeError):
                    raise ApiError(400, "Geçersiz JSON.", "bad_json")
                if not isinstance(body, dict):
                    raise ApiError(400, "Geçersiz istek.", "bad_request")
            token = ""
            authz = self.headers.get("Authorization") or ""
            if authz.startswith("Bearer "):
                token = authz[7:].strip()
            ctx = Ctx(method, parsed.path, urllib.parse.parse_qs(parsed.query), body, ip, token)

            if auth == "admin" and admin_token_ok(token):
                ctx.admin = True                     # Yönetici modu oturumu (hesap gerekmez)
            elif auth:
                if not token or len(token) > 100:
                    raise ApiError(401, "Giriş yapman gerekiyor.", "unauthorized")
                with LOCK:
                    row = db().execute(
                        "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.expires>?",
                        (sha256(token), now())).fetchone()
                    if not row or row["banned"]:
                        raise ApiError(401, "Oturumun süresi doldu, tekrar giriş yap.", "unauthorized")
                    if now() - row["last_seen"] > 20:
                        db().execute("UPDATE users SET last_seen=? WHERE id=?", (now(), row["id"]))
                ctx.user = row
                if auth == "admin":
                    ctx.admin = is_admin(row)        # ETIMOKART_ADMINS listesindeki hesaplar da yetkili
            self._send(200, fn(ctx))
        except ApiError as e:
            self._send(e.status, {"error": e.msg, "code": e.code})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as e:                       # beklenmeyen hata: ayrıntıyı istemciye verme
            log_error("İstek hatası: %s %s" % (method, self.path), e)
            try:
                self._send(500, {"error": "Sunucu hatası.", "code": "server_error"})
            except Exception:
                pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64


def cleanup_once():
    with LOCK:
        t = now()
        db().execute("DELETE FROM sessions WHERE expires<?", (t,))
        db().execute("DELETE FROM games WHERE status='finished' AND finished_at>0 AND finished_at<?", (t - 7 * 86400,))
        db().execute("DELETE FROM duels WHERE status IN ('declined','expired','cancelled') AND created<?", (t - 86400,))
        # uygulaması kapanıp bırakılmış oyunlar: puanı kaybolmasın diye hesaba işlenir
        for g in db().execute("SELECT * FROM games WHERE status='active' AND last_action<?", (t - GAME_IDLE_SECONDS,)).fetchall():
            _finish_game(g, "Oyun zaman aşımına uğradı.")


def cleanup_loop():
    """Süresi dolan oturumları, eski oyunları/kapışmaları temizler; boşta kalan oyunları bitirir."""
    while True:
        time.sleep(3600)
        try:
            cleanup_once()
        except Exception as e:
            log_error("Temizlik hatası", e)


def make_server(host=HOST, port=PORT):
    db()
    return Server((host, port), Handler)


def main():
    srv = make_server()
    threading.Thread(target=cleanup_loop, daemon=True).start()
    print(f"Etimokart sunucusu {HOST}:{PORT} adresinde çalışıyor (veritabanı: {DB_PATH})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
