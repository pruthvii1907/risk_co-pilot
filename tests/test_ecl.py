import pytest

from risk_copilot import config, ecl
from risk_copilot.store import get_store


@pytest.fixture(scope="module")
def store():
    return get_store()


def loan(**kw):
    base = dict(loan_id="LX", grade="C", orig_grade="C", dpd=0, balance=10_000.0, term_months=36,
                months_on_book=12, annual_inc=60_000.0, dti=18.0)
    return {**base, **kw}


def test_stage_rules():
    assert ecl.classify_stage(loan())["stage"] == 1
    assert ecl.classify_stage(loan(dpd=29))["stage"] == 1
    assert ecl.classify_stage(loan(dpd=30))["stage"] == 2
    assert ecl.classify_stage(loan(dpd=90))["stage"] == 2          # >90 is Stage 3, 90 itself is not
    assert ecl.classify_stage(loan(dpd=91))["stage"] == 3
    assert ecl.classify_stage(loan(grade="E", orig_grade="C"))["stage"] == 2   # 2-notch SICR
    assert ecl.classify_stage(loan(grade="D", orig_grade="C"))["stage"] == 1   # 1 notch is not SICR


def test_ecl_matches_hand_calculation(store):
    l = next(x for x in store.loans.values() if ecl.classify_stage(x)["stage"] == 1)
    pd12 = ecl.grade_pd_table(store)[l["grade"]]
    expected = sum(config.WEIGHTS_DEFAULT[s] * min(1, pd12 * config.PD_MULTIPLIER[s]) * 0.45 * l["balance"]
                   for s in config.SCENARIOS)
    assert ecl.compute_ecl(store, l)["weighted_ecl"] == pytest.approx(expected, abs=0.02)


def test_stage3_ecl_is_lgd_times_balance(store):
    l = next(x for x in store.loans.values() if ecl.classify_stage(x)["stage"] == 3)
    # PD = 100% in every scenario (the multiplier is capped at 1)
    assert ecl.compute_ecl(store, l)["weighted_ecl"] == pytest.approx(0.45 * l["balance"], abs=0.02)


def test_stage2_uses_lifetime_pd(store):
    l = next(x for x in store.loans.values() if ecl.classify_stage(x)["stage"] == 2)
    est = ecl.estimate_pd(store, l)
    assert est["pd_used"] > est["pd_12m"]


def test_weights_validation():
    assert ecl.normalise_weights() == config.WEIGHTS_DEFAULT
    assert ecl.normalise_weights(50, 20, 30)["downside"] == pytest.approx(0.3)   # percentages accepted
    for bad in [(0.5, 0.5, 0.5), (1.2, -0.1, -0.1), (0.5, None, None)]:
        with pytest.raises(ecl.ModelError):
            ecl.normalise_weights(*bad)


def test_unknown_loan(store):
    with pytest.raises(ecl.ModelError):
        ecl.get_loan(store, "L99999")
    assert ecl.get_loan(store, "42")["loan_id"] == "L0042"


def test_portfolio_totals_reconcile(store):
    p = ecl.portfolio_ecl(store)
    assert sum(s["ecl"] for s in p["stages"].values()) == pytest.approx(p["total_ecl"], abs=0.05)
    assert sum(s["loans"] for s in p["stages"].values()) == len(store.loans)
    assert p["cliff_ratio_stage2_vs_stage1"] > 2          # the Stage 1 -> 2 cliff exists


def test_sensitivity_is_monotonic(store):
    r = ecl.sensitivity(store, "downside_weight", [0.1, 0.3, 0.5, 0.7])["results"]
    assert [x["total_ecl"] for x in r] == sorted(x["total_ecl"] for x in r)
    r = ecl.sensitivity(store, "lgd", [0.3, 0.45, 0.6])["results"]
    assert r[0]["total_ecl"] < r[1]["total_ecl"] < r[2]["total_ecl"]
    with pytest.raises(ecl.ModelError):
        ecl.sensitivity(store, "nonsense", [1])


def test_auc_known_values():
    assert ecl.auc([0.1, 0.4, 0.35, 0.8], [0, 0, 1, 1]) == pytest.approx(0.75)
    assert ecl.auc([1, 1, 1, 1], [0, 1, 0, 1]) == pytest.approx(0.5)       # ties


def test_pd_model_discriminates(store):
    v = ecl.validate_pd(store)
    assert v["auc"] > 0.6
    for row in v["calibration"]:                           # monotone-ish calibration
        assert abs(row["predicted_pd"] - row["observed_default_rate"]) < 0.12


def test_risk_rating_bands(store):
    ratings = {ecl.risk_rating(store, l)["rating"] for l in list(store.loans.values())[:400]}
    assert ratings == {"Low", "Medium", "High"}
    r = ecl.risk_rating(store, next(x for x in store.loans.values() if x["dpd"] > 90))
    assert r["rating"] == "High"
