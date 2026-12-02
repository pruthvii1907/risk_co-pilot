"""Custom MCP server (FastMCP, stdio). Every tool is deterministic and returns JSON text.

The LLM never calculates: it picks a tool, the server runs it, the LLM explains the result.
Errors are returned as readable JSON ({"error": ...}) so the agent can recover or admit failure.
"""
from __future__ import annotations

import os
import json
from typing import Callable
import csv
from pathlib import Path
from typing import Any, Callable
from pathlib import Path

from mcp.server.fastmcp import FastMCP

from . import ecl, financials, forensic
from .store import get_store

mcp = FastMCP("risk-copilot")

VENDOR_COLUMNS = ["vendor_id", "name", "bank_account"]

def _resolve_data_dir() -> Path:
    # Optional override for deployments with a different folder layout.
    override = os.getenv("RISK_COPILOT_DATA_DIR")
    if override:
        path = Path(override).expanduser().resolve()
        if not path.is_dir():
            raise FileNotFoundError(f"Data directory does not exist: {path}")
        return path

    # Find <project-root>/data, regardless of how deeply this module is nested.
    for parent in Path(__file__).resolve().parents:
        candidate = parent / "data"
        if candidate.is_dir():
            return candidate

    raise FileNotFoundError(
        "Could not find a 'data' directory above the MCP server. "
        "Expected <project-root>/data."
    )

DATA_DIR = _resolve_data_dir()

def _run(fn: Callable[[], Any]) -> str:
    try:
        return json.dumps(fn(), default=str)
    except ecl.ModelError as exc:
        return json.dumps({"error": str(exc)})
    except Exception as exc:  # never leak a stack trace to the model
        return json.dumps({"error": f"internal error: {type(exc).__name__}"})


def load_vendors() -> list[dict[str, str]]:
    path = DATA_DIR / "vendors v.csv"

    with path.open("r", encoding="utf-8", newline="") as file:
        reader = csv.DictReader(file)

        if reader.fieldnames != VENDOR_COLUMNS:
            raise ValueError(
                f"{path.name} has the wrong headers: {reader.fieldnames}"
            )

        rows = list(reader)

    seen_ids: set[str] = set()

    for line_no, row in enumerate(rows, start=2):
        if any(
            not (row.get(column) or "").strip()
            for column in VENDOR_COLUMNS
        ):
            raise ValueError(f"{path.name}, row {line_no}: missing vendor data.")

        vendor_id = row["vendor_id"].strip()
        if vendor_id in seen_ids:
            raise ValueError(f"{path.name}, row {line_no}: duplicate vendor_id.")

        seen_ids.add(vendor_id)

    return rows


@mcp.tool()
def list_vendors() -> str:
    """List vendor IDs and names. Do not return bank account details."""
    return _run(
        lambda: [
            {
                "vendor_id": row["vendor_id"].strip(),
                "name": row["name"].strip(),
            }
            for row in load_vendors()
        ]
    )

@mcp.tool()
def portfolio_summary() -> str:
    """Overview of the loan book: loan count, balance by grade, loans per IFRS 9 stage, largest Stage 3 loans."""
    return _run(lambda: ecl.portfolio_summary(get_store()))


@mcp.tool()
def get_borrower_profile(loan_id: str) -> str:
    """Raw facts for one loan (grade, balance, dpd, dti, income, term). loan_id like 'L0042' or just 42."""
    return _run(lambda: dict(ecl.get_loan(get_store(), loan_id)))


@mcp.tool()
def classify_stage(loan_id: str) -> str:
    """IFRS 9 staging for one loan: Stage 1 performing, Stage 2 SICR (30+ dpd or 2+ grade notches), Stage 3 (>90 dpd). Returns reasons."""
    return _run(lambda: ecl.classify_stage(ecl.get_loan(get_store(), loan_id)))


@mcp.tool()
def estimate_pd(loan_id: str) -> str:
    """Probability of default for one loan: 12-month PD for Stage 1, lifetime PD for Stage 2, 100% for Stage 3."""
    return _run(lambda: ecl.estimate_pd(get_store(), ecl.get_loan(get_store(), loan_id)))


@mcp.tool()
def compute_ecl(loan_id: str, w_base: float | None = None, w_upside: float | None = None,
                w_downside: float | None = None, lgd: float | None = None) -> str:
    """Scenario-weighted expected credit loss (PD x LGD x EAD) for ONE loan. Optional scenario weights (must sum to 1, give all three) and lgd (default 0.45)."""
    def go():
        s = get_store()
        w = ecl.normalise_weights(w_base, w_upside, w_downside)
        return ecl.compute_ecl(s, ecl.get_loan(s, loan_id), weights=w, lgd=lgd)
    return _run(go)


@mcp.tool()
def portfolio_ecl(w_base: float | None = None, w_upside: float | None = None,
                  w_downside: float | None = None, lgd: float | None = None) -> str:
    """Total ECL for the whole book, split by Stage 1/2/3 with coverage ratios and the Stage 2 vs Stage 1 cliff. Optional scenario weights and lgd."""
    def go():
        w = ecl.normalise_weights(w_base, w_upside, w_downside)
        return ecl.portfolio_ecl(get_store(), weights=w, lgd=lgd)
    return _run(go)




@mcp.tool()
def sensitivity(parameter: str, values: list[float]) -> str:
    """Re-run portfolio ECL while flexing one assumption. parameter: 'downside_weight' (0-1), 'lgd' (0-1) or 'pd_multiplier' (e.g. 1.2). values: list of numbers to test."""
    return _run(lambda: ecl.sensitivity(get_store(), parameter, values))


@mcp.tool()
def validate_pd_model() -> str:
    """Back-test the PD model: AUC, Gini and predicted-vs-observed default rate per grade."""
    return _run(lambda: ecl.validate_pd(get_store()))


@mcp.tool()
def risk_rating(loan_id: str) -> str:
    """Deterministic Low/Medium/High risk score (0-100) for one borrower with every contributing factor and the borrower's ECL."""
    return _run(lambda: ecl.risk_rating(get_store(), ecl.get_loan(get_store(), loan_id)))


@mcp.tool()
def red_flag_scan(vendor_id: str | None = None) -> str:
    """Forensic tests over the invoice ledger: duplicate bank accounts, split invoices under the approval limit, self-approval, weekend payments, duplicate invoices. Pass vendor_id like 'V033' for one vendor, or omit for all."""
    return _run(lambda: forensic.red_flag_scan(get_store(), vendor_id))


def _company_blurb() -> str:
    try:
        st = get_store()
        return "Available: " + "; ".join(f"{n} ({', '.join(sorted(y))})" for n, y in st.financials.items()) + "."
    except Exception:  # noqa: BLE001
        return ""


@mcp.tool(description="Margins, liquidity, working-capital days, leverage, Altman Z'', YoY changes and "
                      "going-concern flags for one company-year. " + _company_blurb())
def financial_ratios(company: str, year: int) -> str:
    return _run(lambda: financials.financial_ratios(get_store(), company, year))


def main() -> None:
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
