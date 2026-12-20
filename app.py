from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import re
import sqlite3
import threading
import time
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel
import requests
from requests.adapters import HTTPAdapter

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHECK_API_KEY = os.getenv("CHECK_API_KEY", "").strip()
DB_PATH = os.getenv("DETECTOR_DB", "detector_state.db").strip()
MAX_BATCH = max(1, min(50, int(os.getenv("MAX_BATCH", "20"))))
MAX_RETRY = max(1, int(os.getenv("MAX_RETRY", "3")))
QUEUE_CLAIM_TTL = max(15, int(os.getenv("QUEUE_CLAIM_TTL", "120")))

TG_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"

session = requests.Session()
session.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=0))
executor = ThreadPoolExecutor(max_workers=10)

lock = threading.Lock()
USER_STATE = {}      # user_id -> {"mode": "await_batch"}
JOBS = {}            # job_id -> {"user_id": int, "failed": list[str], "retry": int}
QUEUE_ITEMS = {}     # phone -> {"status": "pending"|"claimed", "claimed_at": float, "job_id": str}
OFFSET = 0
_worker_started = False

FAQ_TEXT = (
    "❓ <b>Pertanyaan Umum Deteksi</b>\n\n"
    "<b>1. Status Ready tapi masih jam?</b>\n"
    "<blockquote>Kemungkinan nomor ditabrak pihak lain yang ikut request OTP "
    "bersamaan, sehingga cooldown SMS ter-reset. Segera pakai setelah muncul Ready.</blockquote>\n\n"
    "<b>2. Status Ready tapi OTP SMS 2–5 menit?</b>\n"
    "<blockquote>Wajar terjadi saat request perangkat memicu cooldown baru "
    "dari sisi pengirim.</blockquote>\n\n"
    "<b>3. Kenapa hasil masih 'Belum ada data dari worker'?</b>\n"
    "<blockquote>Karena <code>worker_probe.py</code> belum mengirim hasil ke "
    "<code>/report</code>. Tidak ada timer palsu yang dikarang bot.</blockquote>"
)

app = FastAPI(title="Spider Detek Jalur 1")


class CheckRequest(BaseModel):
    phone: str


class ReportRequest(BaseModel):
    phone: str
    status: str  # ready | cooldown | blocked | error
    detail: str = ""
    retry_after_sec: int = 0
    job_id: str = ""


class EnqueueRequest(BaseModel):
    phones: list[str]
    job_id: str = ""


