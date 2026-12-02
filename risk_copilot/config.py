"""Central configuration. Everything is overridable through environment / .env."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path | None = None) -> None:
    """Tiny .env loader (KEY=VALUE per line). Existing environment variables win."""
    path = path or ROOT / ".env"
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env()

DATA_DIR = Path(os.getenv("RISK_DATA_DIR", ROOT / "data"))
LOG_DIR = Path(os.getenv("RISK_LOG_DIR", ROOT / "logs"))

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
GEMINI_BASE_URL = os.getenv(
    "GEMINI_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/"
)

MAX_TURNS = int(os.getenv("MAX_TURNS", "6"))          # hard cap on tool-call rounds per question
LLM_RETRIES = int(os.getenv("LLM_RETRIES", "4"))       # backoff retries on 429 / 5xx

# --- IFRS 9 model assumptions (kept in one place so they are easy to defend) ---
LGD_DEFAULT = float(os.getenv("LGD", "0.45"))
SCENARIOS = ("base", "upside", "downside")
WEIGHTS_DEFAULT = {"base": 0.50, "upside": 0.20, "downside": 0.30}
PD_MULTIPLIER = {"base": 1.00, "upside": 0.80, "downside": 1.50}
SICR_NOTCHES = 2          # grade downgrade since origination that triggers Stage 2
STAGE2_DPD = 30           # rebuttable presumption in IFRS 9 5.5.11
STAGE3_DPD = 90           # default backstop (B5.5.37)
APPROVAL_LIMIT = float(os.getenv("APPROVAL_LIMIT", "10000"))   # invoice approval threshold
