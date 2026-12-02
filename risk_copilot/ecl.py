"""IFRS 9 expected-credit-loss engine. Pure functions, no I/O, no LLM.

Simplifications (stated on purpose, an auditor will ask):
  * ECL is undiscounted (discounting at the EIR would lower it slightly)
  * EAD = outstanding balance (no undrawn commitments or CCF)
  * LGD is a flat assumption, not modelled
  * PD is the smoothed empirical default rate by grade among performing loans
  * Scenario effect is a PD multiplier (base 1.0, upside 0.8, downside 1.5)
"""
from __future__ import annotations

from . import config
from .datagen import GRADES
from .store import Store


class ModelError(ValueError):
    """Raised for bad inputs; the MCP layer turns it into readable text."""


# ---------------------------------------------------------------- helpers
def get_loan(store: Store, loan_id: str) -> dict:
    lid = str(loan_id).strip().upper()
    if lid.isdigit():
        lid = f"L{int(lid):04d}"
    if lid not in store.loans:
        raise ModelError(f"Loan '{loan_id}' not found (valid ids look like L0001..L{len(store.loans):04d}).")
    return store.loans[lid]


def normalise_weights(w_base=None, w_upside=None, w_downside=None) -> dict:
    if w_base is None and w_upside is None and w_downside is None:
        return dict(config.WEIGHTS_DEFAULT)
    if None in (w_base, w_upside, w_downside):
        raise ModelError("Provide all three scenario weights (base, upside, downside) or none.")
    w = {"base": float(w_base), "upside": float(w_upside), "downside": float(w_downside)}
    if any(v < 0 for v in w.values()):
        raise ModelError("Scenario weights must be non-negative.")
    total = sum(w.values())
    if abs(total - 1.0) > 1e-6:
        if abs(total - 100.0) < 1e-6:          # user typed percentages
            w = {k: v / 100 for k, v in w.items()}
        else:
            raise ModelError(f"Scenario weights must sum to 1 (got {total:g}).")
    return w


# ---------------------------------------------------------------- staging
def classify_stage(loan: dict) -> dict:
    reasons, stage = [], 1
    notches = GRADES.index(loan["grade"]) - GRADES.index(loan["orig_grade"])
    if loan["dpd"] > config.STAGE3_DPD:
        stage = 3
        reasons.append(f"{loan['dpd']} days past due (> {config.STAGE3_DPD}): credit-impaired / default backstop")
    else:
        if loan["dpd"] >= config.STAGE2_DPD:
            stage = 2
            reasons.append(f"{loan['dpd']} days past due (>= {config.STAGE2_DPD}): 30-dpd rebuttable presumption of SICR")
        if notches >= config.SICR_NOTCHES:
            stage = 2
            reasons.append(f"grade moved {loan['orig_grade']} -> {loan['grade']} ({notches} notches >= {config.SICR_NOTCHES}): SICR")
    if not reasons:
        reasons.append("performing, no SICR trigger")
    return {"loan_id": loan["loan_id"], "stage": stage, "dpd": loan["dpd"],
            "grade": loan["grade"], "orig_grade": loan["orig_grade"],
            "grade_notches": notches, "reasons": reasons}


# ---------------------------------------------------------------- PD
def grade_pd_table(store: Store, prior_weight: float = 20.0) -> dict:
    """Smoothed empirical 12m PD per grade, from loans that were performing (dpd <= 90)."""
    perf = [l for l in store.loans.values() if l["dpd"] <= config.STAGE3_DPD]
    overall = sum(l["default_12m"] for l in perf) / len(perf)
    table = {}
    for g in GRADES:
        grp = [l for l in perf if l["grade"] == g]
        d = sum(l["default_12m"] for l in grp)
        table[g] = (d + prior_weight * overall) / (len(grp) + prior_weight)
    return table


def lifetime_pd(pd12: float, remaining_months: int) -> float:
    years = max(1.0, remaining_months / 12)
    return 1 - (1 - pd12) ** years


def _raw_pd(store: Store, loan: dict, stage: int | None = None) -> tuple[int, float, float, str, int]:
    """Unrounded PD used for calculation: (stage, pd12, pd_used, basis, remaining_months)."""
    stage = stage or classify_stage(loan)["stage"]
    pd12 = grade_pd_table(store)[loan["grade"]]
    remaining = max(1, loan["term_months"] - loan["months_on_book"])
    if stage == 1:
        return stage, pd12, pd12, "12-month PD", remaining
    if stage == 2:
        return stage, pd12, lifetime_pd(pd12, remaining), f"lifetime PD over {remaining} remaining months", remaining
    return stage, pd12, 1.0, "credit-impaired: PD = 100%", remaining


