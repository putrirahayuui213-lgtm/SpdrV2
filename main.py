from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import os
import re
import threading
import time
from flask import Flask, jsonify
import requests
from requests.adapters import HTTPAdapter

app = Flask(__name__)

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
TARGET_GROUPS_RAW = os.getenv("TARGET_GROUPS", "").strip()
IVAS_API_KEY = os.getenv("IVAS_API_KEY", "").strip()
IVAS_API_BASE = os.getenv("IVAS_API_BASE", "https://www.ivasms.com/api/v1").rstrip("/")
OTP_GROUP_URL = os.getenv("OTP_GROUP_URL", "https://t.me/+js1I9WYaFAQ1YjQ9").strip()
ALL_FILES_URL = os.getenv("ALL_FILES_URL", "https://t.me/matchaappp").strip()

REQUIRED_GROUP_ID_RAW = os.getenv("REQUIRED_GROUP_ID", "").strip()
REQUIRED_CHANNEL_ID_RAW = os.getenv("REQUIRED_CHANNEL_ID", "").strip()
REQUIRED_GROUP_URL = os.getenv("REQUIRED_GROUP_URL", OTP_GROUP_URL).strip()
REQUIRED_CHANNEL_URL = os.getenv("REQUIRED_CHANNEL_URL", ALL_FILES_URL).strip()

POLL_INTERVAL = max(6.5, float(os.getenv("POLL_INTERVAL", "7")))
NUMBERS_CACHE_TTL = max(30.0, float(os.getenv("NUMBERS_CACHE_TTL", "120")))
NUMBERS_PER_PAGE = min(200, max(20, int(os.getenv("NUMBERS_PER_PAGE", "200"))))
NUMBERS_MAX_PAGES = max(1, min(10, int(os.getenv("NUMBERS_MAX_PAGES", "5"))))
NUMBERS_SHOWN = max(3, min(10, int(os.getenv("NUMBERS_SHOWN", "6"))))
OTP_BURN_AFTER = max(1, int(os.getenv("OTP_BURN_AFTER", "2")))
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
_tg_session.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=0))

_api_session = requests.Session()
_api_session.mount("https://", HTTPAdapter(pool_connections=4, pool_maxsize=8, max_retries=0))

_bg_executor = ThreadPoolExecutor(max_workers=16)

_state_lock = threading.Lock()
_seen_messages = {}
_numbers_cache = {"ts": 0.0, "by_region": {}}
_user_sessions = {}
_number_watchers = {}
_otp_hit_count = {}
_used_numbers = set()
_poller_started = False
_poller_guard = threading.Lock()
_tg_offset = 0


def _now_wib() -> str:
    return datetime.now(WIB).strftime("%H:%M:%S")


def _log(tag: str, msg: str):
    print(f"[{_now_wib()}][{tag}] {msg}", flush=True)


def _clean_digits(val: str) -> str:
    return re.sub(r"\D", "", str(val or ""))


def _parse_chat_target(raw: str):
    val = (raw or "").strip()
    if not val:
        return None
    if val.startswith("https://t.me/") or val.startswith("http://t.me/"):
        slug = val.split("t.me/", 1)[1].strip("/")
        if slug and not slug.startswith("+") and not slug.startswith("joinchat"):
            return f"@{slug}"
        return None
    try:
        return int(val)
    except ValueError:
        return val if val.startswith("@") else f"@{val}"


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


def _required_group_chat():
    parsed = _parse_chat_target(REQUIRED_GROUP_ID_RAW)
    if parsed is not None:
        return parsed
    groups = list_groups()
    return groups[0] if groups else None


