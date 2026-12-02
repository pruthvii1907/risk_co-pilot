"""Convert the Kaggle LendingClub `loan.csv` into this project's loans.csv.

    python -m risk_copilot.lendingclub path/to/loan.csv --rows 20000

Honest mapping notes (put these in your write-up):
  * only loans still carrying a balance, or charged off, are kept
  * LendingClub has no origination-vs-current grade, so orig_grade = grade and the
    "2-notch downgrade" SICR trigger never fires; staging is driven by days past due
  * dpd is approximated from loan_status buckets (Late 16-30 -> 20, Late 31-120 -> 75, Default/Charged Off -> 120)
  * default_12m = 1 for Charged Off / Default, which is a lifetime flag, not strictly 12-month
"""
from __future__ import annotations

import argparse
import csv
import re
from datetime import datetime
from pathlib import Path

from . import config
from .datagen import LOAN_FIELDS

DPD = {"Current": 0, "Fully Paid": 0, "In Grace Period": 10, "Late (16-30 days)": 20,
       "Late (31-120 days)": 75, "Default": 120, "Charged Off": 120}


def _num(x: str) -> float:
    return float(re.sub(r"[^\d.\-]", "", x or "") or 0)


def _month(x: str):
    try:
        return datetime.strptime(x, "%b-%Y")
    except (ValueError, TypeError):
        return None


def convert(src: Path, out_dir: Path, rows: int = 20000) -> int:
    kept = []
    with open(src, newline="", encoding="utf-8", errors="ignore") as fh:
        for r in csv.DictReader(fh):
            status = r.get("loan_status", "")
            if status not in DPD or r.get("grade") not in list("ABCDEFG"):
                continue
            term = int(_num(r["term"]))
            amount = _num(r["loan_amnt"])
            bal = _num(r.get("out_prncp", "")) or (amount - _num(r.get("total_rec_prncp", "")) if status in ("Charged Off", "Default") else 0)
            if bal <= 0:
                continue
            issue, last = _month(r.get("issue_d")), _month(r.get("last_pymnt_d"))
            mob = max(1, min(term - 1, ((last or issue).year - issue.year) * 12 + (last or issue).month - issue.month)) if issue else 1
            kept.append({
                "loan_id": f"L{len(kept) + 1:04d}", "grade": r["grade"], "orig_grade": r["grade"],
                "term_months": term, "months_on_book": mob, "orig_amount": amount, "balance": round(bal, 2),
                "int_rate": _num(r["int_rate"]), "annual_inc": _num(r["annual_inc"]) or 1, "dti": _num(r.get("dti", "")),
                "dpd": DPD[status], "purpose": r.get("purpose", "other"),
                "default_12m": 1 if status in ("Charged Off", "Default") else 0})
            if len(kept) >= rows:
                break
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / "loans.csv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=LOAN_FIELDS)
        w.writeheader()
        w.writerows(kept)
    return len(kept)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("csv", type=Path)
    ap.add_argument("--rows", type=int, default=20000)
    ap.add_argument("--out", type=Path, default=config.DATA_DIR)
    a = ap.parse_args()
    print(f"wrote {convert(a.csv, a.out, a.rows)} loans to {a.out / 'loans.csv'}")
