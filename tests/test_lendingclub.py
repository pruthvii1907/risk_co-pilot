import csv

from risk_copilot.lendingclub import convert


def test_convert_maps_and_filters(tmp_path):
    src = tmp_path / "loan.csv"
    rows = [
        dict(loan_status="Current", grade="B", term=" 36 months", loan_amnt="10000", out_prncp="6000", int_rate="11.5%",
             annual_inc="60000", dti="15", purpose="car", issue_d="Jan-2018", last_pymnt_d="Jan-2019", total_rec_prncp="4000"),
        dict(loan_status="Fully Paid", grade="A", term=" 36 months", loan_amnt="5000", out_prncp="0", int_rate="7%",
             annual_inc="80000", dti="8", purpose="car", issue_d="Jan-2016", last_pymnt_d="Jan-2019", total_rec_prncp="5000"),
        dict(loan_status="Charged Off", grade="E", term=" 60 months", loan_amnt="8000", out_prncp="0", int_rate="19%",
             annual_inc="30000", dti="30", purpose="other", issue_d="Jan-2018", last_pymnt_d="Jul-2018", total_rec_prncp="1000"),
    ]
    with open(src, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    out = tmp_path / "out"
    assert convert(src, out) == 2                       # the fully-paid loan has no exposure
    got = list(csv.DictReader(open(out / "loans.csv")))
    assert got[0]["balance"] == "6000.0" and got[0]["months_on_book"] == "12" and got[0]["dpd"] == "0"
    assert got[1]["default_12m"] == "1" and got[1]["balance"] == "7000.0" and got[1]["dpd"] == "120"
