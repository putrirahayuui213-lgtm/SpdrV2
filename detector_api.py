import os
import re
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel

app = FastAPI(title="SMS Limit Detector API")

API_KEY = os.getenv("CHECK_API_KEY", "").strip()


class CheckRequest(BaseModel):
    phone: str


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if not (7 <= len(digits) <= 16):
        return ""
    return f"+{digits}"


def check_upstream_status(phone_e164: str) -> dict:
    """
    GANTI fungsi ini dengan koneksi asli ke provider/log internal kamu.
    Format return yang diharapkan:
      {"status": "ready" | "cooldown" | "blocked" | "error", "detail": "...", "retry_after_sec": 0}
    """
    # Tidak ada timer palsu — kalau belum dihubungkan, kembalikan status error yang jelas.
    return {
        "status": "error",
        "detail": "Upstream checker belum dikonfigurasi di detector_api.py",
        "retry_after_sec": 0,
    }


@app.get("/")
def health():
    return {"status": "ok", "service": "detector_api"}


@app.post("/check")
def check_phone(req: CheckRequest, authorization: str | None = Header(default=None)):
    if API_KEY:
        expected = f"Bearer {API_KEY}"
        if authorization != expected:
            raise HTTPException(status_code=401, detail="Unauthorized")

    phone = normalize_phone(req.phone)
    if not phone:
        raise HTTPException(status_code=400, detail="Format nomor tidak valid (harus E.164)")

    result = check_upstream_status(phone)
    return {
        "phone": phone,
        "status": result.get("status", "error"),
        "detail": result.get("detail", "unknown"),
        "retry_after_sec": int(result.get("retry_after_sec") or 0),
    }
