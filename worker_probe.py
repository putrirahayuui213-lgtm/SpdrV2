import os
import time
import requests

APP_BASE_URL = os.getenv("APP_BASE_URL", "").rstrip("/")  # contoh: https://spdrv2.up.railway.app
CHECK_API_KEY = os.getenv("CHECK_API_KEY", "").strip()
BATCH_LIMIT = max(1, min(50, int(os.getenv("BATCH_LIMIT", "10"))))
POLL_SEC = float(os.getenv("WORKER_POLL_SEC", "4.0"))
PACE_SEC = float(os.getenv("WORKER_PACE_SEC", "1.0"))

session = requests.Session()


def headers() -> dict:
    h = {"Content-Type": "application/json", "Accept": "application/json"}
    if CHECK_API_KEY:
        h["Authorization"] = f"Bearer {CHECK_API_KEY}"
    return h


def probe_number_private(phone: str) -> dict:
    """
    Isi dengan logic probe/telemetri privat milikmu di mesin terpisah.
    Jangan hardcode timer palsu; kalau gagal/tidak ada sinyal, kembalikan status 'error'.
    Return:
      {"status": "ready"|"cooldown"|"blocked"|"error", "detail": "...", "retry_after_sec": 0}
    """
    return {
        "status": "error",
        "detail": "Probe privat belum diisi di worker_probe.py",
        "retry_after_sec": 0,
    }


def fetch_queue() -> list[dict]:
    if not APP_BASE_URL:
        return []
    r = session.get(f"{APP_BASE_URL}/queue", params={"limit": BATCH_LIMIT}, headers=headers(), timeout=15)
    r.raise_for_status()
    return (r.json() or {}).get("items") or []


def push_report(phone: str, res: dict, job_id: str = ""):
    if not APP_BASE_URL:
        return
    payload = {
        "phone": phone,
        "status": res.get("status", "error"),
        "detail": res.get("detail", ""),
        "retry_after_sec": int(res.get("retry_after_sec") or 0),
        "job_id": job_id,
    }
    r = session.post(f"{APP_BASE_URL}/report", json=payload, headers=headers(), timeout=15)
    r.raise_for_status()


def main():
    while True:
        try:
            items = fetch_queue()
            if not items:
                time.sleep(POLL_SEC)
                continue
            for item in items:
                phone = item.get("phone", "")
                job_id = item.get("job_id", "")
                if not phone:
                    continue
                res = probe_number_private(phone)
                push_report(phone, res, job_id=job_id)
                time.sleep(PACE_SEC)
        except Exception:
            time.sleep(POLL_SEC)


if __name__ == "__main__":
    main()