def _required_channel_chat():
    parsed = _parse_chat_target(REQUIRED_CHANNEL_ID_RAW)
    if parsed is not None:
        return parsed
    return _parse_chat_target(REQUIRED_CHANNEL_URL)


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
    digits = _clean_digits(num_str)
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
    raw_num = _clean_digits(masked_num)
    if len(raw_num) >= 8:
        phone_formatted = f"<b>{raw_num[:4]}•🕷️•{raw_num[-4:]}</b>"
    else:
        phone_formatted = f"<b>{raw_num}</b>"

    prefix = raw_num[:6] if len(raw_num) >= 6 else raw_num
    clean_sms = (sms_text or "").replace("<#>", "").strip()

    return (
        f"¤ {flag} <b>{region_code}</b> ¤ {phone_formatted} ¤\n"
        f"<b>Prefix:</b> <tg-spoiler>{prefix}</tg-spoiler>\n"
        f"<blockquote>{clean_sms}</blockquote>"
    )


def build_bot_simple_otp_message(otp: str, sender: str, flag: str, region_code: str, num_str: str, sms_text: str) -> str:
    raw_num = _clean_digits(num_str)
    clean_sms = (sms_text or "").replace("<#>", "").strip()
    app_icon, _ = detect_app_meta(clean_sms, sender)
    return (
        f"{app_icon} #{region_code} {flag} <code>{raw_num}</code>\n"
        f"🔑 OTP: <code>{otp}</code>"
    )


def _tg_call(method: str, payload: dict, timeout: int = 8):
    if not BOT_TOKEN:
        return None
    try:
        r = _tg_session.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", json=payload, timeout=timeout)
        data = r.json()
        if data.get("ok"):
            return data.get("result")
        if r.status_code == 429:
            wait = min(float(data.get("parameters", {}).get("retry_after", 1.5)), 2.0)
            time.sleep(wait)
        else:
            _log("TG-ERR", f"{method}: {data.get('description', '?')}")
    except Exception as e:
        _log("TG-ERR", f"{method}: {e}")
    return None


def send_tg_message(chat_id, text: str, reply_markup=None, edit_message_id=None):
    if edit_message_id:
        payload = {
            "chat_id": chat_id,
            "message_id": edit_message_id,
            "text": text,
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        }
        if reply_markup:
            payload["reply_markup"] = reply_markup
        res = _tg_call("editMessageText", payload)
        if res is not None:
            return res

    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return _tg_call("sendMessage", payload)


def answer_callback(callback_id: str, text: str = ""):
    if not callback_id:
        return
    _tg_call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:180], "show_alert": False}, timeout=5)


def _is_member_of_chat(chat_target, user_id: int) -> bool:
    if not chat_target or not user_id:
        return True
    res = _tg_call("getChatMember", {"chat_id": chat_target, "user_id": int(user_id)}, timeout=6)
    if not isinstance(res, dict):
        return False
    status = str(res.get("status") or "").lower()
    if status in ("creator", "administrator", "member"):
        return True
    if status == "restricted":
        return bool(res.get("is_member", False))
    return False


def _check_force_join(user_id: int):
    grp_chat = _required_group_chat()
    chn_chat = _required_channel_chat()
    missing_group = bool(grp_chat) and not _is_member_of_chat(grp_chat, user_id)
    missing_channel = bool(chn_chat) and not _is_member_of_chat(chn_chat, user_id)

    if not missing_group and not missing_channel:
        return True, "", None

    lines = [
        "🔒 <b>Akses Terkunci</b>\n",
        "Untuk menggunakan bot dan mengambil nomor, wajib join dulu:",
    ]
    rows = []
    if missing_group:
        lines.append("• <b>OTP Group</b>")
        if REQUIRED_GROUP_URL:
            rows.append([{"text": "👥 Join OTP Group", "url": REQUIRED_GROUP_URL, "style": "primary"}])
    if missing_channel:
        lines.append("• <b>Channel</b>")
        if REQUIRED_CHANNEL_URL:
            rows.append([{"text": "📢 Join Channel", "url": REQUIRED_CHANNEL_URL, "style": "success"}])

    rows.append([{"text": "✅ Sudah Join, Cek Lagi", "callback_data": "check_join", "style": "primary"}])
    return False, "\n".join(lines), {"inline_keyboard": rows}


