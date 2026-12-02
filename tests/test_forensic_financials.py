import json

import pytest

from risk_copilot import config, financials, forensic
from risk_copilot.ecl import ModelError
from risk_copilot.store import get_store


@pytest.fixture(scope="module")
def store():
    return get_store()


def test_red_flags_match_the_sealed_answer_key(store):
    key = json.loads((config.DATA_DIR / "answer_key.json").read_text())
    scan = forensic.red_flag_scan(store)
    found = {}
    for f in scan["flags"]:
        found.setdefault(f["flag"], []).append(f)
    # every planted fraud found...
    assert sorted(sorted(f["vendors"]) for f in found["duplicate_bank_account"]) == sorted(key["duplicate_bank_account"])
    assert sorted(f["invoices"] for f in found["split_invoices"]) == sorted(k["invoices"] for k in key["split_invoices"])
    assert sorted(i for f in found["self_approval"] for i in f["invoices"]) == sorted(key["self_approval"])
    assert [i for f in found["weekend_payment"] for i in f["invoices"]] == key["weekend_payment"]
    assert sorted(found["duplicate_invoice"][0]["invoices"]) == sorted(key["duplicate_invoice"][0])
    # ...and nothing else (no false positives in 5,000 invoices)
    assert scan["flag_count"] == 8


def test_vendor_scope_and_errors(store):
    assert forensic.red_flag_scan(store, "V033")["flag_count"] == 1
    assert forensic.red_flag_scan(store, "V001")["rating"] == "Low"
    with pytest.raises(ModelError):
        forensic.red_flag_scan(store, "V999")


def test_financial_ratios_values(store):
    n = financials.financial_ratios(store, "Northwind", 2024)["ratios"]
    assert n["gross_margin_pct"] == pytest.approx(100 * (8900 - 6380) / 8900, abs=0.01)
    assert n["current_ratio"] == pytest.approx(1830 / 1960, abs=0.01)


def test_going_concern_ordering(store):
    h = financials.financial_ratios(store, "Helix", 2024)
    n = financials.financial_ratios(store, "Northwind", 2024)
    o = financials.financial_ratios(store, "Orbit", 2024)
    assert (n["going_concern_risk"], h["going_concern_risk"], o["going_concern_risk"]) == ("Low", "High", "High")
    assert any("revenue up but cash down" in f for f in h["going_concern_flags"])
    assert any("negative equity" in f for f in o["going_concern_flags"])


def test_financial_errors(store):
    with pytest.raises(ModelError):
        financials.financial_ratios(store, "Acme", 2024)
    with pytest.raises(ModelError):
        financials.financial_ratios(store, "Helix", 1999)
