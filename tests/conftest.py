import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("RISK_LOG_DIR", tempfile.mkdtemp(prefix="risk-logs-"))

# tests always run on a fresh synthetic dataset, never on the user's imported data
os.environ["RISK_DATA_DIR"] = tempfile.mkdtemp(prefix="risk-data-")