def _filter_catalog_locked(raw_by_region: dict) -> dict:
    filtered = {}
    for code, meta in raw_by_region.items():
        avail = [n for n in (meta.get("numbers") or []) if n not in _used_numbers]
        if avail:
            filtered[code] = {
                "flag": meta["flag"],
                "country": meta["country"],
                "range_name": meta["range_name"],
                "numbers": avail,
            }
    return filtered


def _record_otp_and_burn_if_needed(recipient: str) -> bool:
    clean_num = _clean_digits(recipient)
    if not clean_num:
        return False
    burned_now = False
    with _state_lock:
        hits = _otp_hit_count.get(clean_num, 0) + 1
        _otp_hit_count[clean_num] = hits
        if hits >= OTP_BURN_AFTER and clean_num not in _used_numbers:
            _used_numbers.add(clean_num)
            _number_watchers.pop(clean_num, None)
            burned_now = True
            for sess in _user_sessions.values():
                if sess.get("active_number") == clean_num:
                    sess["active_number"] = ""
                if clean_num in (sess.get("watched_batch") or []):
                    sess["watched_batch"] = [x for x in sess["watched_batch"] if x != clean_num]
    if burned_now:
        _log("BURN", f"Removed +{clean_num} after {hits} OTP(s)")
    return burned_now


def _fetch_numbers_catalog(force: bool = False) -> dict:
    now = time.monotonic()
    with _state_lock:
        if not force and _numbers_cache["by_region"] and (now - _numbers_cache["ts"]) < NUMBERS_CACHE_TTL:
            return _filter_catalog_locked(_numbers_cache["by_region"])

    if not IVAS_API_KEY:
        with _state_lock:
            return _filter_catalog_locked(_numbers_cache["by_region"])

    headers = {"Authorization": f"Bearer {IVAS_API_KEY}", "Accept": "application/json"}
    collected = []

    for page in range(1, NUMBERS_MAX_PAGES + 1):
        try:
            r = _api_session.get(
                f"{IVAS_API_BASE}/numbers",
                headers=headers,
                params={"per_page": NUMBERS_PER_PAGE, "page": page},
                timeout=15,
            )
            if r.status_code == 429:
                _log("API-429", f"Numbers page {page} rate limited")
                if page == 1:
                    break
                time.sleep(2.0)
                continue
            r.raise_for_status()
            body = r.json()
            if not isinstance(body, dict) or not body.get("success"):
                break
            rows = body.get("data") or []
            if not isinstance(rows, list) or not rows:
                break
            collected.extend(rows)
            pag = body.get("pagination") or {}
            if int(pag.get("current_page", page)) >= int(pag.get("last_page", page)):
                break
        except Exception as e:
            _log("CAT-ERR", f"page {page}: {e}")
            break

    by_region = {}
    for row in collected:
        if not isinstance(row, dict):
            continue
        num = _clean_digits(row.get("number"))
        if not num:
            continue
        flag, country, region_code = detect_country_meta(num)
        rname = str(row.get("range_name") or country).strip()
        entry = by_region.setdefault(
            region_code,
            {"flag": flag, "country": country, "range_name": rname, "numbers": []},
        )
        if num not in entry["numbers"]:
            entry["numbers"].append(num)

    with _state_lock:
        if by_region:
            _numbers_cache["by_region"] = by_region
            _numbers_cache["ts"] = now
            summary = ", ".join(f"{k}={len(v['numbers'])}" for k, v in sorted(by_region.items()))
            _log("CAT", f"Loaded {len(collected)} rows -> {summary}")
        return _filter_catalog_locked(_numbers_cache["by_region"])
def _main_menu_markup(by_region: dict) -> dict:
    rows = []
    current_row = []
    styles = ("primary", "success")
    idx = 0
    for code, meta in sorted(by_region.items(), key=lambda x: x[1]["country"]):
        label = f"{meta['flag']} {meta['country']} ({len(meta['numbers'])})"
        current_row.append({
            "text": label,
            "callback_data": f"reg:{code}",
            "style": styles[idx % len(styles)],
        })
        idx += 1
        if len(current_row) == 2:
            rows.append(current_row)
            current_row = []
    if current_row:
        rows.append(current_row)
    if not rows:
        rows.append([{"text": "🔄 Refresh Numbers", "callback_data": "refresh_reg", "style": "primary"}])
    return {"inline_keyboard": rows}


