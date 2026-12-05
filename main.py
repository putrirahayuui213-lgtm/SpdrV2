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

POLL_INTERVAL = max(6.5, float(os.getenv("POLL_INTERVAL", "10")))
NUMBERS_CACHE_TTL = max(25.0, float(os.getenv("NUMBERS_CACHE_TTL", "90")))
NUMBERS_PER_PAGE = min(500, max(100, int(os.getenv("NUMBERS_PER_PAGE", "200"))))
NUMBERS_MAX_PAGES = max(1, min(15, int(os.getenv("NUMBERS_MAX_PAGES", "10"))))
NUMBERS_BATCH_PAGES = max(1, min(4, int(os.getenv("NUMBERS_BATCH_PAGES", "2"))))
NUMBERS_SHOWN = max(3, min(10, int(os.getenv("NUMBERS_SHOWN", "6"))))
OTP_BURN_AFTER = max(1, int(os.getenv("OTP_BURN_AFTER", "2")))
JOIN_CACHE_TTL = 10.0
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
    "963": ("🇸🇾", "Syria", "SY"),
    "964": ("🇮🇶", "Iraq", "IQ"),
    "966": ("🇸🇦", "Saudi Arabia", "SA"),
    "967": ("🇾🇪", "Yemen", "YE"),
    "971": ("🇦🇪", "UAE", "AE"),
    "972": ("🇮🇱", "Israel", "IL"),
    "974": ("🇶🇦", "Qatar", "QA"),
    "998": ("🇺🇿", "Uzbekistan", "UZ"),
    "20": ("🇪🇬", "Egypt", "EG"),
    "27": ("🇿🇦", "South Africa", "ZA"),
    "33": ("🇫🇷", "France", "FR"),
    "34": ("🇪🇸", "Spain", "ES"),
    "44": ("🇬🇧", "United Kingdom", "GB"),
    "49": ("🇩🇪", "Germany", "DE"),
    "51": ("🇵🇪", "Peru", "PE"),
    "52": ("🇲🇽", "Mexico", "MX"),
    "54": ("🇦🇷", "Argentina", "AR"),
    "55": ("🇧🇷", "Brazil", "BR"),
    "57": ("🇨🇴", "Colombia", "CO"),
    "58": ("🇻🇪", "Venezuela", "VE"),
    "60": ("🇲🇾", "Malaysia", "MY"),
    "62": ("🇮🇩", "Indonesia", "ID"),
    "63": ("🇵🇭", "Philippines", "PH"),
    "65": ("🇸🇬", "Singapore", "SG"),
    "66": ("🇹🇭", "Thailand", "TH"),
    "84": ("🇻🇳", "Vietnam", "VN"),
    "90": ("🇹🇷", "Turkey", "TR"),
    "91": ("🇮🇳", "India", "IN"),
    "92": ("🇵🇰", "Pakistan", "PK"),
    "94": ("🇱🇰", "Sri Lanka", "LK"),
    "98": ("🇮🇷", "Iran", "IR"),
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
_catalog_refresh_lock = threading.Lock()
_catalog_refreshing = False
_seen_messages = {}
_numbers_cache = {
    "ts": 0.0,
    "by_region": {},
    "seen_all": set(),
    "next_page": 1,
}
_join_cache = {}
_user_sessions = {}
_user_langs = {}
_number_watchers = {}
_otp_hit_count = {}
_used_numbers = set()
_global_alloc_cursor = 0
_poller_started = False
_poller_guard = threading.Lock()
_tg_offset = 0


def _now_wib() -> str:
    return datetime.now(WIB).strftime("%H:%M:%S")


def _log(tag: str, msg: str):
    print(f"[{_now_wib()}][{tag}] {msg}", flush=True)


def _clean_digits(val: str) -> str:
    return re.sub(r"\D", "", str(val or ""))


def _set_user_lang(user_id: int, lang_code: str):
    if not user_id:
        return
    lc = str(lang_code or "").strip().lower()
    mapped = "id" if lc.startswith("id") else "en"
    with _state_lock:
        _user_langs[user_id] = mapped


def _get_user_lang(user_id: int) -> str:
    with _state_lock:
        return _user_langs.get(user_id, "id")


