import csv
import json

from risk_copilot import config, datagen, importer
from risk_copilot.store import Store


def write(path, rows):
    with open(path, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def good_loans(n=60):
    rows = datagen.make_loans(n, seed=1)
    rows[0]["default_12m"], rows[1]["default_12m"] = 1, 0
    return rows


def test_templates_pass_their_own_validation(tmp_path):
    t = importer.write_templates(tmp_path)
    p = importer.Problems()
    importer.check_loans(t / "loans.csv", p)
    vendors = importer.check_vendors(t / "vendors.csv", p)
    importer.check_invoices(t / "invoices.csv", {r["vendor_id"] for r in vendors}, p)
    importer.check_financials(t / "financials.csv", p)
    assert not p, list(p)


def test_import_loans_only_keeps_rest_and_loads(tmp_path):
    src = tmp_path / "mine.csv"
    write(src, good_loans())
    data = tmp_path / "data"
    assert importer.run(loans=src, data_dir=data) == []
    store = Store(data)                       # vendors/invoices/financials are filled in synthetically
    assert len(store.loans) == 60 and store.invoices and store.financials


def test_bad_loans_rejected_and_nothing_written(tmp_path):
    rows = good_loans()
    rows[2]["grade"] = "Z"
    rows[3]["balance"] = "abc"
    rows[4]["loan_id"] = rows[5]["loan_id"]
    src = tmp_path / "bad.csv"
    write(src, rows)
    data = tmp_path / "data"
    problems = importer.run(loans=src, data_dir=data)
    text = " ".join(problems)
    assert "grade 'Z'" in text and "balance='abc'" in text and "duplicated" in text
    assert not (data / "loans.csv").exists()


def test_missing_columns_and_all_zero_defaults(tmp_path):
    src = tmp_path / "x.csv"
    write(src, [{"loan_id": "L1", "grade": "A"}])
    assert "missing columns" in " ".join(importer.run(loans=src, data_dir=tmp_path / "d"))
    rows = good_loans()
    for r in rows:
        r["default_12m"] = 0
    write(src, rows)
    assert "cannot be calibrated" in " ".join(importer.run(loans=src, data_dir=tmp_path / "d"))


def test_invoices_must_reference_known_vendors_and_valid_dates(tmp_path):
    vendors, invoices, _ = datagen.make_ledger(n_vendors=120, n_invoices=60)
    write(tmp_path / "v.csv", vendors)
    invoices[0]["vendor_id"] = "V999"
    invoices[1]["paid_date"] = "03/04/2025"
    write(tmp_path / "i.csv", invoices)
    problems = " ".join(importer.run(vendors=tmp_path / "v.csv", invoices=tmp_path / "i.csv", check_only=True))
    assert "V999" in problems and "YYYY-MM-DD" in problems


def test_financials_import_and_balance_check(tmp_path):
    t = importer.write_templates(tmp_path)
    data = tmp_path / "data"
    assert importer.run(financials=t / "financials.csv", data_dir=data) == []
    assert "Example Ltd" in json.loads((data / "financials.json").read_text())
    rows = list(csv.DictReader(open(t / "financials.csv")))
    rows[0]["equity"] = "9999"
    write(tmp_path / "bad.csv", rows)
    assert "does not balance" in " ".join(importer.run(financials=tmp_path / "bad.csv", check_only=True))


def test_previous_files_are_backed_up(tmp_path):
    data = tmp_path / "data"
    write(tmp_path / "a.csv", good_loans())
    importer.run(loans=tmp_path / "a.csv", data_dir=data)
    importer.run(loans=tmp_path / "a.csv", data_dir=data)
    assert (data / "_previous" / "loans.csv").exists()


def test_mcp_server_uses_imported_data(tmp_path, monkeypatch):
    """Regression: the MCP subprocess must inherit RISK_DATA_DIR."""
    import asyncio

    from risk_copilot.agent import Agent
    from risk_copilot.audit import AuditLog
    from risk_copilot.llm import DemoLLM
    src = tmp_path / "mine.csv"
    write(src, good_loans(80))
    data = tmp_path / "data"
    assert importer.run(loans=src, data_dir=data) == []
    monkeypatch.setenv("RISK_DATA_DIR", str(data))

    async def go():
        a = Agent(DemoLLM(), AuditLog(tmp_path / "a.jsonl"))
        await a.start()
        try:
            return json.loads(await a.call_tool("portfolio_summary", {}))
        finally:
            await a.close()
    assert asyncio.run(go())["loans"] == 80
