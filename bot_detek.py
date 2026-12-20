from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import re
import threading
import time
import requests
from requests.adapters import HTTPAdapter

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
CHECK_API_URL = os.getenv("CHECK_API_URL", "").strip()
CHECK_API_KEY = os.getenv("CHECK_API_KEY", "").strip()
MAX_BATCH = max(1, min(50, int(os.getenv("MAX_BATCH", "20"))))
MAX_RETRY = max(1, int(os.getenv("MAX_RETRY", "3")))

TG_BASE = f"https://api.telegram.org/bot{BOT_TOKEN}"

session = requests.Session()
session.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=0))
executor = ThreadPoolExecutor(max_workers=10)

lock = threading.Lock()
USER_STATE = {}       # user_id -> {"mode": "await_batch"}
JOBS = {}             # job_id -> {"user_id": int, "failed": list[str], "retry": int}
BLOCKED_CACHE = set() # Nomor terdeteksi blocked (bisa di-import/pakai buat filter katalog)
COOLDOWN_CACHE = {}   # clean_num -> expire_epoch
OFFSET = 0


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


def check_number_via_backend(phone: str) -> dict:
    if not CHECK_API_URL:
        return {"status": "unconfigured", "detail": "CHECK_API_URL belum di-set", "retry_after_sec": 0}

    headers = {"Accept": "application/json", "Content-Type": "application/json"}
    if CHECK_API_KEY:
        headers["Authorization"] = f"Bearer {CHECK_API_KEY}"

    try:
        r = session.post(
            CHECK_API_URL,
            json={"phone": f"+{phone}"},
            headers=headers,
            timeout=12,
        )
        r.raise_for_status()
        data = r.json() if r.content else {}
        status = str(data.get("status") or "error").lower()
        detail = str(data.get("detail") or status)
        retry_after_sec = int(data.get("retry_after_sec") or 0)

        if status not in ("ready", "cooldown", "blocked", "error"):
            return {"status": "error", "detail": f"Status tidak dikenal: {status}", "retry_after_sec": 0}

        with lock:
            if status == "blocked":
                BLOCKED_CACHE.add(phone)
                COOLDOWN_CACHE.pop(phone, None)
            elif status == "cooldown" and retry_after_sec > 0:
                COOLDOWN_CACHE[phone] = time.time() + retry_after_sec
            elif status == "ready":
                BLOCKED_CACHE.discard(phone)
                COOLDOWN_CACHE.pop(phone, None)

        return {"status": status, "detail": detail, "retry_after_sec": retry_after_sec}
    except Exception as e:
        return {"status": "error", "detail": str(e), "retry_after_sec": 0}


def is_number_available(phone: str) -> bool:
    """Helper filter untuk dipakai di katalog stok."""
    clean = clean_phone(phone)
    if not clean:
        return False
    now = time.time()
    with lock:
        if clean in BLOCKED_CACHE:
            return False
        exp = COOLDOWN_CACHE.get(clean, 0)
        if exp > now:
            return False
        if clean in COOLDOWN_CACHE and exp <= now:
            COOLDOWN_CACHE.pop(clean, None)
    return True


def run_batch_check(chat_id: int, user_id: int, phones: list[str], retry_count: int = 0):
    total = len(phones)
    prog = send_msg(chat_id, f"⏳ <b>Mengecek {total} nomor...</b>\n<code>0/{total}</code>")
    prog_id = (prog or {}).get("message_id")

    buckets = {
        "cooldown": [],
        "ready": [],
        "blocked": [],
        "unconfigured": [],
        "error": [],
    }

    for i, phone in enumerate(phones, start=1):
        res = check_number_via_backend(phone)
        buckets[res["status"]].append((phone, res["detail"]))
        if prog_id and (i == total or i % 2 == 0):
            edit_msg(chat_id, prog_id, f"⏳ <b>Mengecek {total} nomor...</b>\n<code>{i}/{total}</code>")

    lines = ["📊 <b>HASIL DETEKSI</b>\n"]
    if buckets["cooldown"]:
        lines.append("⏳ <b>Nomor yang sedang cooldown</b>")
        lines.extend(f"+{p}  {d}" for p, d in buckets["cooldown"])
        lines.append("")
    if buckets["ready"]:
        lines.append("✅ <b>Nomor yang siap OTP</b>")
        lines.extend(f"+{p}  ✔️ {d}" for p, d in buckets["ready"])
        lines.append("")
    if buckets["blocked"]:
        lines.append("🚫 <b>Nomor yang diblokir / limit</b>")
        lines.extend(f"+{p}  ⛔ {d}" for p, d in buckets["blocked"])
        lines.append("")
    if buckets["unconfigured"]:
        lines.append("⚙️ <b>Backend Belum Terhubung</b>")
        lines.extend(f"+{p}  {d}" for p, d in buckets["unconfigured"])
        lines.append("")
    if buckets["error"]:
        lines.append("⚠️ <b>Gagal / Error</b>")
        lines.extend(f"+{p}  ⚠️ {d}" for p, d in buckets["error"])

    failed_phones = [p for p, _ in buckets["error"]]
    kb_rows = []
    if failed_phones:
        job_id = hashlib.md5(f"{user_id}:{time.time()}".encode()).hexdigest()[:10]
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
            send_msg(
                chat_id,
                "❓ <b>Pertanyaan Umum</b>\n\n"
                f"• Maksimal <b>{MAX_BATCH} nomor</b> sekali cek.\n"
                "• Status berasal langsung dari <code>CHECK_API_URL</code> (tanpa timer palsu).\n"
                f"• Batas ulangi nomor gagal: <b>{MAX_RETRY}x</b>.\n"
                "• Nomor <code>blocked</code> / <code>cooldown</code> otomatis tercatat di cache filter.",
            )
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
        send_msg(
            chat_id,
            f"📥 <b>Kirim daftar nomor</b> (maks. {MAX_BATCH} nomor, pisahkan per baris / spasi / koma).",
        )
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


if __name__ == "__main__":
    poll_loop()
