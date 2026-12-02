"""Rich renderables for the dashboard panels. Pure functions of tool JSON, easy to test."""
from __future__ import annotations

from rich.console import Group
from rich.text import Text

RATING_STYLE = {"Low": "bold green", "Medium": "bold yellow", "High": "bold red"}


def gauge(score: float, width: int = 24, rating: str = "Low") -> Text:
    filled = round(width * max(0, min(100, score)) / 100)
    style = {"Low": "green", "Medium": "yellow", "High": "red"}[rating]
    t = Text()
    t.append("█" * filled, style=style)
    t.append("░" * (width - filled), style="grey35")
    t.append(f" {score:g}/100 ", style="bold")
    t.append(rating.upper(), style=RATING_STYLE[rating])
    return t


def money(x: float) -> str:
    return f"{x:,.0f}" if abs(x) >= 1000 else f"{x:,.2f}"


def borrower_card(d: dict) -> Group:
    rows = [Text.assemble((d["loan_id"], "bold cyan"), f"   stage {d['stage']}   ",
                          ("ECL ", "dim"), money(d["weighted_ecl"]), (f"  ({d['ecl_coverage_pct']}%)", "dim")),
            gauge(d["score"], rating=d["rating"]), Text("")]
    for f in sorted(d["factors"], key=lambda f: -f["points"]):
        if f["points"]:
            rows.append(Text.assemble((f"+{f['points']:<3}", "bold red"), (f"{f['factor']:<18}", "white"), (f["why"], "dim")))
    if not any(f["points"] for f in d["factors"]):
        rows.append(Text("no risk factors triggered", style="green"))
    return Group(*rows)


def vendor_card(d: dict) -> Group:
    rating = d.get("rating")
    head = Text.assemble((d["scope"], "bold cyan"), f"   {d['flag_count']} flag{'s' if d['flag_count'] != 1 else ''}   ",
                         (f"{d['invoices_tested']:,} invoices, {d['tests_run']} tests", "dim"))
    if rating:
        head.append("   ")
        head.append(rating.upper(), style=RATING_STYLE[rating])
    rows = [head, Text("")]
    for f in d["flags"][:9]:
        sev = "red" if f["severity"] == "high" else "yellow"
        rows.append(Text.assemble(("● ", sev), (f"{f['flag']:<23}", "white"), (", ".join(f["vendors"]), "cyan")))
    if not d["flags"]:
        rows.append(Text("no red flags", style="green"))
    elif len(d["flags"]) > 9:
        rows.append(Text(f"… {len(d['flags']) - 9} more", style="dim"))
    return Group(*rows)


def company_card(d: dict) -> Group:
    r = d["ratios"]
    head = Text.assemble((d["company"], "bold cyan"), f"  {d['year']}   going concern ",
                         (d["going_concern_risk"].upper(), RATING_STYLE[d["going_concern_risk"]]))
    rows = [head, Text(""),
            Text.assemble(("margin ", "dim"), f"{r['gross_margin_pct']}% gross  {r['operating_margin_pct']}% op"),
            Text.assemble(("liquidity ", "dim"), f"current {r['current_ratio']}  quick {r['quick_ratio']}"),
            Text.assemble(("days ", "dim"), f"debtor {r['debtor_days']}  inv {r['inventory_days']}  creditor {r['creditor_days']}"),
            Text.assemble(("Altman Z'' ", "dim"), f"{r['altman_z_double_prime']}"), Text("")]
    for f in d["going_concern_flags"][:5]:
        rows.append(Text.assemble(("⚠ ", "yellow"), f[:70]))
    if not d["going_concern_flags"]:
        rows.append(Text("no going-concern flags", style="green"))
    return Group(*rows)


def render_subject(tool: str, data: dict):
    if "error" in data:
        return Text(data["error"], style="red")
    if tool == "risk_rating":
        return borrower_card(data)
    if tool == "red_flag_scan":
        return vendor_card(data)
    if tool == "financial_ratios":
        return company_card(data)
    return None


STAGE_COLOURS = {"stage_1": "green", "stage_2": "yellow", "stage_3": "red"}
