# config.py
import os
from pathlib import Path

BASE_DIR = Path(__file__).parent

# Render is read-only except /tmp — use /tmp for DB when deployed
if os.environ.get("RENDER"):
    DB_PATH = Path("/tmp/ubid_platform.db")
else:
    DB_PATH = BASE_DIR / "ubid_platform.db"

DEPARTMENTS = {
    "SE":    "Shop Establishment",
    "FAC":   "Factories",
    "LAB":   "Labour",
    "KSPCB": "Karnataka SPCB",
}

AUTO_LINK_THRESHOLD  = 0.85
REVIEW_THRESHOLD     = 0.55

W_NAME    = 0.40
W_ADDRESS = 0.30
W_PHONE   = 0.20
W_PINCODE = 0.10

PAN_MATCH_SCORE     = 0.95
GSTIN_MATCH_SCORE   = 0.92
ID_CONFLICT_PENALTY = 0.10

ACTIVE_WINDOW_DAYS  = 180
DORMANT_WINDOW_DAYS = 540

ACTIVITY_WEIGHTS = {
    "renewal":    1.0,
    "inspection": 0.8,
    "filing":     0.9,
    "consumption":0.5,
    "complaint":  0.3,
    "payment":    0.7,
    "closure":   -2.0,
}

SYNTHETIC_PINCODES = ["560001", "560058"]
N_BASE_BUSINESSES  = 80
DUPLICATION_RATE   = 0.60
NOISE_RATE         = 0.25
MISSING_PAN_RATE   = 0.35
MISSING_GSTIN_RATE = 0.40
N_EVENTS_PER_BIZ   = 15
