"""Load YOUR data. Validate first, write nothing unless everything is valid.

    python -m risk_copilot.importer --template                      # write CSV templates to data/templates/
    python -m risk_copilot.importer --loans my_loans.csv            # any subset of the four inputs
    python -m risk_copilot.importer --vendors v.csv --invoices i.csv
    python -m risk_copilot.importer --financials fin.csv
    python -m risk_copilot.importer --loans my_loans.csv --check    # validate only

Files you do not import keep whatever is in data/ (synthetic by default).
Previous files are copied to data/_previous/ before being replaced.
"""
from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from datetime import date
from pathlib import Path

from . import config
from .datagen import GRADES, LOAN_FIELDS

LOAN_REQUIRED = ["loan_id", "grade", "term_months", "balance", "annual_inc", "dti", "dpd", "default_12m"]
LOAN_DEFAULTS = {"orig_grade": None, "months_on_book": "0", "orig_amount": None, "int_rate": "0", "purpose": "other"}
VENDOR_COLS = ["vendor_id", "name", "bank_account"]
INVOICE_COLS = ["invoice_id", "vendor_id", "invoice_no", "amount", "invoice_date", "requested_by", "approved_by", "paid_date"]
FIN_FIELDS = ["revenue", "cogs", "opex", "depreciation", "interest", "net_income", "receivables", "inventory",
              "payables", "cash", "current_assets", "current_liabilities", "total_assets", "total_liabilities",
              "total_debt", "equity", "retained_earnings", "operating_cash_flow"]

EXAMPLE = {
    "loans.csv": dict(loan_id="L0001", grade="B", orig_grade="B", term_months=36, months_on_book=12, orig_amount=10000,
                      balance=6700, int_rate=10.5, annual_inc=65000, dti=18.2, dpd=0, purpose="car", default_12m=0),
    "vendors.csv": dict(vendor_id="V001", name="Acme Supplies Ltd", bank_account="GB29NWBK60161331926819"),
    "invoices.csv": dict(invoice_id="INV00001", vendor_id="V001", invoice_no="ACME-0001", amount=2450.00,
                         invoice_date="2025-03-03", requested_by="E01", approved_by="E02", paid_date="2025-04-02"),
    "financials.csv": dict(company="Example Ltd", year=2024, revenue=1000, cogs=600, opex=250, depreciation=30,
                           interest=15, net_income=70, receivables=120, inventory=90, payables=80, cash=60,
                           current_assets=300, current_liabilities=220, total_assets=800, total_liabilities=450,
                           total_debt=200, equity=350, retained_earnings=180, operating_cash_flow=95),
}


class Problems(list):
    def add(self, where: str, msg: str):
        if len(self) < 40:
            self.append(f"{where}: {msg}")


def _read(path: Path, required: list[str], where: str, problems: Problems) -> list[dict]:
    if not path.exists():
        problems.add(where, f"file not found: {path}")
        return []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        cols = [c.strip() for c in (reader.fieldnames or [])]
        missing = [c for c in required if c not in cols]
        if missing:
            problems.add(where, f"missing columns {missing}; found {cols}")
            return []
        rows = [{k.strip(): (v or "").strip() for k, v in r.items() if k} for r in reader]
    if not rows:
        problems.add(where, "file has no data rows")
    return rows


def _num(v: str, where: str, col: str, problems: Problems, lo=None, hi=None, integer=False):
    try:
        x = float(v.replace(",", ""))
    except ValueError:
        problems.add(where, f"{col}='{v}' is not a number")
        return None
    if lo is not None and x < lo or hi is not None and x > hi:
        problems.add(where, f"{col}={x:g} outside [{lo}, {hi}]")
        return None
    return int(x) if integer else x


