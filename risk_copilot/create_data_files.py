import csv
import math
from datetime import date
from io import StringIO
from pathlib import Path

COLUMNS = {
    "my_loans.csv": [
        "loan_id", "grade", "orig_grade", "term_months", "months_on_book",
        "orig_amount", "balance", "int_rate", "annual_inc", "dti", "dpd",
        "purpose", "default_12m",
    ],
    "vendors v.csv": ["vendor_id", "name", "bank_account"],
    "invoices i.csv": [
        "invoice_id", "vendor_id", "invoice_no", "amount", "invoice_date",
        "requested_by", "approved_by", "paid_date",
    ],
    "financials fin.csv": [
        "company", "year", "revenue", "cogs", "opex", "depreciation",
        "interest", "net_income", "receivables", "inventory", "payables",
        "cash", "current_assets", "current_liabilities", "total_assets",
        "total_liabilities", "total_debt", "equity", "retained_earnings",
        "operating_cash_flow",
    ],
}

# One example row per file. Add more dictionaries to a list for more rows.
DATA = {
    "my_loans.csv": [
        dict(
            loan_id="L0001", grade="B", orig_grade="B", term_months=36,
            months_on_book=12, orig_amount=10000, balance=6700,
            int_rate=10.5, annual_inc=65000, dti=18.2, dpd=0,
            purpose="car", default_12m=0,
        )
    ],
    "vendors v.csv": [
        dict(
            vendor_id="V001",
            name="Acme Supplies Ltd",
            bank_account="GB29NWBK60161331926819",
        )
    ],
    "invoices i.csv": [
        dict(
            invoice_id="INV00001", vendor_id="V001", invoice_no="ACME-0001",
            amount=2450.00, invoice_date="2025-03-03", requested_by="E01",
            approved_by="E02", paid_date="2025-04-02",
        )
    ],
    "financials fin.csv": [
        dict(
            company="Example Ltd", year=2024, revenue=1000, cogs=600,
            opex=250, depreciation=30, interest=15, net_income=70,
            receivables=120, inventory=90, payables=80, cash=60,
            current_assets=300, current_liabilities=220, total_assets=800,
            total_liabilities=450, total_debt=200, equity=350,
            retained_earnings=180, operating_cash_flow=95,
        )
    ],
}

INTEGER_FIELDS = {
    "my_loans.csv": {"term_months", "months_on_book", "dpd", "default_12m"},
    "financials fin.csv": {"year"},
}

NUMBER_FIELDS = {
    "my_loans.csv": {"orig_amount", "balance", "int_rate", "annual_inc", "dti"},
    "invoices i.csv": {"amount"},
    "financials fin.csv": set(COLUMNS["financials fin.csv"]) - {"company", "year"},
}

TEXT_FIELDS = {
    filename: set(columns)
    - NUMBER_FIELDS.get(filename, set())
    - INTEGER_FIELDS.get(filename, set())
    for filename, columns in COLUMNS.items()
}

OPTIONAL_FIELDS = {("invoices i.csv", "paid_date")}


def validate_all():
    if set(DATA) != set(COLUMNS):
        raise ValueError("The data files and defined CSV schemas do not match.")

    for filename, rows in DATA.items():
        if not rows:
            raise ValueError(f"{filename}: must contain at least one row.")

        for line_no, row in enumerate(rows, start=2):
            if set(row) != set(COLUMNS[filename]):
                missing = set(COLUMNS[filename]) - set(row)
                extra = set(row) - set(COLUMNS[filename])
                raise ValueError(
                    f"{filename}, row {line_no}: missing={missing}, extra={extra}"
                )

            for field in COLUMNS[filename]:
                value = row[field]
                blank = value is None or (
                    isinstance(value, str) and not value.strip()
                )

                if blank and (filename, field) in OPTIONAL_FIELDS:
                    continue
                if blank:
                    raise ValueError(
                        f"{filename}, row {line_no}: {field} is required."
                    )

                if field in TEXT_FIELDS[filename] and not isinstance(value, str):
                    raise ValueError(
                        f"{filename}, row {line_no}: {field} must be text."
                    )

                if field in INTEGER_FIELDS.get(filename, set()):
                    if type(value) is not int:
                        raise ValueError(
                            f"{filename}, row {line_no}: {field} must be an integer."
                        )

                if field in NUMBER_FIELDS.get(filename, set()):
                    if (
                        isinstance(value, bool)
                        or not isinstance(value, (int, float))
                        or not math.isfinite(value)
                    ):
                        raise ValueError(
                            f"{filename}, row {line_no}: {field} must be a finite number."
                        )

    # Check unique record IDs.
    for filename, key in [
        ("my_loans.csv", "loan_id"),
        ("vendors v.csv", "vendor_id"),
        ("invoices i.csv", "invoice_id"),
    ]:
        values = [row[key] for row in DATA[filename]]
        if len(values) != len(set(values)):
            raise ValueError(f"{filename}: duplicate {key}.")

    # Check financial statement company/year combinations are unique.
    financial_keys = [
        (row["company"], row["year"])
        for row in DATA["financials fin.csv"]
    ]
    if len(financial_keys) != len(set(financial_keys)):
        raise ValueError("financials fin.csv: duplicate company/year row.")

    # Check invoice vendor references.
    vendor_ids = {row["vendor_id"] for row in DATA["vendors v.csv"]}
    for row in DATA["invoices i.csv"]:
        if row["vendor_id"] not in vendor_ids:
            raise ValueError(
                f"Invoice {row['invoice_id']} references an unknown vendor."
            )

    # Check dates and a few basic business rules.
    for row in DATA["invoices i.csv"]:
        try:
            invoice_date = date.fromisoformat(row["invoice_date"])
            paid_date = (
                date.fromisoformat(row["paid_date"]) if row["paid_date"] else None
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Invoice {row['invoice_id']}: dates must use YYYY-MM-DD."
            ) from exc

        if paid_date and paid_date < invoice_date:
            raise ValueError(
                f"Invoice {row['invoice_id']}: paid_date precedes invoice_date."
            )
        if row["amount"] <= 0:
            raise ValueError(f"Invoice {row['invoice_id']}: amount must be positive.")

    for row in DATA["my_loans.csv"]:
        if row["term_months"] <= 0:
            raise ValueError(f"Loan {row['loan_id']}: term_months must be positive.")
        if not 0 <= row["months_on_book"] <= row["term_months"]:
            raise ValueError(f"Loan {row['loan_id']}: invalid months_on_book.")
        if row["default_12m"] not in (0, 1):
            raise ValueError(f"Loan {row['loan_id']}: default_12m must be 0 or 1.")


def main():
    validate_all()  # Nothing is written if validation fails.

    # Render all CSVs in memory before opening any output files.
    rendered = {}
    for filename, rows in DATA.items():
        buffer = StringIO(newline="")
        writer = csv.DictWriter(
            buffer, fieldnames=COLUMNS[filename], extrasaction="raise"
        )
        writer.writeheader()
        writer.writerows(rows)
        rendered[filename] = buffer.getvalue()



    output_dir = Path(__file__).resolve().parent.parent / "data"
    output_dir.mkdir(parents=True, exist_ok=True)

    for filename, contents in rendered.items():
        with (output_dir / filename).open(
            "w", encoding="utf-8", newline=""
        ) as file:
            file.write(contents)

    print("Created:", ", ".join(rendered))


if __name__ == "__main__":
    main()
