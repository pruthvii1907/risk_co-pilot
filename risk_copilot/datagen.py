"""Synthetic datasets so the project runs offline and the maths is reproducible.

* loans.csv      : IFRS 9 portfolio snapshot (LendingClub-like schema)
* vendors.csv / invoices.csv : procure-to-pay ledger with 8 planted frauds
* answer_key.json: the planted frauds (used ONLY by tests / evals, never by tools)
* financials.json: three fictional companies, three fiscal years each

Swap in real data with `python -m risk_copilot.lendingclub path/to/loan.csv`.
"""
from __future__ import annotations

import csv
import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

from . import config

GRADES = "ABCDEFG"
BASE_PD = {"A": 0.010, "B": 0.025, "C": 0.050, "D": 0.080, "E": 0.120, "F": 0.180, "G": 0.250}
BASE_RATE = {"A": 6.5, "B": 9.5, "C": 12.5, "D": 15.5, "E": 18.5, "F": 22.0, "G": 25.0}

LOAN_FIELDS = [
    "loan_id", "grade", "orig_grade", "term_months", "months_on_book", "orig_amount",
    "balance", "int_rate", "annual_inc", "dti", "dpd", "purpose", "default_12m",
]


def make_loans(n: int = 5000, seed: int = 42) -> list[dict]:
    rng = random.Random(seed)
    purposes = ["debt_consolidation", "credit_card", "home_improvement", "small_business", "car", "other"]
    rows = []
    for i in range(1, n + 1):
        grade = rng.choices(GRADES, weights=[18, 28, 26, 14, 8, 4, 2])[0]
        gi = GRADES.index(grade)
        # most loans are still at origination grade; some have migrated
        drift = rng.choices([0, 1, 2, 3], weights=[70, 17, 9, 4])[0]
        orig_grade = GRADES[max(0, gi - drift)]
        term = rng.choice([36, 60])
        mob = rng.randint(1, term - 3)
        orig_amount = round(rng.lognormvariate(9.4, 0.55) / 25) * 25
        orig_amount = max(1000, min(orig_amount, 40000))
        balance = round(orig_amount * (1 - mob / term) * rng.uniform(0.95, 1.05), 2)
        annual_inc = round(rng.lognormvariate(11.0, 0.5), -2)
        dti = round(min(48, max(2, rng.gauss(17 + gi * 1.8, 7))), 1)
        p_late = 0.04 + 0.025 * gi
        dpd = 0
        if rng.random() < p_late:
            dpd = rng.choices([12, 35, 60, 95, 130], weights=[34, 30, 18, 10, 8])[0]
        pd_i = BASE_PD[grade] * math.exp(0.035 * (dti - 17))
        if dpd >= 30:
            pd_i *= 2.2
        if dpd > 90:
            pd_i = 0.92
        default = 1 if rng.random() < min(pd_i, 0.97) else 0
        rows.append({
            "loan_id": f"L{i:04d}", "grade": grade, "orig_grade": orig_grade,
            "term_months": term, "months_on_book": mob, "orig_amount": orig_amount,
            "balance": balance, "int_rate": round(BASE_RATE[grade] + rng.uniform(-1.2, 1.2), 2),
            "annual_inc": annual_inc, "dti": dti, "dpd": dpd,
            "purpose": rng.choice(purposes), "default_12m": default,
        })
    return rows


def make_ledger(n_vendors: int = 120, n_invoices: int = 5000, seed: int = 7):
    rng = random.Random(seed)
    limit = config.APPROVAL_LIMIT
    staff = [f"E{i:02d}" for i in range(1, 16)]
    vendors = [{
        "vendor_id": f"V{i:03d}", "name": f"Vendor {i:03d} Ltd",
        "bank_account": f"GB{rng.randint(10**13, 10**14 - 1)}", "created": "2024-01-15",
    } for i in range(1, n_vendors + 1)]

    def pay_date(d: date) -> date:
        p = d + timedelta(days=30)
        while p.weekday() >= 5:
            p += timedelta(days=1)
        return p

    inv, seq = [], {}

    def add(vendor, amount, d, req=None, appr=None, inv_no=None, paid=None):
        seq[vendor] = seq.get(vendor, 0) + 1
        req = req or rng.choice(staff)
        appr = appr or rng.choice([s for s in staff if s != req])
        inv.append({
            "invoice_id": f"INV{len(inv) + 1:05d}", "vendor_id": vendor,
            "invoice_no": inv_no or f"{vendor}-{seq[vendor]:04d}", "amount": round(amount, 2),
            "invoice_date": d.isoformat(), "requested_by": req, "approved_by": appr,
            "paid_date": (paid or pay_date(d)).isoformat(),
        })

    start = date(2025, 1, 6)
    for _ in range(n_invoices - 12):
        v = rng.choice(vendors)["vendor_id"]
        amount = min(rng.lognormvariate(7.3, 0.8), limit * 0.74)
        add(v, amount, start + timedelta(days=rng.randint(0, 330)))

    key = {"duplicate_bank_account": [], "split_invoices": [], "self_approval": [],
           "weekend_payment": [], "duplicate_invoice": []}
    # 1) two shell vendors that share a bank account with a real vendor
    for shell, real in (("V117", "V011"), ("V119", "V042")):
        vendors[int(shell[1:]) - 1]["bank_account"] = vendors[int(real[1:]) - 1]["bank_account"]
        key["duplicate_bank_account"].append(sorted([shell, real]))
    # 2) two split-invoice sequences just under the approval limit
    for v, d0 in (("V033", date(2025, 5, 12)), ("V077", date(2025, 9, 2))):
        ids = []
        for k in range(3):
            add(v, limit * rng.uniform(0.82, 0.97), d0 + timedelta(days=k))
            ids.append(inv[-1]["invoice_id"])
        key["split_invoices"].append({"vendor_id": v, "invoices": ids})
    # 3) two self-approved invoices
    for v, who, d0 in (("V058", "E04", date(2025, 3, 3)), ("V090", "E09", date(2025, 7, 21))):
        add(v, rng.uniform(4000, 7000), d0, req=who, appr=who)
        key["self_approval"].append(inv[-1]["invoice_id"])
    # 4) one payment released on a Saturday
    add("V021", 7300.0, date(2025, 8, 4), paid=date(2025, 8, 30))
    key["weekend_payment"].append(inv[-1]["invoice_id"])
    # 5) one duplicate invoice (same vendor, same number, same amount, paid twice)
    add("V064", 5120.0, date(2025, 4, 14), inv_no="V064-ACME-77")
    add("V064", 5120.0, date(2025, 4, 22), inv_no="V064-ACME-77")
    key["duplicate_invoice"].append([inv[-2]["invoice_id"], inv[-1]["invoice_id"]])
    return vendors, inv, key