def _db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS phone_status (
            phone TEXT PRIMARY KEY,
            status TEXT NOT NULL,
            detail TEXT NOT NULL,
            expire_at REAL NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL
        )
        """
    )
    return conn


def clean_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    return digits if 7 <= len(digits) <= 16 else ""


def parse_phones(text: str) -> list[str]:
    out = []
    for token in re.split(r"[\s,;]+", text or ""):
        p = clean_phone(token)
        if p and p not in out:
            out.append(p)
        if len(out) >= MAX_BATCH:
            break
    return out


def format_duration(sec: int) -> str:
    sec = max(0, int(sec))
    h = sec // 3600
    m = (sec % 3600) // 60
    if h and m:
        return f"{h} jam {m} menit"
    if h:
        return f"{h} jam"
    if m:
        return f"{m} menit"
    return f"{sec} detik"


def _upsert_phone_status(phone: str, status: str, detail: str, retry_after_sec: int = 0):
    now = time.time()
    expire_at = now + max(0, int(retry_after_sec)) if status == "cooldown" else 0.0
    clean_detail = (detail or status).strip()
    with lock:
        conn = _db()
        conn.execute(
            """
            INSERT INTO phone_status (phone, status, detail, expire_at, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(phone) DO UPDATE SET
                status=excluded.status,
                detail=excluded.detail,
                expire_at=excluded.expire_at,
                updated_at=excluded.updated_at
            """,
            (phone, status, clean_detail, expire_at, now),
        )
        conn.commit()
        conn.close()
        QUEUE_ITEMS.pop(phone, None)


def _get_phone_status(phone: str) -> dict:
    now = time.time()
    with lock:
        conn = _db()
        row = conn.execute(
            "SELECT status, detail, expire_at FROM phone_status WHERE phone = ?",
            (phone,),
        ).fetchone()
        conn.close()
    if not row:
        return {"status": "error", "detail": "Belum ada data dari worker", "retry_after_sec": 0}
    status, detail, expire_at = row
    if status == "cooldown" and expire_at > now:
        rem = int(expire_at - now)
        return {
            "status": "cooldown",
            "detail": detail or f"SMS: {format_duration(rem)}",
            "retry_after_sec": rem,
        }
    if status == "cooldown" and expire_at <= now:
        return {"status": "ready", "detail": "Cooldown selesai", "retry_after_sec": 0}
    return {"status": status, "detail": detail, "retry_after_sec": 0}


def _enqueue_phones(phones: list[str], job_id: str = ""):
    now = time.time()
    added = 0
    with lock:
        for raw in phones:
            p = clean_phone(raw)
            if not p:
                continue
            cur = QUEUE_ITEMS.get(p)
            if not cur or (cur["status"] == "claimed" and now - cur["claimed_at"] > QUEUE_CLAIM_TTL):
                QUEUE_ITEMS[p] = {"status": "pending", "claimed_at": 0.0, "job_id": job_id}
                added += 1
    return added


def _claim_queue_batch(limit: int = 10) -> list[dict]:
    now = time.time()
    claimed = []
    with lock:
        for p, item in QUEUE_ITEMS.items():
            if len(claimed) >= limit:
                break
            expired_claim = item["status"] == "claimed" and (now - item["claimed_at"] > QUEUE_CLAIM_TTL)
            if item["status"] == "pending" or expired_claim:
                item["status"] = "claimed"
                item["claimed_at"] = now
                claimed.append({"phone": p, "job_id": item.get("job_id", "")})
    return claimed


def tg_call(method: str, payload: dict, timeout: int = 15):
    if not BOT_TOKEN:
        return None
    try:
        r = session.post(f"{TG_BASE}/{method}", json=payload, timeout=timeout)
        data = r.json()
        return data.get("result") if data.get("ok") else None
    except Exception:
        return None


def send_msg(chat_id: int, text: str, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return tg_call("sendMessage", payload)


def edit_msg(chat_id: int, message_id: int, text: str, reply_markup=None):
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return tg_call("editMessageText", payload)


def answer_cb(cb_id: str, text: str = "", alert: bool = False):
    tg_call("answerCallbackQuery", {
        "callback_query_id": cb_id,
        "text": text[:190],
        "show_alert": alert,
    })


def run_batch_check(chat_id: int, user_id: int, phones: list[str], retry_count: int = 0):
    total = len(phones)
    prog = send_msg(chat_id, f"⏳ <b>Mengecek {total} nomor...</b>\n<code>0/{total}</code>")
    prog_id = (prog or {}).get("message_id")

    buckets = {"cooldown": [], "ready": [], "blocked": [], "error": []}
    unseen_phones = []

    for i, phone in enumerate(phones, start=1):
        res = _get_phone_status(phone)
        if res["status"] == "error" and res["detail"] == "Belum ada data dari worker":
            unseen_phones.append(phone)
        buckets[res["status"]].append((phone, res["detail"]))
        if prog_id and (i == total or i % 2 == 0):
            edit_msg(chat_id, prog_id, f"⏳ <b>Mengecek {total} nomor...</b>\n<code>{i}/{total}</code>")

    job_id = hashlib.md5(f"{user_id}:{time.time()}".encode()).hexdigest()[:10]
    if unseen_phones:
        _enqueue_phones(unseen_phones, job_id=job_id)

    lines = ["📊 <b>HASIL DETEKSI</b>\n"]
    if buckets["cooldown"]:
        lines.append("⏳ <b>Nomor yang sedang cooldown</b>")
        lines.extend(f"<code>+{p}</code>  {d}" for p, d in buckets["cooldown"])
        lines.append("")
    if buckets["ready"]:
        lines.append("✅ <b>Nomor yang siap OTP</b>")
        lines.extend(f"<code>+{p}</code>  ✔️ {d}" for p, d in buckets["ready"])
        lines.append("")
    if buckets["blocked"]:
        lines.append("🚫 <b>Nomor yang diblokir / limit</b>")
        lines.extend(f"<code>+{p}</code>  ⛔ {d}" for p, d in buckets["blocked"])
        lines.append("")
    if buckets["error"]:
        lines.append("⚠️ <b>Belum Terdata / Error</b>")
        lines.extend(f"<code>+{p}</code>  ⚠️ {d}" for p, d in buckets["error"])

    failed_phones = [p for p, _ in buckets["error"]]
    kb_rows = []
    if failed_phones:
        with lock:
            JOBS[job_id] = {"user_id": user_id, "failed": failed_phones, "retry": retry_count}
        kb_rows.append([{"text": "🔄 Ulangi yang gagal", "callback_data": f"retry:{job_id}", "style": "success"}])
    kb_rows.append([{"text": "❓ Pertanyaan Umum", "callback_data": "faq", "style": "primary"}])

    send_msg(chat_id, "\n".join(lines).strip(), reply_markup={"inline_keyboard": kb_rows})


def handle_update(upd: dict):
    if "callback_query" in upd:
        cb = upd["callback_query"]
        cb_id = cb["id"]
        user_id = cb["from"]["id"]
        chat_id = cb["message"]["chat"]["id"]
        data = cb.get("data", "")

        if data == "faq":
            answer_cb(cb_id)
            send_msg(chat_id, FAQ_TEXT)
            return

        if data.startswith("retry:"):
            job_id = data.split(":", 1)[1]
            with lock:
                job = JOBS.get(job_id)
            if not job or job["user_id"] != user_id:
                answer_cb(cb_id, "Job tidak ditemukan.", alert=True)
                return
            if job["retry"] >= MAX_RETRY:
                answer_cb(cb_id, "Batas retry tercapai. Kirim ulang daftar nomor.", alert=True)
                return
            answer_cb(cb_id, "Mengulang nomor yang gagal...")
            job["retry"] += 1
            executor.submit(run_batch_check, chat_id, user_id, list(job["failed"]), job["retry"])
        return

    msg = upd.get("message") or {}
    chat = msg.get("chat") or {}
    if chat.get("type") != "private":
        return

    chat_id = chat["id"]
    user_id = msg["from"]["id"]
    text = (msg.get("text") or "").strip()

    if text.startswith("/start") or text.startswith("/detek"):
        with lock:
            USER_STATE[user_id] = {"mode": "await_batch"}
        send_msg(chat_id, f"📥 <b>Kirim daftar nomor</b> (maks. {MAX_BATCH} nomor).")
        return

    if USER_STATE.get(user_id, {}).get("mode") == "await_batch":
        phones = parse_phones(text)
        if not phones:
            send_msg(chat_id, "⚠️ Tidak ada nomor valid. Kirim ulang atau ketik /detek.")
            return
        executor.submit(run_batch_check, chat_id, user_id, phones, 0)


def poll_loop():
    global OFFSET
    while True:
        if not BOT_TOKEN:
            time.sleep(5)
            continue
        try:
            r = session.get(
                f"{TG_BASE}/getUpdates",
                params={"offset": OFFSET, "timeout": 25},
                timeout=30,
            )
            data = r.json()
            if data.get("ok"):
                for upd in data.get("result") or []:
                    OFFSET = upd["update_id"] + 1
                    executor.submit(handle_update, upd)
        except Exception:
            time.sleep(3)


def _check_auth(authorization: str | None):
    if CHECK_API_KEY and authorization != f"Bearer {CHECK_API_KEY}":
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.on_event("startup")
def on_startup():
    global _worker_started
    with lock:
        _db().close()
        if not _worker_started:
            threading.Thread(target=poll_loop, daemon=True).start()
            _worker_started = True


@app.get("/")
def health():
    return {"status": "ok", "service": "spider-detek-jalur1"}


@app.post("/check")
def check_phone(req: CheckRequest, authorization: str | None = Header(default=None)):
    _check_auth(authorization)
    phone = clean_phone(req.phone)
    if not phone:
        raise HTTPException(status_code=400, detail="Format nomor tidak valid")
    res = _get_phone_status(phone)
    return {"phone": phone, **res}


@app.post("/enqueue")
def enqueue_phones(req: EnqueueRequest, authorization: str | None = Header(default=None)):
    _check_auth(authorization)
    added = _enqueue_phones(req.phones, job_id=req.job_id)
    return {"ok": True, "added": added}


@app.get("/queue")
def claim_queue(limit: int = 10, authorization: str | None = Header(default=None)):
    _check_auth(authorization)
    items = _claim_queue_batch(limit=max(1, min(50, limit)))
    return {"items": items}


@app.post("/report")
def report_phone(req: ReportRequest, authorization: str | None = Header(default=None)):
    _check_auth(authorization)
    phone = clean_phone(req.phone)
    if not phone:
        raise HTTPException(status_code=400, detail="Format nomor tidak valid")
    status = req.status.strip().lower()
    if status not in ("ready", "cooldown", "blocked", "error"):
        raise HTTPException(status_code=400, detail="Status tidak valid")
    _upsert_phone_status(phone, status, req.detail, req.retry_after_sec)
    return {"ok": True, "phone": phone, "status": status}