def estimate_pd(store: Store, loan: dict, stage: int | None = None) -> dict:
    stage, pd12, used, basis, remaining = _raw_pd(store, loan, stage)
    return {"loan_id": loan["loan_id"], "stage": stage, "grade": loan["grade"],
            "pd_12m": round(pd12, 4), "pd_used": round(used, 4), "basis": basis,
            "remaining_months": remaining}


# ---------------------------------------------------------------- ECL
def _loan_scenarios(pd_used: float, ead: float, lgd: float, mult: dict, weights: dict) -> tuple[dict, float]:
    """Per-scenario PD/ECL and the probability-weighted ECL (summed unrounded, rounded once)."""
    per, total = {}, 0.0
    for s in config.SCENARIOS:
        # a credit-impaired exposure (PD = 100%) cannot get *more* defaulted or less defaulted
        # under a macro scenario: the scenarios only move PD for performing loans
        pd_s = 1.0 if pd_used >= 1.0 else min(1.0, pd_used * mult[s])
        ecl_s = pd_s * lgd * ead
        per[s] = {"pd": round(pd_s, 4), "ecl": round(ecl_s, 2)}
        total += weights[s] * ecl_s
    return per, round(total, 2)


def compute_ecl(store: Store, loan: dict, weights: dict | None = None,
                lgd: float | None = None, pd_mult: dict | None = None) -> dict:
    weights = weights or dict(config.WEIGHTS_DEFAULT)
    lgd = config.LGD_DEFAULT if lgd is None else lgd
    mult = pd_mult or config.PD_MULTIPLIER
    stage, _, pd_used, basis, _ = _raw_pd(store, loan)
    per, total = _loan_scenarios(pd_used, loan["balance"], lgd, mult, weights)
    return {"loan_id": loan["loan_id"], "stage": stage, "ead": loan["balance"], "lgd": lgd,
            "pd_basis": basis, "pd_used": round(pd_used, 4), "scenario_weights": weights,
            "scenarios": per, "weighted_ecl": total,
            "coverage_pct": round(100 * total / loan["balance"], 2) if loan["balance"] else 0.0}


def portfolio_ecl(store: Store, weights: dict | None = None, lgd: float | None = None,
                  pd_multiplier: float = 1.0) -> dict:
    weights = weights or dict(config.WEIGHTS_DEFAULT)
    lgd = config.LGD_DEFAULT if lgd is None else lgd
    mult = {s: m * pd_multiplier for s, m in config.PD_MULTIPLIER.items()}
    table = grade_pd_table(store)
    stages = {1: {"loans": 0, "ead": 0.0, "ecl": 0.0}, 2: {"loans": 0, "ead": 0.0, "ecl": 0.0},
              3: {"loans": 0, "ead": 0.0, "ecl": 0.0}}
    for loan in store.loans.values():
        st = classify_stage(loan)["stage"]
        pd12 = table[loan["grade"]]
        remaining = max(1, loan["term_months"] - loan["months_on_book"])
        pd_used = pd12 if st == 1 else lifetime_pd(pd12, remaining) if st == 2 else 1.0
        _, ecl = _loan_scenarios(pd_used, loan["balance"], lgd, mult, weights)
        s = stages[st]
        s["loans"] += 1
        s["ead"] += loan["balance"]
        s["ecl"] += ecl
    out_stages = {}
    for st, s in stages.items():
        out_stages[f"stage_{st}"] = {
            "loans": s["loans"], "ead": round(s["ead"], 2), "ecl": round(s["ecl"], 2),
            "coverage_pct": round(100 * s["ecl"] / s["ead"], 2) if s["ead"] else 0.0}
    total_ead = sum(s["ead"] for s in stages.values())
    total_ecl = sum(s["ecl"] for s in stages.values())
    c1, c2 = out_stages["stage_1"]["coverage_pct"], out_stages["stage_2"]["coverage_pct"]
    return {"loans": len(store.loans), "total_ead": round(total_ead, 2), "total_ecl": round(total_ecl, 2),
            "coverage_pct": round(100 * total_ecl / total_ead, 2), "stages": out_stages,
            "cliff_ratio_stage2_vs_stage1": round(c2 / c1, 2) if c1 else None,
            "assumptions": {"lgd": lgd, "scenario_weights": weights, "pd_multipliers": mult,
                            "discounting": "none", "ead": "outstanding balance"}}