def _numbers_view(user_id: int, region_code: str, force_refresh: bool = False):
    by_region = _fetch_numbers_catalog(force=force_refresh)
    meta = by_region.get(region_code)
    if not meta or not meta["numbers"]:
        text = "⚠️ <b>Nomor tidak ditemukan</b>\nBelum ada nomor tersisa untuk negara ini atau API sedang limit."
        kb = {
            "inline_keyboard": [
                [{"text": "👥 OTP Group", "url": OTP_GROUP_URL, "style": "primary"}],
                [{"text": "🏠 Back to Main", "callback_data": "home", "style": "danger"}],
            ]
        }
        return text, kb

    nums = meta["numbers"]
    with _state_lock:
        sess = _user_sessions.setdefault(
            user_id,
            {"region": region_code, "active_number": "", "watched_batch": [], "offset": 0},
        )
        sess["region"] = region_code
        offset = sess.get("offset", 0) % len(nums)
        sess["offset"] = offset
        active = sess.get("active_number", "")
        if active in _used_numbers:
            active = ""
            sess["active_number"] = ""
        watched_batch = [
            n for n in (sess.get("watched_batch") or [])
            if n not in _used_numbers and user_id in (_number_watchers.get(n) or set())
        ]
        sess["watched_batch"] = watched_batch

    picked = [nums[(offset + i) % len(nums)] for i in range(min(NUMBERS_SHOWN, len(nums)))]

    if watched_batch and len(watched_batch) > 1:
        active_line = f"\n🎯 <b>Dipantau:</b> <b>{len(watched_batch)} nomor (Batch)</b>"
    elif active:
        active_line = f"\n🎯 <b>Dipantau:</b> <code>+{active}</code>"
    else:
        active_line = ""

    text = (
        f"✅ <b>Nomor Berhasil Diambil</b>\n\n"
        f"🌍 <b>Negara:</b> {meta['country']} {meta['flag']}\n"
        f"📦 <b>Range:</b> <code>{meta['range_name']}</code>\n"
        f"⚡ <b>Pengiriman OTP:</b> Otomatis{active_line}\n\n"
        f"🔔 <b>Menunggu OTP...</b> Klik nomor di bawah untuk memantau OTP-nya."
    )

    kb_rows = []
    for n in picked:
        is_watched = (n == active) or (n in watched_batch)
        mark = "🟢 " if is_watched else "📋 "
        btn_style = "success" if is_watched else "primary"
        kb_rows.append([{"text": f"{mark}+{n}", "callback_data": f"pick:{region_code}:{n}", "style": btn_style}])

    all_nums_text = "\n".join(f"+{n}" for n in picked)
    kb_rows.append([
        {
            "text": "📋 Copy All Numbers",
            "copy_text": {"text": all_nums_text},
            "callback_data": f"copyall:{region_code}",
            "style": "primary",
        }
    ])
    kb_rows.append([{"text": "🔄 Change Number", "callback_data": f"chgnum:{region_code}", "style": "success"}])
    kb_rows.append([{"text": "🌍 Change Country", "callback_data": "home", "style": "danger"}])
    if OTP_GROUP_URL:
        kb_rows.append([{"text": "👥 OTP Group", "url": OTP_GROUP_URL, "style": "primary"}])
    kb_rows.append([{"text": "🏠 Back to Main", "callback_data": "home", "style": "success"}])
    return text, {"inline_keyboard": kb_rows}


