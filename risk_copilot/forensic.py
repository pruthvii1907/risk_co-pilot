"""Procure-to-pay red-flag tests. Deterministic; each flag cites the evidence rows."""
from __future__ import annotations

from collections import defaultdict
from datetime import date

from . import config
from .ecl import ModelError
from .store import Store


def _d(s: str) -> date:
    return date.fromisoformat(s)


def duplicate_bank_accounts(store: Store) -> list[dict]:
    by_acct = defaultdict(list)
    for v in store.vendors.values():
        by_acct[v["bank_account"]].append(v["vendor_id"])
    return [{"flag": "duplicate_bank_account", "severity": "high", "vendors": sorted(ids),
             "detail": f"{len(ids)} vendors share bank account {acct}"}
            for acct, ids in by_acct.items() if len(ids) > 1]


def split_invoices(store: Store, window_days: int = 3) -> list[dict]:
    """>= 2 invoices from one vendor within `window_days`, each in 80-100% of the approval limit,
    that together exceed the limit (classic threshold avoidance)."""
    limit = config.APPROVAL_LIMIT
    near = defaultdict(list)
    for i in store.invoices:
        if 0.8 * limit <= i["amount"] < limit:
            near[i["vendor_id"]].append(i)
    out = []
    for vid, items in near.items():
        items.sort(key=lambda r: r["invoice_date"])
        cluster = [items[0]]
        for it in items[1:]:
            if (_d(it["invoice_date"]) - _d(cluster[-1]["invoice_date"])).days <= window_days:
                cluster.append(it)
            else:
                if len(cluster) >= 2 and sum(c["amount"] for c in cluster) >= limit:
                    out.append(_split(vid, cluster, limit))
                cluster = [it]
        if len(cluster) >= 2 and sum(c["amount"] for c in cluster) >= limit:
            out.append(_split(vid, cluster, limit))
    return out


def _split(vid, cluster, limit, window=3):
    total = round(sum(c["amount"] for c in cluster), 2)
    return {"flag": "split_invoices", "severity": "high", "vendors": [vid],
            "invoices": [c["invoice_id"] for c in cluster],
            "detail": f"{len(cluster)} invoices of 80-100% of the {limit:,.0f} limit within "
                      f"{window} days, total {total:,.2f}"}


def self_approval(store: Store) -> list[dict]:
    return [{"flag": "self_approval", "severity": "high", "vendors": [i["vendor_id"]],
             "invoices": [i["invoice_id"]],
             "detail": f"{i['requested_by']} requested and approved {i['amount']:,.2f}"}
            for i in store.invoices if i["requested_by"] == i["approved_by"]]


def weekend_payments(store: Store) -> list[dict]:
    return [{"flag": "weekend_payment", "severity": "medium", "vendors": [i["vendor_id"]],
             "invoices": [i["invoice_id"]],
             "detail": f"paid {i['paid_date']} ({_d(i['paid_date']).strftime('%A')}), {i['amount']:,.2f}"}
            for i in store.invoices if _d(i["paid_date"]).weekday() >= 5]


def duplicate_invoices(store: Store) -> list[dict]:
    seen = defaultdict(list)
    for i in store.invoices:
        seen[(i["vendor_id"], i["invoice_no"], i["amount"])].append(i["invoice_id"])
    return [{"flag": "duplicate_invoice", "severity": "high", "vendors": [k[0]], "invoices": ids,
             "detail": f"invoice number {k[1]} for {k[2]:,.2f} appears {len(ids)} times"}
            for k, ids in seen.items() if len(ids) > 1]


TESTS = {
    "duplicate_bank_account": duplicate_bank_accounts, "split_invoices": split_invoices,
    "self_approval": self_approval, "weekend_payment": weekend_payments,
    "duplicate_invoice": duplicate_invoices,
}


def red_flag_scan(store: Store, vendor_id: str | None = None) -> dict:
    flags = [f for fn in TESTS.values() for f in fn(store)]
    if vendor_id:
        vid = vendor_id.strip().upper()
        if vid not in store.vendors:
            raise ModelError(f"Vendor '{vendor_id}' not found (ids look like V001..V{len(store.vendors):03d}).")
        flags = [f for f in flags if vid in f["vendors"]]
    score = sum(3 if f["severity"] == "high" else 1 for f in flags)
    if vendor_id:
        rating = "Low" if score == 0 else "Medium" if score < 4 else "High"
    else:
        rating = None
    return {"scope": vendor_id.upper() if vendor_id else "all vendors",
            "invoices_tested": len(store.invoices), "tests_run": len(TESTS),
            "flag_count": len(flags), "risk_points": score, "rating": rating, "flags": flags,
            "note": "A flag is a red flag, not proof of fraud. Intent and concealment need investigation (ISA 240)."}