def check_loans(path: Path, problems: Problems) -> list[dict]:
    rows = _read(path, LOAN_REQUIRED, "loans", problems)
    out, seen = [], set()
    for n, r in enumerate(rows, start=2):
        w = f"loans row {n}"
        lid = r["loan_id"]
        if not lid or lid in seen:
            problems.add(w, f"loan_id '{lid}' is empty or duplicated")
        seen.add(lid)
        if r["grade"] not in GRADES:
            problems.add(w, f"grade '{r['grade']}' must be one of {', '.join(GRADES)} (map your own scale first)")
        og = r.get("orig_grade") or r["grade"]
        if og not in GRADES:
            problems.add(w, f"orig_grade '{og}' must be one of {', '.join(GRADES)}")
        row = {"loan_id": lid, "grade": r["grade"], "orig_grade": og}
        row["term_months"] = _num(r["term_months"], w, "term_months", problems, 1, 600, True)
        row["months_on_book"] = _num(r.get("months_on_book") or "0", w, "months_on_book", problems, 0, 600, True)
        row["balance"] = _num(r["balance"], w, "balance", problems, 0.01)
        row["orig_amount"] = _num(r.get("orig_amount") or r["balance"], w, "orig_amount", problems, 0.01)
        row["int_rate"] = _num(r.get("int_rate") or "0", w, "int_rate", problems, 0, 100)
        row["annual_inc"] = _num(r["annual_inc"], w, "annual_inc", problems, 1)
        row["dti"] = _num(r["dti"], w, "dti", problems, 0, 1000)
        row["dpd"] = _num(r["dpd"], w, "dpd", problems, 0, 5000, True)
        row["purpose"] = r.get("purpose") or "other"
        row["default_12m"] = _num(r["default_12m"], w, "default_12m", problems, 0, 1, True)
        out.append(row)
    if out and not problems:
        d = sum(r["default_12m"] for r in out)
        if d == 0 or d == len(out):
            problems.add("loans", "default_12m is all 0 or all 1: PD cannot be calibrated")
    return out


def check_vendors(path: Path, problems: Problems) -> list[dict]:
    rows = _read(path, VENDOR_COLS, "vendors", problems)
    seen = set()
    for n, r in enumerate(rows, start=2):
        if not r["vendor_id"] or r["vendor_id"] in seen:
            problems.add(f"vendors row {n}", f"vendor_id '{r['vendor_id']}' is empty or duplicated")
        seen.add(r["vendor_id"])
        if not r["bank_account"]:
            problems.add(f"vendors row {n}", "bank_account is empty (the duplicate-account test needs it)")
        r.setdefault("created", "")
    return rows


def check_invoices(path: Path, vendor_ids: set[str] | None, problems: Problems) -> list[dict]:
    rows = _read(path, INVOICE_COLS, "invoices", problems)
    seen = set()
    for n, r in enumerate(rows, start=2):
        w = f"invoices row {n}"
        if not r["invoice_id"] or r["invoice_id"] in seen:
            problems.add(w, f"invoice_id '{r['invoice_id']}' is empty or duplicated")
        seen.add(r["invoice_id"])
        r["amount"] = _num(r["amount"], w, "amount", problems, 0)
        for col in ("invoice_date", "paid_date"):
            try:
                date.fromisoformat(r[col])
            except ValueError:
                problems.add(w, f"{col}='{r[col]}' must be YYYY-MM-DD")
        if vendor_ids is not None and r["vendor_id"] not in vendor_ids:
            problems.add(w, f"vendor_id '{r['vendor_id']}' is not in vendors")
    return rows


