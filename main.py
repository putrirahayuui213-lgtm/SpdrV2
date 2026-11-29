from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
import re
import threading
import time
from flask import Flask, jsonify, request
import requests
from requests.adapters import HTTPAdapter

app = Flask(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
TARGET_GROUPS_RAW = os.getenv("TARGET_GROUPS", "-1005842100073").strip()
IVAS_API_KEY = os.getenv("IVAS_API_KEY", "").strip()
IVAS_API_BASE = os.getenv("IVAS_API_BASE", "https://www.ivasms.com/api/v1").rstrip("/")
POLL_INTERVAL = max(6.0, float(os.getenv("POLL_INTERVAL", "7")))
POLL_PER_PAGE = min(200, max(10, int(os.getenv("POLL_PER_PAGE", "100"))))
PORT = int(os.getenv("PORT", "8080"))

WIB = timezone(timedelta(hours=7))

COUNTRY_INFO = {
    "212": ("🇲🇦", "Morocco", "MA"),
    "213": ("🇩🇿", "Algeria", "DZ"),
    "216": ("🇹🇳", "Tunisia", "TN"),
    "221": ("🇸🇳", "Senegal", "SN"),
    "223": ("🇲🇱", "Mali", "ML"),
    "225": ("🇨🇮", "Cote d'Ivoire", "CI"),
    "226": ("🇧🇫", "Burkina Faso", "BF"),
    "229": ("🇧🇯", "Benin", "BJ"),
    "233": ("🇬🇭", "Ghana", "GH"),
    "234": ("🇳🇬", "Nigeria", "NG"),
    "237": ("🇨🇲", "Cameroon", "CM"),
    "243": ("🇨🇩", "DR Congo", "CD"),
    "250": ("🇷🇼", "Rwanda", "RW"),
    "251": ("🇪🇹", "Ethiopia", "ET"),
    "254": ("🇰🇪", "Kenya", "KE"),
    "255": ("🇹🇿", "Tanzania", "TZ"),
    "256": ("🇺🇬", "Uganda", "UG"),
    "258": ("🇲🇿", "Mozambique", "MZ"),
    "260": ("🇿🇲", "Zambia", "ZM"),
    "263": ("🇿🇼", "Zimbabwe", "ZW"),
    "593": ("🇪🇨", "Ecuador", "EC"),
    "855": ("🇰🇭", "Cambodia", "KH"),
    "856": ("🇱🇦", "Laos", "LA"),
    "880": ("🇧🇩", "Bangladesh", "BD"),
    "966": ("🇸🇦", "Saudi Arabia", "SA"),
    "971": ("🇦🇪", "UAE", "AE"),
    "20": ("🇪🇬", "Egypt", "EG"),
    "27": ("🇿🇦", "South Africa", "ZA"),
    "33": ("🇫🇷", "France", "FR"),
    "34": ("🇪🇸", "Spain", "ES"),
    "44": ("🇬🇧", "United Kingdom", "GB"),
    "49": ("🇩🇪", "Germany", "DE"),
    "55": ("🇧🇷", "Brazil", "BR"),
    "60": ("🇲🇾", "Malaysia", "MY"),
    "62": ("🇮🇩", "Indonesia", "ID"),
    "63": ("🇵🇭", "Philippines", "PH"),
    "65": ("🇸🇬", "Singapore", "SG"),
    "66": ("🇹🇭", "Thailand", "TH"),
    "84": ("🇻🇳", "Vietnam", "VN"),
    "90": ("🇹🇷", "Turkey", "TR"),
    "91": ("🇮🇳", "India", "IN"),
    "92": ("🇵🇰", "Pakistan", "PK"),
    "1": ("🇺🇸", "USA / Canada", "US"),
    "7": ("🇷🇺", "Russia / KZ", "RU"),
}

APP_INFO = [
    (("tiktok",), "🎵", "TT"),
    (("whatsapp", "wa"), "💬", "WA"),
    (("instagram", "ig"), "📸", "IG"),
    (("telegram", "tg"), "✈️", "TG"),
    (("facebook", "fb", "meta"), "📘", "FB"),
    (("google", "gmail", "youtube"), "🔴", "GOO"),
    (("twitter", "x.com"), "✖️", "X"),
    (("dana",), "💙", "DANA"),
    (("ovo",), "💜", "OVO"),
    (("gopay", "gojek"), "🟢", "GOPAY"),
    (("shopee",), "🧡", "SPX"),
]

_tg_session = requests.Session()
_tg_session.mount(
    "https://",
    HTTPAdapter(pool_connections=12, pool_maxsize=24, max_retries=0),
)

_api_session = requests.Session()
_api_session.mount(
    "https://",
    HTTPAdapter(pool_connections=4, pool_maxsize=8, max_retries=0),
)

_bg_executor = ThreadPoolExecutor(max_workers=12)
_seen_lock = threading.Lock()
_seen_messages = {}
_poller_started = False
_poller_guard = threading.Lock()


def _now_wib() -> str:
    return datetime.now(WIB).strftime("%H:%M:%S")


def _log(tag: str, msg: str):
    print(f"[{_now_wib()}][{tag}] {msg}", flush=True)


def list_groups():
    groups = []
    for item in TARGET_GROUPS_RAW.split(","):
        val = item.strip()
        if not val:
            continue
        try:
            groups.append(int(val))
        except ValueError:
            groups.append(val)
    return groups


def extract_otp(text: str) -> str:
    if not text:
        return "-"

    match_g = re.search(r"\bG-(\d{4,8})\b", text, re.IGNORECASE)
    if match_g:
        return match_g.group(1)

    match_dash = re.search(r"\b(\d{3}-\d{3})\b", text)
    if match_dash:
        return match_dash.group(1)

    match_code_label = re.search(
        r"(?:code|otp|pin)[^\d]{0,15}(\d{3}[-\s]?\d{3}|\d{4,8})",
        text,
        re.IGNORECASE,
    )
    if match_code_label:
        return match_code_label.group(1)

    match_digits = re.search(r"\b(\d{4,8})\b", text)
    if match_digits:
        return match_digits.group(1)

    return "-"


def detect_country_meta(num_str: str):
    digits = re.sub(r"\D", "", num_str or "")
    for code in sorted(COUNTRY_INFO.keys(), key=len, reverse=True):
        if digits.startswith(code):
            return COUNTRY_INFO[code]
    return ("🌐", "Unknown", "INTL")


def detect_app_meta(sms_text: str, sender: str = ""):
    bracket_match = re.search(r"\[([^\[\]]{2,25})\]", sms_text or "")
    haystack = f"{bracket_match.group(1) if bracket_match else ''} {sender} {sms_text}".lower()

    for keywords, icon, tag in APP_INFO:
        if any(re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", haystack) for kw in keywords):
            return icon, tag

    if bracket_match:
        raw_tag = re.sub(r"[^A-Za-z0-9]", "", bracket_match.group(1)).upper()[:6]
        if raw_tag:
            return "📱", raw_tag

    if sender:
        clean_sender = re.sub(r"[^A-Za-z0-9]", "", sender).upper()[:6]
        if clean_sender:
            return "📩", clean_sender

    return "📩", "SMS"


def build_otp_message(
    otp: str,
    svc: dict,
    flag: str,
    country: str,
    region_code: str,
    masked_num: str,
    sms_text: str = "",
) -> str:
    raw_num = re.sub(r"\D", "", str(masked_num))

    if len(raw_num) >= 8:
        phone_formatted = f"<b>{raw_num[:4]}•🕷️•{raw_num[-4:]}</b>"
    else:
        phone_formatted = f"<b>{raw_num}</b>"

    prefix = raw_num[:6] if len(raw_num) >= 6 else raw_num
    clean_sms = sms_text.replace("<#>", "").strip()
    app_icon, app_tag = detect_app_meta(clean_sms, str((svc or {}).get("sender", "")))

    return (
        f"¤ {flag} <b>{region_code}</b> • {app_icon} <b>{app_tag}</b> ¤ {phone_formatted} ¤\n"
        f"<b>Prefix:</b> <tg-spoiler>{prefix}</tg-spoiler>\n"
        f"<blockquote>{clean_sms}</blockquote>"
    )


def _tg_post(chat_id, text, reply_markup=None, retries=2):
    if not BOT_TOKEN:
        _log("TG-ERR", "BOT_TOKEN kosong")
        return False

    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup

    for attempt in range(retries):
        try:
            r = _tg_session.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json=payload,
                timeout=6,
            )
            data = r.json()
            if data.get("ok"):
                return True
            if r.status_code == 429:
                wait = min(float(data.get("parameters", {}).get("retry_after", 1.5)), 2.0)
                _log("TG-429", f"chat {chat_id} sleep {wait:.1f}s")
                time.sleep(wait)
                continue
            _log("TG-ERR", f"chat {chat_id}: {data.get('description', '?')}")
            return False
        except Exception as e:
            if attempt == retries - 1:
                _log("TG-ERR", f"chat {chat_id}: {e}")
            else:
                time.sleep(0.5)
    return False


def tg_send_otp(otp: str, msg_text: str):
    kb = {
        "inline_keyboard": [
            [
                {
                    "text": f"📩 {otp}",
                    "copy_text": {
                        "text": otp
                    },
                    "style": "primary",
                }
            ],
            [
                {
                    "text": "📁 All Files",
                    "url": "https://t.me/matchaappp",
                    "style": "success",
                }
            ],
        ]
    }

    targets = list_groups()
    if not targets:
        return

    if len(targets) == 1:
        _tg_post(targets[0], msg_text, reply_markup=kb)
    else:
        for cid in targets:
            _bg_executor.submit(_tg_post, cid, msg_text, kb)


def _message_fingerprint(m: dict) -> str:
    raw = (
        f"{m.get('received_at', '')}|"
        f"{m.get('number', '')}|"
        f"{m.get('source', '')}|"
        f"{m.get('message', '')}"
    )
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def _mark_and_check_seen(fp: str, now_ts: float) -> bool:
    """Return True kalau sudah pernah diproses, False kalau baru."""
    with _seen_lock:
        if fp in _seen_messages:
            return True
        _seen_messages[fp] = now_ts
        cutoff = now_ts - (2 * 86400)
        if len(_seen_messages) > 5000:
            stale = [k for k, ts in _seen_messages.items() if ts < cutoff]
            for k in stale:
                del _seen_messages[k]
        return False


def _fetch_messages_once():
    if not IVAS_API_KEY:
        _log("API-WARN", "IVAS_API_KEY belum di-set di environment variables")
        return []

    start_date = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    url = f"{IVAS_API_BASE}/messages"
    headers = {
        "Authorization": f"Bearer {IVAS_API_KEY}",
        "Accept": "application/json",
    }
    params = {
        "per_page": POLL_PER_PAGE,
        "start_date": start_date,
    }

    r = _api_session.get(url, headers=headers, params=params, timeout=15)

    if r.status_code == 429:
        retry_after = 10.0
        try:
            body = r.json()
            retry_after = float(
                body.get("retry_after")
                or body.get("error", {}).get("retry_after")
                or r.headers.get("Retry-After")
                or 10.0
            )
        except Exception:
            pass
        _log("API-429", f"Rate limit hit, sleep {retry_after:.1f}s")
        time.sleep(min(max(retry_after, 5.0), 60.0))
        return []

    r.raise_for_status()
    payload = r.json()
    if not isinstance(payload, dict) or not payload.get("success"):
        _log("API-ERR", f"Unexpected response: {str(payload)[:200]}")
        return []

    data = payload.get("data")
    return data if isinstance(data, list) else []


def _poll_loop(seed_existing: bool = True):
    _log("POLL", f"Started API poller (interval={POLL_INTERVAL}s, per_page={POLL_PER_PAGE})")
    first_run = seed_existing

    while True:
        sleep_for = POLL_INTERVAL
        t0 = time.monotonic()
        try:
            items = _fetch_messages_once()
            now_ts = time.time()

            if first_run:
                # Tandai pesan lama saat start biar gak spam OTP lama ke grup
                seeded = 0
                for m in items:
                    if isinstance(m, dict):
                        fp = _message_fingerprint(m)
                        if not _mark_and_check_seen(fp, now_ts):
                            seeded += 1
                _log("POLL", f"Seeded {seeded} existing messages on startup")
                first_run = False
            else:
                new_count = 0
                for m in reversed(items):
                    if not isinstance(m, dict):
                        continue
                    fp = _message_fingerprint(m)
                    if _mark_and_check_seen(fp, now_ts):
                        continue

                    new_count += 1
                    sender = str(m.get("source") or "-").strip()
                    recipient = str(m.get("number") or "-").strip()
                    sms_text = str(m.get("message") or "").strip()

                    otp = extract_otp(sms_text)
                    flag, country, region_code = detect_country_meta(recipient)
                    _log("OTP-IN", f"num={recipient} code={region_code} otp={otp}")

                    msg_text = build_otp_message(
                        otp=otp,
                        svc={"sender": sender},
                        flag=flag,
                        country=country,
                        region_code=region_code,
                        masked_num=recipient,
                        sms_text=sms_text,
                    )
                    _bg_executor.submit(tg_send_otp, otp, msg_text)

                if new_count:
                    _log("POLL", f"Dispatched {new_count} new message(s)")

        except Exception as e:
            _log("POLL-ERR", f"{e}")
            sleep_for = max(POLL_INTERVAL, 8.0)

        elapsed = time.monotonic() - t0
        remaining = max(0.5, sleep_for - elapsed)
        time.sleep(remaining)


def ensure_poller_started():
    global _poller_started
    with _poller_guard:
        if not _poller_started:
            t = threading.Thread(target=_poll_loop, kwargs={"seed_existing": True}, daemon=True)
            t.start()
            _poller_started = True


ensure_poller_started()


@app.route("/", methods=["GET"])
def index():
    ensure_poller_started()
    return jsonify({"status": "ok", "service": "SpdrV2", "mode": "api_polling"}), 200


if __name__ == "__main__":
    ensure_poller_started()
    app.run(host="0.0.0.0", port=PORT, debug=False)
        
