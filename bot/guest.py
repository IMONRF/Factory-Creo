"""One private Telegram account can redeem the portfolio invitation."""
import hashlib
import hmac
import json
import os
from pathlib import Path
import tempfile
import time

configuration = os.getenv("CREO_GUEST_INVITE_FILE")
invite_file = Path(configuration) if configuration else None


def current_invite() -> dict:
    if invite_file is None:
        return {}
    try:
        record = json.loads(invite_file.read_text(encoding="utf-8"))
        return record if time.time() < record["expires_at"] else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def is_guest(user_id: int) -> bool:
    return current_invite().get("guest_id") == user_id


def redeem(user_id: int, code: str) -> bool:
    record = current_invite()
    if not record or invite_file is None:
        return False
    if record.get("guest_id") is not None:
        return record["guest_id"] == user_id
    fingerprint = hashlib.sha256(code.encode()).hexdigest()
    if not hmac.compare_digest(fingerprint, record["sha256"]):
        return False
    record["guest_id"] = user_id
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=invite_file.parent, delete=False) as handle:
        json.dump(record, handle)
        staging = Path(handle.name)
    try:
        staging.replace(invite_file)
    finally:
        staging.unlink(missing_ok=True)
    return True