def _t(user_id: int, key: str, **kw) -> str:
    lang = _get_user_lang(user_id)
    id_map = {
        "lock_title": "🔒 <b>Akses Terkunci</b>\n",
        "lock_desc": "Join grup & channel dulu untuk pakai bot:",
        "join_group": "👥 Join OTP Group",
        "join_channel": "📢 Join Channel",
        "check_join": "✅ Sudah Join, Cek Lagi",
        "not_joined_toast": "Belum join grup/channel!",
        "force_join_toast": "Wajib join grup & channel dulu!",
        "verified_toast": "Terverifikasi!",
        "no_numbers": "⚠️ <b>Nomor sedang habis</b>",
        "assigned_header": "📱 <b>Nomor Berhasil Didapatkan</b>\n\n🌍 <b>Negara:</b> {country} {flag}\n⚡ <b>Pengiriman OTP:</b> Otomatis\n\n🔔 <b>Menunggu OTP...</b> Kode akan langsung dikirim ke chat ini setelah diterima.",
        "copy_all": "📋 Copy All Numbers",
        "change_num": "🔄 Change Number",
        "change_country": "🌍 Change Country",
        "otp_group": "👥 OTP Group",
        "refresh": "🔄 Refresh",
        "start_msg": "🕷️ <b>SpiderAi.V2</b>\n\n📊 Stok: <b>{total}</b>\n🌍 Negara: <b>{countries}</b>\n\nPilih negara di bawah:",
        "new_num_toast": "Nomor baru",
        "picked_toast": "Dipilih +{num}",
    }
    en_map = {
        "lock_title": "🔒 <b>Access Locked</b>\n",
        "lock_desc": "Join the group & channel first to use the bot:",
        "join_group": "👥 Join OTP Group",
        "join_channel": "📢 Join Channel",
        "check_join": "✅ Joined, Check Again",
        "not_joined_toast": "Not joined yet!",
        "force_join_toast": "Join group & channel first!",
        "verified_toast": "Verified!",
        "no_numbers": "⚠️ <b>Out of numbers</b>",
        "assigned_header": "📱 <b>Number Assigned</b>\n\n🌍 <b>Country:</b> {country} {flag}\n⚡ <b>OTP Delivery:</b> Automatic\n\n🔔 <b>Waiting for OTP...</b> Codes will be sent straight to this chat once received.",
        "copy_all": "📋 Copy All Numbers",
        "change_num": "🔄 Change Number",
        "change_country": "🌍 Change Country",
        "otp_group": "👥 OTP Group",
        "refresh": "🔄 Refresh",
        "start_msg": "🕷️ <b>SpiderAi.V2</b>\n\n📊 Stock: <b>{total}</b>\n🌍 Countries: <b>{countries}</b>\n\nSelect a country below:",
        "new_num_toast": "New numbers",
        "picked_toast": "Selected +{num}",
    }
    tpl = (id_map if lang == "id" else en_map).get(key, key)
    return tpl.format(**kw) if kw else tpl


def _parse_chat_target(raw: str):
    val = (raw or "").strip()
    if not val:
        return None
    if val.startswith("https://t.me/") or val.startswith("http://t.me/"):
        slug = val.split("t.me/", 1)[1].split("?", 1)[0].strip("/")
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
    if REQUIRED_GROUP_ID_RAW:
        return _parse_chat_target(REQUIRED_GROUP_ID_RAW)
    return None


def _required_channel_chat():
    if REQUIRED_CHANNEL_ID_RAW:
        return _parse_chat_target(REQUIRED_CHANNEL_ID_RAW)
    return None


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


def _tg_call(method: str, payload: dict, timeout: int = 5):
    if not BOT_TOKEN:
        return None
    try:
        r = _tg_session.post(f"https://api.telegram.org/bot{BOT_TOKEN}/{method}", json=payload, timeout=timeout)
        data = r.json()
        if data.get("ok"):
            return data.get("result")
        if r.status_code == 429:
            wait = min(float(data.get("parameters", {}).get("retry_after", 1.0)), 1.5)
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
    _tg_call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:180], "show_alert": False}, timeout=4)


def _is_member_of_chat(chat_target, user_id: int) -> bool:
    if not chat_target or not user_id:
        return True
    res = _tg_call("getChatMember", {"chat_id": chat_target, "user_id": int(user_id)}, timeout=5)
    if not isinstance(res, dict):
        return True
    status = str(res.get("status") or "").lower()
    if status in ("creator", "administrator", "member"):
        return True
    if status == "restricted":
        return bool(res.get("is_member", False))
    return False