def _handle_command_start(chat_id: int, user_id: int, edit_msg_id=None):
    ok, lock_text, lock_kb = _check_force_join(user_id)
    if not ok:
        send_tg_message(chat_id, lock_text, reply_markup=lock_kb, edit_message_id=edit_msg_id)
        return

    by_region = _fetch_numbers_catalog(force=False)
    total_nums = sum(len(v["numbers"]) for v in by_region.values())
    text = (
        f"🕷️ <b>SPDRMT OTP BOT</b>\n\n"
        f"📊 Total Nomor Tersedia: <b>{total_nums}</b>\n"
        f"🌍 Negara Aktif: <b>{len(by_region)}</b>\n\n"
        f"Silakan pilih negara di bawah untuk mengambil nomor & menerima OTP otomatis:"
    )
    markup = _main_menu_markup(by_region)
    if OTP_GROUP_URL:
        markup["inline_keyboard"].append([{"text": "👥 OTP Group", "url": OTP_GROUP_URL, "style": "primary"}])
    send_tg_message(chat_id, text, reply_markup=markup, edit_message_id=edit_msg_id)


def _handle_callback(cb: dict):
    cb_id = cb.get("id", "")
    user = cb.get("from") or {}
    user_id = int(user.get("id") or 0)
    msg = cb.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = int(chat.get("id") or user_id)
    msg_id = msg.get("message_id")
    data = str(cb.get("data") or "")

    if data == "check_join":
        ok, lock_text, lock_kb = _check_force_join(user_id)
        if not ok:
            answer_callback(cb_id, "Belum join semua grup/channel!")
            send_tg_message(chat_id, lock_text, reply_markup=lock_kb, edit_message_id=msg_id)
            return
        answer_callback(cb_id, "Terverifikasi!")
        _handle_command_start(chat_id, user_id, edit_message_id=msg_id)
        return

    ok, lock_text, lock_kb = _check_force_join(user_id)
    if not ok:
        answer_callback(cb_id, "Wajib join grup & channel dulu!")
        send_tg_message(chat_id, lock_text, reply_markup=lock_kb, edit_message_id=msg_id)
        return

    if data in ("home", "refresh_reg"):
        answer_callback(cb_id)
        _handle_command_start(chat_id, user_id, edit_message_id=msg_id)
        return

    if data.startswith("reg:"):
        region_code = data.split(":", 1)[1]
        with _state_lock:
            sess = _user_sessions.setdefault(
                user_id,
                {"region": region_code, "active_number": "", "watched_batch": [], "offset": 0},
            )
            sess["region"] = region_code
            sess["offset"] = 0
        answer_callback(cb_id)
        text, kb = _numbers_view(user_id, region_code)
        send_tg_message(chat_id, text, reply_markup=kb, edit_message_id=msg_id)
        return

    if data.startswith("copyall:"):
        region_code = data.split(":", 1)[1]
        by_region = _fetch_numbers_catalog(force=False)
        nums = (by_region.get(region_code) or {}).get("numbers") or []
        with _state_lock:
            sess = _user_sessions.setdefault(
                user_id,
                {"region": region_code, "active_number": "", "watched_batch": [], "offset": 0},
            )
            offset = sess.get("offset", 0) % max(1, len(nums))
            raw_picked = [nums[(offset + i) % len(nums)] for i in range(min(NUMBERS_SHOWN, len(nums)))] if nums else []
            for n in raw_picked:
                _number_watchers.setdefault(n, set()).add(user_id)
            sess["watched_batch"] = list(raw_picked)
            if raw_picked:
                sess["active_number"] = raw_picked[0]
        answer_callback(cb_id, f"Pantau {len(raw_picked)} nomor")
        text, kb = _numbers_view(user_id, region_code)
        send_tg_message(chat_id, text, reply_markup=kb, edit_message_id=msg_id)
        return

    if data.startswith("chgnum:"):
        region_code = data.split(":", 1)[1]
        by_region = _fetch_numbers_catalog(force=False)
        nums = (by_region.get(region_code) or {}).get("numbers") or []
        with _state_lock:
            sess = _user_sessions.setdefault(
                user_id,
                {"region": region_code, "active_number": "", "watched_batch": [], "offset": 0},
            )
            if nums:
                sess["offset"] = (sess.get("offset", 0) + NUMBERS_SHOWN) % len(nums)
        answer_callback(cb_id, "Nomor diganti")
        text, kb = _numbers_view(user_id, region_code)
        send_tg_message(chat_id, text, reply_markup=kb, edit_message_id=msg_id)
        return

    if data.startswith("pick:"):
        parts = data.split(":", 2)
        region_code = parts[1] if len(parts) > 1 else ""
        chosen = _clean_digits(parts[2] if len(parts) > 2 else "")
        with _state_lock:
            sess = _user_sessions.setdefault(
                user_id,
                {"region": region_code, "active_number": chosen, "watched_batch": [], "offset": 0},
            )
            old_num = sess.get("active_number", "")
            old_batch = list(sess.get("watched_batch") or [])
            for n in old_batch:
                if n != chosen and n in _number_watchers:
                    _number_watchers[n].discard(user_id)
            if old_num and old_num != chosen and old_num in _number_watchers:
                _number_watchers[old_num].discard(user_id)
            sess["watched_batch"] = []
            sess["active_number"] = chosen
            if chosen:
                _number_watchers.setdefault(chosen, set()).add(user_id)
        answer_callback(cb_id, f"Memantau +{chosen}")
        text, kb = _numbers_view(user_id, region_code or sess.get("region", ""))
        send_tg_message(chat_id, text, reply_markup=kb, edit_message_id=msg_id)
        return

    answer_callback(cb_id)
