"""Financial-statement ratios, YoY analysis and going-concern indicators."""
from __future__ import annotations

from .ecl import ModelError
from .store import Store


def _ratios(y: dict) -> dict:
    ebit = y["revenue"] - y["cogs"] - y["opex"]
    ebitda = ebit + y["depreciation"]
    net_debt = y["total_debt"] - y["cash"]
    wc = y["current_assets"] - y["current_liabilities"]
    ta = y["total_assets"]
    # Altman Z'' (non-manufacturers / emerging markets variant)
    z = (6.56 * wc / ta + 3.26 * y["retained_earnings"] / ta + 6.72 * ebit / ta
         + 1.05 * y["equity"] / y["total_liabilities"])
    return {
        "gross_margin_pct": round(100 * (y["revenue"] - y["cogs"]) / y["revenue"], 2),
        "operating_margin_pct": round(100 * ebit / y["revenue"], 2),
        "net_margin_pct": round(100 * y["net_income"] / y["revenue"], 2),
        "current_ratio": round(y["current_assets"] / y["current_liabilities"], 2),
        "quick_ratio": round((y["current_assets"] - y["inventory"]) / y["current_liabilities"], 2),
        "debtor_days": round(365 * y["receivables"] / y["revenue"], 1),
        "inventory_days": round(365 * y["inventory"] / y["cogs"], 1),
        "creditor_days": round(365 * y["payables"] / y["cogs"], 1),
        "cash_conversion_cycle_days": round(
            365 * y["receivables"] / y["revenue"] + 365 * y["inventory"] / y["cogs"]
            - 365 * y["payables"] / y["cogs"], 1),
        "interest_cover": round(ebit / y["interest"], 2) if y["interest"] else None,
        "net_debt_to_ebitda": round(net_debt / ebitda, 2) if ebitda > 0 else None,
        "cash_conversion_ocf_to_net_income": round(y["operating_cash_flow"] / y["net_income"], 2)
        if y["net_income"] > 0 else None,
        "ebit": round(ebit, 1), "ebitda": round(ebitda, 1), "working_capital": round(wc, 1),
        "altman_z_double_prime": round(z, 2),
    }


def financial_ratios(store: Store, company: str, year: str | int) -> dict:
    name = store.company(company)
    if not name:
        raise ModelError(f"Company '{company}' not found. Available: {', '.join(store.financials)}.")
    years = sorted(store.financials[name])
    y = str(year)
    if y not in years:
        raise ModelError(f"No data for {name} in {y}. Available years: {', '.join(years)}.")
    cur = _ratios(store.financials[name][y])
    prior_y = str(int(y) - 1)
    prior = _ratios(store.financials[name][prior_y]) if prior_y in store.financials[name] else None
    raw, praw = store.financials[name][y], store.financials[name].get(prior_y)

    yoy = {}
    if prior:
        yoy["revenue_growth_pct"] = round(100 * (raw["revenue"] / praw["revenue"] - 1), 2)
        yoy["cash_change"] = round(raw["cash"] - praw["cash"], 1)
        for k in ("gross_margin_pct", "operating_margin_pct", "debtor_days", "current_ratio"):
            yoy[f"{k}_change"] = round(cur[k] - prior[k], 2)

    flags = []
    if cur["current_ratio"] < 1:
        flags.append(f"current ratio {cur['current_ratio']} < 1: short-term liabilities exceed current assets")
    if cur["interest_cover"] is not None and cur["interest_cover"] < 2:
        flags.append(f"interest cover {cur['interest_cover']}x < 2x")
    if cur["interest_cover"] is None or (cur["ebit"] <= 0):
        flags.append("operating loss: EBIT does not cover interest")
    if cur["net_debt_to_ebitda"] is not None and cur["net_debt_to_ebitda"] > 4:
        flags.append(f"net debt / EBITDA {cur['net_debt_to_ebitda']}x > 4x")
    if raw["operating_cash_flow"] < 0:
        flags.append("negative operating cash flow")
    if raw["net_income"] > 0 and raw["operating_cash_flow"] < 0.5 * raw["net_income"]:
        flags.append("profit not converting to cash (OCF < 50% of net income): check revenue recognition (IFRS 15) and receivables")
    if raw["equity"] < 0:
        flags.append("negative equity: liabilities exceed assets")
    if cur["altman_z_double_prime"] < 1.1:
        flags.append(f"Altman Z'' {cur['altman_z_double_prime']} < 1.1: distress zone")
    if yoy.get("revenue_growth_pct", 0) > 0 and yoy.get("cash_change", 0) < 0:
        flags.append("revenue up but cash down")
    if prior and prior["debtor_days"] and cur["debtor_days"] / prior["debtor_days"] > 1.2:
        flags.append(f"debtor days up {cur['debtor_days'] - prior['debtor_days']:.1f} days YoY (>20% increase)")

    rating = "Low" if len(flags) <= 1 else "Medium" if len(flags) <= 3 else "High"
    return {"company": name, "year": y, "currency": "GBP millions (fictional data)", "ratios": cur,
            "prior_year_ratios": prior, "yoy": yoy, "going_concern_flags": flags,
            "going_concern_risk": rating, "thresholds": "Low <= 1 flag, Medium 2-3, High >= 4",
            "disclaimer": "Indicators for audit planning, not a going-concern conclusion."}
