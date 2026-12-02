"""Read-only data access. Generates the synthetic data on first use."""
from __future__ import annotations

import csv
import json
from functools import lru_cache
from pathlib import Path

from . import config, datagen

_INT = {"term_months", "months_on_book", "dpd", "default_12m"}
_FLOAT = {"orig_amount", "balance", "int_rate", "annual_inc", "dti"}


def _read(path: Path) -> list[dict]:
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh))


class Store:
    def __init__(self, data_dir: Path | None = None):
        self.dir = Path(data_dir or config.DATA_DIR)
        datagen.write_all(self.dir)  # no-op if data already exists
        self.loans: dict[str, dict] = {}
        for r in _read(self.dir / "loans.csv"):
            for k in _INT:
                r[k] = int(float(r[k]))
            for k in _FLOAT:
                r[k] = float(r[k])
            self.loans[r["loan_id"]] = r
        self.vendors = {r["vendor_id"]: r for r in _read(self.dir / "vendors.csv")}
        self.invoices = _read(self.dir / "invoices.csv")
        for r in self.invoices:
            r["amount"] = float(r["amount"])
        self.financials = json.loads((self.dir / "financials.json").read_text())

    def company(self, name: str) -> str | None:
        """Case-insensitive, partial-match company lookup."""
        low = name.strip().lower()
        for n in self.financials:
            if n.lower() == low:
                return n
        hits = [n for n in self.financials if low in n.lower() or n.lower().split()[0] == low]
        return hits[0] if len(hits) == 1 else None


@lru_cache(maxsize=1)
def get_store() -> Store:
    return Store()