def _process_update(upd: dict):
    if "callback_query" in upd:
        _handle_callback(upd["callback_query"])
        return

    msg = upd.get("message") or {}
    text = str(msg.get("text") or "").strip()
    chat = msg.get("chat") or {}
    user = msg.get("from") or {}
    chat_id = int(chat.get("id") or 0)
    user_id = int(user.get("id") or chat_id)

    if chat.get("type") == "private" and text.startswith("/start"):
        _handle_command_start(chat_id, user_id)


def _route_otp_to_targets(otp: str, sender: str, flag: str, region_code: str, recipient: str, sms_text: str):
    clean_num = _clean_digits(recipient)
    _, country, _ = detect_country_meta(clean_num)
    app_icon, app_tag = detect_app_meta(sms_text, sender)
    svc = {"icon": app_icon, "tag": app_tag, "sender": sender}

    group_msg_body = build_otp_message(otp, svc, flag, country, region_code, recipient, sms_text)
    bot_msg_body = build_bot_simple_otp_message(otp, sender, flag, region_code, recipient, sms_text)

    group_rows = [
        [
            {
                "text": f"📩 {otp}",
                "copy_text": {"text": otp},
                "style": "primary",
            }
        ]
    ]
    if ALL_FILES_URL:
        group_rows.append(
            [
                {
                    "text": "📁 All Files",
                    "url": ALL_FILES_URL,
                    "style": "success",
                }
            ]
        )
    group_kb = {"inline_keyboard": group_rows}

    bot_kb = {
        "inline_keyboard": [
            [
                {
                    "text": f"📩 {otp}",
                    "copy_text": {"text": otp},
                    "style": "primary",
                }
            ]
        ]
    }

    with _state_lock:
        watchers = list(_number_watchers.get(clean_num) or set())

    group_ids = list_groups()
    for gid in group_ids:
        _bg_executor.submit(send_tg_message, gid, group_msg_body, group_kb)

    group_set = set(group_ids)
    for uid in watchers:
        if uid not in group_set:
            _bg_executor.submit(send_tg_message, uid, bot_msg_body, bot_kb)

    _record_otp_and_burn_if_needed(clean_num)


def _message_fingerprint(m: dict) -> str:
    raw = f"{m.get('received_at', '')}|{m.get('number', '')}|{m.get('source', '')}|{m.get('message', '')}"
    return hashlib.md5(raw.encode("utf-8")).hexdigest()


def _mark_and_check_seen(fp: str, now_ts: float) -> bool:
    with _state_lock:
        if fp in _seen_messages:
            return True
        _seen_messages[fp] = now_ts
        if len(_seen_messages) > 6000:
            cutoff = now_ts - (2 * 86400)
            for k, ts in [item for item in _seen_messages.items() if item[1] < cutoff]:
                del _seen_messages[k]
        return False