def sensitivity(store: Store, parameter: str, values: list[float]) -> dict:
    """Re-run portfolio ECL while flexing one assumption."""
    parameter = parameter.strip().lower()
    if parameter not in {"downside_weight", "lgd", "pd_multiplier"}:
        raise ModelError("parameter must be one of: downside_weight, lgd, pd_multiplier.")
    if not values:
        raise ModelError("Provide at least one value to test.")
    base = portfolio_ecl(store)["total_ecl"]
    rows = []
    for v in values:
        v = float(v)
        if parameter == "downside_weight":
            if not 0 <= v <= 1:
                raise ModelError("downside_weight must be between 0 and 1.")
            rest = 1 - v   # keep base:upside in the default 5:2 ratio
            w = {"base": rest * 5 / 7, "upside": rest * 2 / 7, "downside": v}
            res = portfolio_ecl(store, weights=w)
        elif parameter == "lgd":
            if not 0 < v <= 1:
                raise ModelError("lgd must be in (0, 1].")
            res = portfolio_ecl(store, lgd=v)
        else:
            if v <= 0:
                raise ModelError("pd_multiplier must be positive.")
            res = portfolio_ecl(store, pd_multiplier=v)
        rows.append({parameter: v, "total_ecl": res["total_ecl"],
                     "change_vs_base_pct": round(100 * (res["total_ecl"] / base - 1), 2)})
    return {"parameter": parameter, "base_total_ecl": base, "results": rows}


# ---------------------------------------------------------------- validation
def auc(scores: list[float], labels: list[int]) -> float:
    """Rank-based AUC (Mann-Whitney U) with tie handling. No sklearn needed."""
    pairs = sorted(zip(scores, labels))
    n_pos = sum(labels)
    n_neg = len(labels) - n_pos
    if n_pos == 0 or n_neg == 0:
        raise ModelError("AUC needs both defaulted and non-defaulted loans.")
    rank_sum, i = 0.0, 0
    while i < len(pairs):
        j = i
        while j < len(pairs) and pairs[j][0] == pairs[i][0]:
            j += 1
        avg_rank = (i + 1 + j) / 2
        rank_sum += avg_rank * sum(l for _, l in pairs[i:j])
        i = j
    return (rank_sum - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)


def validate_pd(store: Store) -> dict:
    perf = [l for l in store.loans.values() if l["dpd"] <= config.STAGE3_DPD]
    table = grade_pd_table(store)
    scores = [table[l["grade"]] for l in perf]
    labels = [l["default_12m"] for l in perf]
    calib = []
    for g in GRADES:
        grp = [l for l in perf if l["grade"] == g]
        calib.append({"grade": g, "n": len(grp), "predicted_pd": round(table[g], 4),
                      "observed_default_rate": round(sum(l["default_12m"] for l in grp) / len(grp), 4)})
    a = auc(scores, labels)
    return {"sample": len(perf), "auc": round(a, 4), "gini": round(2 * a - 1, 4),
            "calibration": calib,
            "note": "In-sample on the same snapshot; a real validation needs an out-of-time hold-out."}


# ---------------------------------------------------------------- rating
def risk_rating(store: Store, loan: dict) -> dict:
    """Deterministic scorecard. The LLM explains this; it never produces the number."""
    st = classify_stage(loan)
    gi = GRADES.index(loan["grade"])
    pts = []

    def add(name, points, why):
        pts.append({"factor": name, "points": points, "why": why})

    add("grade", gi * 5, f"grade {loan['grade']}")
    d = loan["dpd"]
    add("delinquency", 0 if d == 0 else 10 if d < 30 else 25 if d <= 90 else 40, f"{d} days past due")
    add("dti", 0 if loan["dti"] <= 25 else 8 if loan["dti"] <= 35 else 15, f"debt-to-income {loan['dti']}")
    add("grade_migration", 10 if st["grade_notches"] >= config.SICR_NOTCHES else 0,
        f"{st['grade_notches']} notches since origination")
    lti = loan["balance"] / loan["annual_inc"]
    add("balance_to_income", 10 if lti > 0.40 else 0, f"balance is {lti:.0%} of annual income")
    score = min(100, sum(p["points"] for p in pts))
    rating = "Low" if score < 25 else "Medium" if score <= 50 else "High"
    ecl = compute_ecl(store, loan)
    return {"loan_id": loan["loan_id"], "score": score, "rating": rating, "stage": st["stage"],
            "factors": pts, "weighted_ecl": ecl["weighted_ecl"], "ecl_coverage_pct": ecl["coverage_pct"],
            "thresholds": "Low < 25, Medium 25-50, High > 50",
            "disclaimer": "Decision support only. Not a credit decision."}


def portfolio_summary(store: Store) -> dict:
    loans = list(store.loans.values())
    by_grade = {}
    for g in GRADES:
        grp = [l for l in loans if l["grade"] == g]
        by_grade[g] = {"loans": len(grp), "balance": round(sum(l["balance"] for l in grp), 2)}
    stages = [classify_stage(l)["stage"] for l in loans]
    return {"loans": len(loans), "total_balance": round(sum(l["balance"] for l in loans), 2),
            "by_grade": by_grade, "stage_counts": {f"stage_{s}": stages.count(s) for s in (1, 2, 3)},
            "top_riskiest_stage3": sorted(
                [l["loan_id"] for l, s in zip(loans, stages) if s == 3],
                key=lambda i: -store.loans[i]["balance"])[:5]}
