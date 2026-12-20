import os
import time
import requests
from requests.adapters import HTTPAdapter

APP_BASE_URL = os.getenv("APP_BASE_URL", "").strip().rstrip("/")
CHECK_API_KEY = os.getenv("CHECK_API_KEY", "").strip()

# Opsional: kalau lu punya endpoint/service probe privat sendiri di luar Railway
PROBE_URL = os.getenv("PROBE_URL", "").strip()
PROBE_API_KEY = os.getenv("PROBE_API_KEY", "").strip()
PROBE_TIMEOUT = max(3.0, float(os.getenv("PROBE_TIMEOUT", "12.0")))

BATCH_LIMIT = max(1, min(50, int(os.getenv("BATCH_LIMIT", "10"))))
POLL_SEC = max(1.0, float(os.getenv("WORKER_POLL_SEC", "4.0")))
PACE_SEC = max(0.2, float(os.getenv("WORKER_PACE_SEC", "1.0")))

session = requests.Session()
session.mount("https://", HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=0))
session.mount("http://", HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=0))


def log(msg: str):
    print(f"[worker] {msg}", flush=True)


def app_headers() -> dict:
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    if CHECK_API_KEY:
        h["Authorization"] = f"Bearer {CHECK_API_KEY}"
    return h


def normalize_result(raw: dict | None) -> dict:
    if not isinstance(raw, dict):
        return {"status": "error", "detail": "Respons probe tidak valid", "retry_after_sec": 0}

    status = str(raw.get("status") or "error").strip().lower()
    if status not in ("ready", "cooldown", "blocked", "error"):
        status = "error"

    detail = str(raw.get("detail") or "").strip()
    try:
        retry_after_sec = max(0, int(raw.get("retry_after_sec") or 0))
    except (TypeError, ValueError):
        retry_after_sec = 0

    if not detail:
        if status == "ready":
            detail = "Siap OTP"
        elif status == "cooldown":
            detail = f"SMS: {retry_after_sec}s" if retry_after_sec else "Cooldown"
        elif status == "blocked":
            detail = "Diblokir / Limit"
        else:
            detail = "Gagal cek"

    return {
        "status": status,
        "detail": detail[:120],
        "retry_after_sec": retry_after_sec,
    }


def probe_number_private(phone: str) -> dict:
    """
    Ambil status dari sumber/endpoint privat jika PROBE_URL diisi.
    Jika tidak diisi, kembalikan status 'error' jujur (tanpa timer palsu).
    """
    if not PROBE_URL:
        return {
            "status": "error",
            "detail": "Sumber probe belum dikonfigurasi (set PROBE_URL atau kirim via /report)",
            "retry_after_sec": 0,
        }

    h = {"Content-Type": "application/json", "Accept": "application/json"}
    if PROBE_API_KEY:
        h["Authorization"] = f"Bearer {PROBE_API_KEY}"

    try:
        r = session.post(
            PROBE_URL,
            json={"phone": phone, "phone_e164": f"+{phone}"},
            headers=h,
            timeout=PROBE_TIMEOUT,
        )
        r.raise_for_status()
        return normalize_result(r.json())
    except Exception as e:
        return {
            "status": "error",
            "detail": f"Probe error: {type(e).__name__}",
            "retry_after_sec": 0,
        }


def fetch_queue() -> list[dict]:
    if not APP_BASE_URL:
        log("APP_BASE_URL kosong, worker idle.")
        return []
    r = session.get(
        f"{APP_BASE_URL}/queue",
        params={"limit": BATCH_LIMIT},
        headers=app_headers(),
        timeout=15,
    )
    r.raise_for_status()
    data = r.json() or {}
    items = data.get("items") or []
    return items if isinstance(items, list) else []


def push_report(phone: str, res: dict, job_id: str = ""):
    if not APP_BASE_URL:
        return
    payload = {
        "phone": phone,
        "status": res["status"],
        "detail": res["detail"],
        "retry_after_sec": res["retry_after_sec"],
        "job_id": job_id,
    }
    r = session.post(
        f"{APP_BASE_URL}/report",
        json=payload,
        headers=app_headers(),
        timeout=15,
    )
    r.raise_for_status()


def main():
    log(f"Start worker | APP_BASE_URL={APP_BASE_URL or '-'} | PROBE_URL={'SET' if PROBE_URL else 'NOT_SET'}")
    while True:
        try:
            items = fetch_queue()
            if not items:
                time.sleep(POLL_SEC)
                continue

            log(f"Claimed {len(items)} nomor dari /queue")
            for item in items:
                phone = str((item or {}).get("phone") or "").strip()
                job_id = str((item or {}).get("job_id") or "").strip()
                if not phone:
                    continue

                res = probe_number_private(phone)
                push_report(phone, res, job_id=job_id)
                log(f"+{phone} -> {res['status']} ({res['detail']})")
                time.sleep(PACE_SEC)

        except requests.HTTPError as e:
            code = e.response.status_code if e.response is not None else "?"
            log(f"HTTP error ke APP_BASE_URL: {code}")
            time.sleep(POLL_SEC)
        except Exception as e:
            log(f"Loop error: {type(e).__name__}: {e}")
            time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
