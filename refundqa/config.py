import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CRITERIA = ROOT / "criteria"
STATIC = ROOT / "static"
SCENES = {"limit": "한도 초과", "duplicate": "중복 환불", "expiry": "기간 만료"}
SOURCE = os.getenv("REFUND_SOURCE", "local")
PLANNER = os.getenv("REFUND_PLANNER", "example")
PROJECT = os.getenv("REFUND_PROJECT", "refund-qa")
ORIGIN = os.getenv("REFUND_INTERNAL_ORIGIN", "http://127.0.0.1:8765").rstrip("/")
DATABASE = os.getenv("DATABASE_URL", "")
STATE = Path(os.getenv("REFUND_DATA_DIR", str(ROOT / ".state"))).expanduser().resolve()


class Unavailable(Exception):
    """A service or source could not be verified; the message is safe to show."""