def check_financials(path: Path, problems: Problems) -> dict:
    rows = _read(path, ["company", "year"] + FIN_FIELDS, "financials", problems)
    out: dict = {}
    for n, r in enumerate(rows, start=2):
        w = f"financials row {n}"
        year = str(_num(r["year"], w, "year", problems, 1900, 2100, True))
        vals = {f: _num(r[f], w, f, problems) for f in FIN_FIELDS}
        if any(v is None for v in vals.values()):
            continue
        for f in ("revenue", "cogs", "current_liabilities", "total_assets", "total_liabilities"):
            if vals[f] <= 0:
                problems.add(w, f"{f} must be > 0 (ratios divide by it)")
        gap = abs(vals["total_assets"] - vals["total_liabilities"] - vals["equity"])
        if vals["total_assets"] > 0 and gap > 0.02 * vals["total_assets"]:
            problems.add(w, f"balance sheet does not balance: assets {vals['total_assets']:g} vs "
                            f"liabilities + equity {vals['total_liabilities'] + vals['equity']:g}")
        if r["company"] in out and year in out[r["company"]]:
            problems.add(w, f"duplicate {r['company']} {year}")
        out.setdefault(r["company"], {})[year] = vals
    return out


def _write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def write_templates(out: Path) -> Path:
    t = out / "templates"
    t.mkdir(parents=True, exist_ok=True)
    for name, ex in EXAMPLE.items():
        rows = [ex]
        if name == "loans.csv":      # PD calibration needs at least one default and one non-default
            rows.append({**ex, "loan_id": "L0002", "grade": "E", "orig_grade": "C", "balance": 2100, "dpd": 95,
                         "dti": 33.5, "default_12m": 1})
        _write_csv(t / name, rows, list(ex))
    return t


def run(loans=None, vendors=None, invoices=None, financials=None, check_only=False, data_dir: Path | None = None) -> list[str]:
    """Returns a list of problems (empty = success). Writes only if the list is empty and not check_only."""
    data_dir = Path(data_dir or config.DATA_DIR)
    problems = Problems()
    l = check_loans(Path(loans), problems) if loans else None
    v = check_vendors(Path(vendors), problems) if vendors else None
    vendor_ids = {r["vendor_id"] for r in v} if v is not None else (
        {r["vendor_id"] for r in csv.DictReader(open(data_dir / "vendors.csv"))} if (data_dir / "vendors.csv").exists() else None)
    i = check_invoices(Path(invoices), vendor_ids, problems) if invoices else None
    f = check_financials(Path(financials), problems) if financials else None
    if problems or check_only:
        return list(problems)
    data_dir.mkdir(parents=True, exist_ok=True)
    backup = data_dir / "_previous"
    for name, payload in (("loans.csv", l), ("vendors.csv", v), ("invoices.csv", i), ("financials.json", f)):
        if payload is not None and (data_dir / name).exists():
            backup.mkdir(exist_ok=True)
            shutil.copy2(data_dir / name, backup / name)
    if l is not None:
        _write_csv(data_dir / "loans.csv", l, LOAN_FIELDS)
    if v is not None:
        _write_csv(data_dir / "vendors.csv", v, ["vendor_id", "name", "bank_account", "created"])
    if i is not None:
        _write_csv(data_dir / "invoices.csv", i, INVOICE_COLS)
    if f is not None:
        (data_dir / "financials.json").write_text(json.dumps(f, indent=2))
    if any(x is not None for x in (l, v, i, f)):          # the planted-fraud key no longer describes this data
        (data_dir / "answer_key.json").unlink(missing_ok=True)
    return []


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="risk_copilot.importer", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--loans"), ap.add_argument("--vendors"), ap.add_argument("--invoices"), ap.add_argument("--financials")
    ap.add_argument("--check", action="store_true", help="validate only, write nothing")
    ap.add_argument("--template", action="store_true", help="write example CSV templates to data/templates/")
    ap.add_argument("--data-dir", type=Path, default=config.DATA_DIR)
    a = ap.parse_args(argv)
    if a.template:
        print(f"templates written to {write_templates(a.data_dir)}")
        return 0
    if not any((a.loans, a.vendors, a.invoices, a.financials)):
        ap.print_help()
        return 2
    problems = run(a.loans, a.vendors, a.invoices, a.financials, a.check, a.data_dir)
    if problems:
        print(f"{len(problems)} problem(s), nothing was written:")
        for p in problems:
            print("  -", p)
        return 1
    print("valid." if a.check else f"imported into {a.data_dir} (old files saved in _previous/)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