def _fetch_messages_once():
    if not IVAS_API_KEY:
        _log("API-WARN", "IVAS_API_KEY belum di-set")
        return []
    start_date = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")
    r = _api_session.get(
        f"{IVAS_API_BASE}/messages",
        headers={"Authorization": f"Bearer {IVAS_API_KEY}", "Accept": "application/json"},
        params={"per_page": 200, "start_date": start_date},
        timeout=15,
    )
    if r.status_code == 429:
        retry_after = 12.0
        try:
            body = r.json()
            retry_after = float(
                body.get("retry_after")
                or body.get("error", {}).get("retry_after")
                or r.headers.get("Retry-After")
                or 12.0
            )
        except Exception:
            pass
        _log("API-429", f"Sleep {retry_after:.1f}s")
        time.sleep(min(max(retry_after, 6.0), 60.0))
        return []
    r.raise_for_status()
    payload = r.json()
    if not isinstance(payload, dict) or not payload.get("success"):
        return []
    data = payload.get("data")
    return data if isinstance(data, list) else []


def _tg_updates_loop():
    global _tg_offset
    while True:
        if not BOT_TOKEN:
            time.sleep(5)
            continue
        try:
            r = _tg_session.get(
                f"https://api.telegram.org/bot{BOT_TOKEN}/getUpdates",
                params={"offset": _tg_offset, "timeout": 20, "allowed_updates": '["message","callback_query"]'},
                timeout=26,
            )
            data = r.json()
            if data.get("ok"):
                for upd in data.get("result") or []:
                    _tg_offset = int(upd["update_id"]) + 1
                    _bg_executor.submit(_process_update, upd)
        except Exception as e:
            _log("TG-UPD-ERR", f"{e}")
            time.sleep(3)


def _otp_poll_loop(seed_existing: bool = True):
    _log("POLL", f"Started OTP poller (interval={POLL_INTERVAL}s)")
    first_run = seed_existing
    while True:
        sleep_for = POLL_INTERVAL
        t0 = time.monotonic()
        try:
            items = _fetch_messages_once()
            now_ts = time.time()
            if first_run:
                seeded = 0
                for m in items:
                    if isinstance(m, dict) and not _mark_and_check_seen(_message_fingerprint(m), now_ts):
                        seeded += 1
                _log("POLL", f"Seeded {seeded} messages")
                first_run = False
            else:
                for m in reversed(items):
                    if not isinstance(m, dict):
                        continue
                    fp = _message_fingerprint(m)
                    if _mark_and_check_seen(fp, now_ts):
                        continue
                    sender = str(m.get("source") or "-").strip()
                    recipient = str(m.get("number") or "-").strip()
                    sms_text = str(m.get("message") or "").strip()
                    otp = extract_otp(sms_text)
                    flag, _, region_code = detect_country_meta(recipient)
                    _log("OTP-IN", f"num={recipient} code={region_code} otp={otp}")
                    _route_otp_to_targets(otp, sender, flag, region_code, recipient, sms_text)
        except Exception as e:
            _log("POLL-ERR", f"{e}")
            sleep_for = max(POLL_INTERVAL, 8.0)

        elapsed = time.monotonic() - t0
        time.sleep(max(0.5, sleep_for - elapsed))


def ensure_workers_started():
    global _poller_started
    with _poller_guard:
        if not _poller_started:
            threading.Thread(target=_otp_poll_loop, kwargs={"seed_existing": True}, daemon=True).start()
            threading.Thread(target=_tg_updates_loop, daemon=True).start()
            _poller_started = True


ensure_workers_started()


@app.route("/", methods=["GET"])
def index():
    ensure_workers_started()
    return jsonify({"status": "ok", "service": "SpdrV2", "mode": "api_bot"}), 200


if __name__ == "__main__":
    ensure_workers_started()
    app.run(host="0.0.0.0", port=PORT, debug=False)
    