def _check_force_join(user_id: int, bypass_cache: bool = False):
    grp_chat = _required_group_chat()
    chn_chat = _required_channel_chat()
    if not grp_chat and not chn_chat:
        return True, "", None

    now = time.monotonic()
    if not bypass_cache:
        with _state_lock:
            cached = _join_cache.get(user_id)
            if cached and (now - cached[0]) < JOIN_CACHE_TTL and cached[1] is True:
                return True, "", None

    missing_group = bool(grp_chat) and not _is_member_of_chat(grp_chat, user_id)
    missing_channel = bool(chn_chat) and not _is_member_of_chat(chn_chat, user_id)

    ok = (not missing_group) and (not missing_channel)
    with _state_lock:
        _join_cache[user_id] = (now, ok)

    if ok:
        return True, "", None

    lines = [_t(user_id, "lock_title"), _t(user_id, "lock_desc")]
    rows = []
    if missing_group:
        lines.append("• <b>Group</b>")
        if REQUIRED_GROUP_URL:
            rows.append([{"text": _t(user_id, "join_group"), "url": REQUIRED_GROUP_URL, "style": "primary"}])
    if missing_channel:
        lines.append("• <b>Channel</b>")
        if REQUIRED_CHANNEL_URL:
            rows.append([{"text": _t(user_id, "join_channel"), "url": REQUIRED_CHANNEL_URL, "style": "success"}])

    rows.append([{"text": _t(user_id, "check_join"), "callback_data": "check_join", "style": "primary"}])
    return False, "\n".join(lines), {"inline_keyboard": rows}