def make_financials() -> dict:
    """Three FICTIONAL companies (GBP millions). Replace with Companies House data."""

    def yr(rev, cogs, opex, dep, interest, ni, recv, inv_, pay, cash, ca, cl, ta, tl, debt, eq, re_, ocf):
        return dict(revenue=rev, cogs=cogs, opex=opex, depreciation=dep, interest=interest,
                    net_income=ni, receivables=recv, inventory=inv_, payables=pay, cash=cash,
                    current_assets=ca, current_liabilities=cl, total_assets=ta,
                    total_liabilities=tl, total_debt=debt, equity=eq, retained_earnings=re_,
                    operating_cash_flow=ocf)

    return {
        "Northwind Retail plc": {
            "2022": yr(8200, 5900, 1500, 210, 55, 405, 140, 820, 1210, 610, 1700, 1850, 4200, 2600, 900, 1600, 1100, 640),
            "2023": yr(8550, 6130, 1560, 220, 58, 430, 148, 850, 1260, 640, 1760, 1900, 4300, 2640, 880, 1660, 1180, 670),
            "2024": yr(8900, 6380, 1610, 225, 60, 455, 152, 880, 1300, 660, 1830, 1960, 4400, 2680, 860, 1720, 1260, 700),
        },
        "Helix Components Ltd": {
            "2022": yr(410, 290, 70, 18, 9, 17, 62, 70, 55, 42, 190, 120, 420, 240, 110, 180, 95, 25),
            "2023": yr(480, 345, 78, 20, 14, 14, 92, 88, 58, 25, 215, 150, 470, 295, 160, 175, 104, 6),
            "2024": yr(560, 415, 88, 22, 22, 9, 148, 112, 60, 8, 275, 235, 540, 385, 230, 155, 109, -18),
        },
        "Orbit Foods Ltd": {
            "2022": yr(220, 150, 52, 8, 10, 2, 30, 24, 28, 12, 70, 82, 160, 135, 60, 25, -18, 6),
            "2023": yr(205, 144, 52, 8, 13, -9, 33, 25, 28, 7, 66, 90, 150, 138, 68, 12, -27, -1),
            "2024": yr(190, 140, 50, 8, 15, -18, 36, 26, 27, 3, 62, 98, 138, 140, 75, -2, -45, -9),
        },
    }


def write_all(out: Path | None = None, force: bool = False) -> Path:
    """Write the synthetic bundle. Without force, only files that do not exist yet are created,
    so you can import your own loans.csv and keep the synthetic ledger (or the other way round)."""
    out = Path(out or config.DATA_DIR)
    out.mkdir(parents=True, exist_ok=True)
    names = ["loans.csv", "vendors.csv", "invoices.csv", "financials.json", "answer_key.json"]
    missing = [n for n in names if force or not (out / n).exists()]
    if not missing:
        return out

    def dump(name: str, rows: list[dict], fields: list[str]) -> None:
        if name not in missing:
            return
        with open(out / name, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            w.writerows(rows)

    dump("loans.csv", make_loans(), LOAN_FIELDS)
    vendors, invoices, key = make_ledger()
    dump("vendors.csv", vendors, ["vendor_id", "name", "bank_account", "created"])
    dump("invoices.csv", invoices, list(invoices[0].keys()))
    if "answer_key.json" in missing:
        (out / "answer_key.json").write_text(json.dumps(key, indent=2))
    if "financials.json" in missing:
        (out / "financials.json").write_text(json.dumps(make_financials(), indent=2))
    return out


if __name__ == "__main__":
    print(f"wrote synthetic data to {write_all(force=True)}")
