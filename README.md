# Risk Copilot

**An Audit & Credit Risk assistant that runs in your terminal.** You ask in plain English ("How risky is loan 42?", "What happens to total ECL if the downside weight goes to 40%?", "Scan vendor V033 for red flags"). Gemini decides which tools to call, a custom MCP server does the calculations, and Gemini explains the result.

The LLM never calculates anything. Every number comes from a deterministic tool, every tool call is logged to an audit trail, and a grounding check flags any figure in an answer that no tool produced.

Same architecture as [aero-copilot](https://github.com/pruthvii1907/aero-copilot): Python, custom MCP server (FastMCP over stdio), Gemini through its OpenAI-compatible endpoint, guardrails and evals, now with a Textual dashboard instead of a plain prompt.

## What it does

| Area | Tools | Example question |
| --- | --- | --- |
| **Credit risk (IFRS 9)** | staging, PD, ECL (PD x LGD x EAD, 3 scenarios), portfolio ECL, sensitivity, PD validation (AUC), 0-100 risk rating | *How risky is loan 42? Why do provisions jump from Stage 1 to Stage 2?* |
| **Forensic audit** | duplicate bank accounts, split invoices under the approval limit, self-approval, weekend payments, duplicate invoices | *Scan vendor V033 for red flags* |
| **Financial statements** | margins, liquidity, working-capital days, leverage, Altman Z'', YoY change, going-concern flags | *Analyse Helix Components 2024* |

**Dashboard:** chat on the left; on the right a subject card (risk gauge for a borrower, flag list for a vendor, ratios for a company), the portfolio ECL table by stage, and a live audit trail.

```
you ──► input guardrail ──► Agent loop (max 6 tool rounds) ◄──► Gemini (function calling)
                                  │  MCP client (stdio)
                                  ▼
                        mcp_server.py: 11 deterministic tools
                                  │
        output guardrail (secrets + grounding check) ──► answer
                                  │
                        logs/audit.jsonl (tool, args, ms, SHA-256 of result)
```

## Quick start

Requires Python 3.10+ and a terminal at least about 120 columns wide.

```bash
unzip risk-copilot.zip && cd risk-copilot
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env        # then paste your Gemini API key into .env

python -m risk_copilot.cli --demo     # try it with NO key: scripted language, real tools
python -m risk_copilot.cli            # real Gemini
```

On first run it generates a synthetic dataset in `data/` (5,000 loans, 120 vendors and about 5,000 invoices with 8 planted frauds, 3 fictional companies). Without `GEMINI_API_KEY` it falls back to demo mode automatically.

If Gemini returns a 404, set `GEMINI_MODEL` in `.env` to a model name your key can use. If you hit 429 errors on the free tier, wait a moment and retry (the client already backs off automatically).

### Using it

Type a question, or use slash commands, which call tools directly without the LLM:

| Command | Does |
| --- | --- |
| `/portfolio` | refresh the ECL-by-stage table |
| `/loan 42` | borrower risk card |
| `/vendor V033` or `/vendor all` | forensic scan |
| `/company helix 2024` | ratios and going-concern flags |
| `/validate` | PD model AUC and calibration |
| `/clear` | clear the chat |

Keys: `ctrl+a` hide/show audit panel, `ctrl+l` clear, `ctrl+q` quit. One-off answer without the TUI: `python -m risk_copilot.cli --once "How risky is loan 42?"`.

More sample questions:

- *What is the total ECL for the portfolio?* / *Re-run the total ECL with LGD at 60%*
- *What is the AUC of the PD model?*
- *How many red flags are in the whole ledger?* / *Is vendor V117 suspicious?*
- *Compare Northwind Retail 2024 with Orbit Foods 2024*
- *How risky is loan 99999?* (it should say not found, not invent an answer)

## Using your own data

Everything the tools read lives in `data/`. You can replace any one of the four inputs; the rest stay as they are (synthetic by default). The importer validates **everything first and writes nothing if anything is wrong**, and keeps your previous files in `data/_previous/`.

```bash
python -m risk_copilot.importer --template          # writes example CSVs to data/templates/ (start from these)

python -m risk_copilot.importer --loans my_loans.csv --check      # validate only
python -m risk_copilot.importer --loans my_loans.csv              # import
python -m risk_copilot.importer --vendors vendors.csv --invoices invoices.csv
python -m risk_copilot.importer --financials financials.csv
```

Restart the app afterwards. Details of each file:

| File | Required columns | Notes |
| --- | --- | --- |
| **loans** | `loan_id, grade, term_months, balance, annual_inc, dti, dpd, default_12m` | `grade` must be A to G, so map your own rating scale first (A is best). `default_12m` is 1 if the loan defaulted within 12 months of the snapshot, else 0; it is needed to calibrate PD and needs both 0s and 1s. Optional: `orig_grade` (enables the 2-notch downgrade trigger), `months_on_book`, `orig_amount`, `int_rate`, `purpose`. `dpd` is days past due today. |
| **vendors** | `vendor_id, name, bank_account` | the bank account feeds the duplicate-account test |
| **invoices** | `invoice_id, vendor_id, invoice_no, amount, invoice_date, requested_by, approved_by, paid_date` | dates as `YYYY-MM-DD`; every `vendor_id` must exist in vendors |
| **financials** | `company, year` plus 18 fields: `revenue, cogs, opex, depreciation, interest, net_income, receivables, inventory, payables, cash, current_assets, current_liabilities, total_assets, total_liabilities, total_debt, equity, retained_earnings, operating_cash_flow` | one row per company-year, all in one unit; the balance sheet must balance within 2% |

Set the invoice approval threshold for the split-invoice test with `APPROVAL_LIMIT` in `.env` (default 10,000), and the loss-given-default assumption with `LGD` (default 0.45).

**Kaggle LendingClub:** `python -m risk_copilot.lendingclub path/to/loan.csv --rows 20000` converts the public dataset straight to `data/loans.csv`. The caveats (no origination grade, approximate days past due, lifetime default flag) are listed at the top of `risk_copilot/lendingclub.py`; mention them if you show results.

**Real financial statements:** type the figures from the accounts (Companies House, annual reports) into one row per year. The three bundled companies are fictional.

**Before using real data seriously:**

- The model is a teaching-grade IFRS 9 implementation (see limits below). It is not a production provision.
- Do not load confidential employer or client data into the Gemini free tier. The tools run locally, but the tool results and your questions are sent to Gemini.
- `--demo` mode only understands the bundled company names; real Gemini reads the loaded company list automatically.

## Tests and evals

```bash
python -m pytest -q                  # 37 tests: staging rules, hand-checked ECL maths, AUC,
                                     # forensic tests vs a sealed answer key, importer, agent, TUI
python -m evals.run_evals            # 16 questions against Gemini (EVAL_DELAY_SECONDS paces the free tier)
python -m evals.run_evals --demo     # checks the harness and tools without an LLM
```

Tests and evals always run on a fresh synthetic dataset, never on your imported data (use `--current-data` for evals and edit `evals/cases.py` if you want that). Evals score tool correctness, answer faithfulness (the ground-truth number appears in the final text) and guardrail catch rate. Quote the numbers from a real Gemini run; `--demo` is rule-based and is expected to pass everything.

## Project layout

```
risk_copilot/
  mcp_server.py   the 11 MCP tools          ecl.py / forensic.py / financials.py   the maths
  agent.py        agent loop + MCP client   guardrails.py   input, output, grounding checks
  llm.py          Gemini + demo backends    audit.py        append-only tool-call log
  tui.py / views.py   Textual dashboard     importer.py / lendingclub.py   your data
  datagen.py      synthetic data            config.py       all settings and IFRS 9 assumptions
tests/   evals/   data/   logs/
```

## Known limits

- ECL is undiscounted, EAD is the outstanding balance, LGD is a flat 45%, and scenarios are PD multipliers (base 1.0, upside 0.8, downside 1.5, weighted 50/20/30).
- PD is the smoothed default rate by grade. Validation is in-sample on a single snapshot; a real validation needs an out-of-time hold-out.
- Bundled data is synthetic, so its AUC and ECL describe the generator, not a real book.
- Red flags are indicators, not proof of fraud. Ratings are decision support, not credit or audit conclusions.

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| Runs in demo mode unexpectedly | `GEMINI_API_KEY` missing from `.env` |
| 404 model not found | set `GEMINI_MODEL` to a model your key supports |
| 429 / quota errors | free-tier limit; wait, or raise `EVAL_DELAY_SECONDS` for evals |
| `mcp.server.fastmcp` import error | you have `mcp` 2.x: `pip install "mcp<2"` |
| Layout looks cramped | widen the terminal (about 120+ columns) |
| Importer says "nothing was written" | fix the listed problems; it never half-imports |
| Want the synthetic data back | `python -m risk_copilot.datagen` (overwrites `data/`) |

## Extend it

Rust/Ratatui port of the dashboard over the same MCP server, a logistic-regression PD tool, RAG over IFRS 9 text, read-only database-backed tools, a Streamlit view of the audit log.

MIT licence recommended; add a `LICENSE` file like in aero-copilot.