def _filter_catalog_locked(raw_by_region: dict) -> dict:
    filtered = {}
    for code, meta in raw_by_region.items():
        if code == "INTL":
            continue
        avail = [n for n in (meta.get("numbers") or []) if n not in _used_numbers]
        if avail:
            filtered[code] = {
                "flag": meta["flag"],
                "country": meta["country"],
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
                if clean_num in (sess.get("batch") or []):
                    sess["batch"] = [x for x in sess["batch"] if x != clean_num]
    if burned_now:
        _log("BURN", f"Removed +{clean_num} after {hits} OTP(s)")
    return burned_now


def _extract_rows_and_pages(body: dict, page: int):
    rows = []
    if isinstance(body.get("data"), list):
        rows = body.get("data")
    elif isinstance(body.get("data"), dict) and isinstance(body["data"].get("data"), list):
        rows = body["data"]["data"]
    elif isinstance(body.get("numbers"), list):
        rows = body.get("numbers")

    pag = body.get("pagination") or body.get("meta") or {}
    if not isinstance(pag, dict):
        pag = {}
    curr = int(pag.get("current_page") or pag.get("page") or body.get("current_page") or page)
    last = int(pag.get("last_page") or pag.get("total_pages") or body.get("last_page") or page)
    return rows, curr, last
def _fetch_catalog_from_api():
    global _catalog_refreshing
    if not IVAS_API_KEY:
        with _catalog_refresh_lock:
            _catalog_refreshing = False
        return

    headers = {"Authorization": f"Bearer {IVAS_API_KEY}", "Accept": "application/json"}
    with _state_lock:
        start_page = int(_numbers_cache.get("next_page") or 1)
        if start_page < 1 or start_page > NUMBERS_MAX_PAGES:
            start_page = 1

    pages_this_run = min(NUMBERS_BATCH_PAGES, NUMBERS_MAX_PAGES - start_page + 1)
    end_page = start_page + pages_this_run - 1
    newly_added = 0
    next_page_after = start_page

    try:
        for idx, page in enumerate(range(start_page, end_page + 1)):
            if idx > 0:
                time.sleep(2.0)

            r = _api_session.get(
                f"{IVAS_API_BASE}/numbers",
                headers=headers,
                params={"per_page": NUMBERS_PER_PAGE, "page": page},
                timeout=12,
            )
            if r.status_code == 429:
                _log("API-429", f"Numbers page {page} rate limited, keep saved & resume at page {page}")
                next_page_after = page
                break

            r.raise_for_status()
            body = r.json()
            if not isinstance(body, dict):
                next_page_after = 1
                break

            rows, curr, last = _extract_rows_and_pages(body, page)
            if not rows:
                next_page_after = 1
                break

            page_new = 0
            with _state_lock:
                seen_all = _numbers_cache.setdefault("seen_all", set())
                by_region = _numbers_cache.setdefault("by_region", {})
                for row in rows:
                    if not isinstance(row, dict):
                        continue
                    raw_n = (
                        row.get("number")
                        or row.get("phone")
                        or row.get("phone_number")
                        or row.get("msisdn")
                        or ""
                    )
                    n = _clean_digits(raw_n)
                    if not n or n in seen_all:
                        continue
                    flag, country, region_code = detect_country_meta(n)
                    if region_code == "INTL":
                        continue
                    seen_all.add(n)
                    entry = by_region.setdefault(
                        region_code,
                        {"flag": flag, "country": country, "numbers": []},
                    )
                    entry["numbers"].append(n)
                    page_new += 1
                    newly_added += 1

            if page >= last or len(rows) < NUMBERS_PER_PAGE:
                next_page_after = 1
                break
            elif page >= NUMBERS_MAX_PAGES:
                next_page_after = 1
                break
            else:
                next_page_after = page + 1

        with _state_lock:
            _numbers_cache["next_page"] = next_page_after
            _numbers_cache["ts"] = time.monotonic()
            by_region = _numbers_cache.get("by_region") or {}
            total_saved = sum(len(v["numbers"]) for v in by_region.values())
            summary = ", ".join(f"{k}={len(v['numbers'])}" for k, v in sorted(by_region.items()))
            _log("CAT", f"+{newly_added} new | saved={total_saved} -> {summary or 'empty'} (next_page={next_page_after})")
    except Exception as e:
        _log("CAT-ERR", f"{e}")
    finally:
        with _catalog_refresh_lock:
            _catalog_refreshing = False


def _trigger_bg_catalog_refresh():
    global _catalog_refreshing
    with _catalog_refresh_lock:
        if _catalog_refreshing:
            return
        _catalog_refreshing = True
    _bg_executor.submit(_fetch_catalog_from_api)


def _fetch_numbers_catalog(force: bool = False) -> dict:
    now = time.monotonic()
    with _state_lock:
        has_cache = bool(_numbers_cache["by_region"])
        expired = (now - _numbers_cache["ts"]) >= NUMBERS_CACHE_TTL
        cached_filtered = _filter_catalog_locked(_numbers_cache["by_region"]) if has_cache else {}

    if has_cache:
        if force or expired:
            _trigger_bg_catalog_refresh()
        return cached_filtered

    _fetch_catalog_from_api()
    with _state_lock:
        return _filter_catalog_locked(_numbers_cache["by_region"])


def _assign_fresh_batch(user_id: int, region_code: str, nums: list, rotate: bool = False):
    global _global_alloc_cursor
    avail = [n for n in nums if n not in _used_numbers]
    if not avail:
        return []

    with _state_lock:
        sess = _user_sessions.setdefault(
            user_id,
            {
                "region": region_code,
                "active_number": "",
                "batch": [],
                "seen_by_user": set(),
            },
        )
        sess["region"] = region_code
        seen = sess.setdefault("seen_by_user", set())

        if not rotate:
            current_batch = [n for n in (sess.get("batch") or []) if n not in _used_numbers and n in avail]
            if current_batch:
                return current_batch

        fresh_pool = [n for n in avail if n not in seen]
        source_pool = fresh_pool if fresh_pool else avail

        start_idx = _global_alloc_cursor % len(source_pool)
        take = min(NUMBERS_SHOWN, len(source_pool))
        chosen = [source_pool[(start_idx + i) % len(source_pool)] for i in range(take)]
        _global_alloc_cursor = (_global_alloc_cursor + take) % max(1, len(source_pool))

        for n in chosen:
            seen.add(n)
            _number_watchers.setdefault(n, set()).add(user_id)

        sess["batch"] = chosen
        sess["active_number"] = chosen[0] if chosen else ""
        return chosen


def _main_menu_markup(user_id: int, by_region: dict) -> dict:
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
        rows.append([{"text": _t(user_id, "refresh"), "callback_data": "refresh_reg", "style": "primary"}])
    if OTP_GROUP_URL:
        rows.append([{"text": _t(user_id, "otp_group"), "url": OTP_GROUP_URL, "style": "primary"}])
    return {"inline_keyboard": rows}


def _numbers_view(user_id: int, region_code: str, force_refresh: bool = False, rotate: bool = False):
    by_region = _fetch_numbers_catalog(force=force_refresh)
    meta = by_region.get(region_code)
    if not meta or not meta["numbers"]:
        text = _t(user_id, "no_numbers")
        kb_rows = [[{"text": _t(user_id, "change_country"), "callback_data": "home", "style": "danger"}]]
        if OTP_GROUP_URL:
            kb_rows.append([{"text": _t(user_id, "otp_group"), "url": OTP_GROUP_URL, "style": "primary"}])
        return text, {"inline_keyboard": kb_rows}

    picked = _assign_fresh_batch(user_id, region_code, meta["numbers"], rotate=rotate)
    if not picked:
        text = _t(user_id, "no_numbers")
        kb_rows = [[{"text": _t(user_id, "change_country"), "callback_data": "home", "style": "danger"}]]
        if OTP_GROUP_URL:
            kb_rows.append([{"text": _t(user_id, "otp_group"), "url": OTP_GROUP_URL, "style": "primary"}])
        return text, {"inline_keyboard": kb_rows}

    text = _t(user_id, "assigned_header", flag=meta["flag"], country=meta["country"])

    kb_rows = []
    for n in picked:
        kb_rows.append([{"text": f"📋 +{n}", "callback_data": f"pick:{region_code}:{n}", "style": "primary"}])

    all_nums_text = "\n".join(f"+{n}" for n in picked)
    kb_rows.append([{"text": _t(user_id, "copy_all"), "copy_text": {"text": all_nums_text}, "style": "primary"}])
    kb_rows.append([{"text": _t(user_id, "change_num"), "callback_data": f"chgnum:{region_code}", "style": "success"}])
    kb_rows.append([{"text": _t(user_id, "change_country"), "callback_data": "home", "style": "danger"}])
    if OTP_GROUP_URL:
        kb_rows.append([{"text": _t(user_id, "otp_group"), "url": OTP_GROUP_URL, "style": "primary"}])
    return text, {"inline_keyboard": kb_rows}
def _handle_command_start(chat_id: int, user_id: int, edit_msg_id=None, bypass_join_cache: bool = False):
    ok, lock_text, lock_kb = _check_force_join(user_id, bypass_cache=bypass_join_cache)
    if not ok:
        send_tg_message(chat_id, lock_text, reply_markup=lock_kb, edit_message_id=edit_msg_id)
        return

    by_region = _fetch_numbers_catalog(force=False)
    total_nums = sum(len(v["numbers"]) for v in by_region.values())
    text = _t(user_id, "start_msg", total=total_nums, countries=len(by_region))
    markup = _main_menu_markup(user_id, by_region)
    send_tg_message(chat_id, text, reply_markup=markup, edit_message_id=edit_msg_id)


def _handle_callback(cb: dict):
    cb_id = cb.get("id", "")
    user = cb.get("from") or {}
    user_id = int(user.get("id") or 0)
    _set_user_lang(user_id, user.get("language_code", ""))
    msg = cb.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = int(chat.get("id") or user_id)
    msg_id = msg.get("message_id")
    data = str(cb.get("data") or "")

    if data == "check_join":
        answer_callback(cb_id)
        ok, lock_text, lock_kb = _check_force_join(user_id, bypass_cache=True)
        if not ok:
            send_tg_message(chat_id, lock_text, reply_markup=lock_kb, edit_message_id=msg_id)
            return
        _handle_command_start(chat_id, user_id, edit_message_id=msg_id, bypass_join_cache=True)
        return

    ok, lock_text, lock_kb = _check_force_join(user_id)
    if not ok:
        answer_callback(cb_id, _t(user_id, "force_join_toast"))
        send_tg_message(chat_id, lock_text, reply_markup=lock_kb, edit_message_id=msg_id)
        return

    answer_callback(cb_id)

    if data == "home":
        _trigger_bg_catalog_refresh()
        _handle_command_start(chat_id, user_id, edit_message_id=msg_id)
        return

    if data == "refresh_reg":
        _fetch_numbers_catalog(force=True)
        _handle_command_start(chat_id, user_id, edit_message_id=msg_id)
        return

    if data.startswith("reg:"):
        region_code = data.split(":", 1)[1]
        text, kb = _numbers_view(user_id, region_code, rotate=True)
        send_tg_message(chat_id, text, reply_markup=kb, edit_message_id=msg_id)
        return

    if data.startswith("chgnum:"):
        region_code = data.split(":", 1)[1]
        text, kb = _numbers_view(user_id, region_code, rotate=True)
        send_tg_message(chat_id, text, reply_markup=kb, edit_message_id=msg_id)
        return

    if data.startswith("pick:"):
        parts = data.split(":", 2)
        region_code = parts[1] if len(parts) > 1 else ""
        chosen = _clean_digits(parts[2] if len(parts) > 2 else "")
        with _state_lock:
            sess = _user_sessions.setdefault(
                user_id,
                {"region": region_code, "active_number": chosen, "batch": [], "seen_by_user": set()},
            )
            sess["active_number"] = chosen
            if chosen:
                _number_watchers.setdefault(chosen, set()).add(user_id)
        answer_callback(cb_id, _t(user_id, "picked_toast", num=chosen))
        return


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
    _set_user_lang(user_id, user.get("language_code", ""))

    if chat.get("type") == "private" and text.startswith("/start"):
        _handle_command_start(chat_id, user_id, bypass_join_cache=True)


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
            
