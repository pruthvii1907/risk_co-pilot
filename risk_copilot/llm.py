"""LLM backends behind one tiny interface.

* GeminiLLM : Gemini through its OpenAI-compatible endpoint (same approach as aero-copilot)
* DemoLLM   : rule-based stand-in so the TUI, tests and CI run with no API key and no network.
              It still drives the REAL MCP tools; only the language layer is scripted.
"""
from __future__ import annotations

import asyncio
import json
import re
import uuid
from dataclasses import dataclass, field

from . import config


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict


@dataclass
class LLMReply:
    content: str | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)


def clean_schema(node):
    """Gemini's OpenAI endpoint is picky: drop title/default, collapse Optional (anyOf with null)."""
    if isinstance(node, dict):
        if "anyOf" in node:
            kinds = [n for n in node["anyOf"] if n.get("type") != "null"]
            if len(kinds) == 1:
                merged = {**{k: v for k, v in node.items() if k != "anyOf"}, **kinds[0]}
                return clean_schema(merged)
        return {k: clean_schema(v) for k, v in node.items() if k not in ("title", "default")}
    if isinstance(node, list):
        return [clean_schema(n) for n in node]
    return node


class GeminiLLM:
    def __init__(self, api_key: str | None = None, model: str | None = None):
        from openai import AsyncOpenAI
        self.model = model or config.GEMINI_MODEL
        key = api_key or config.GEMINI_API_KEY
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set. Put it in .env or run with --demo.")
        self.client = AsyncOpenAI(api_key=key, base_url=config.GEMINI_BASE_URL)
        self.label = f"gemini · {self.model}"

    async def chat(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        from openai import APIStatusError, RateLimitError
        delay = 2.0
        for attempt in range(config.LLM_RETRIES + 1):
            try:
                resp = await self.client.chat.completions.create(
                    model=self.model, messages=messages, tools=tools or None, temperature=0.1)
                break
            except (RateLimitError, APIStatusError) as exc:
                status = getattr(exc, "status_code", 0)
                if attempt == config.LLM_RETRIES or (status and status < 500 and status != 429):
                    raise
                await asyncio.sleep(delay)
                delay *= 2
        msg = resp.choices[0].message
        calls = []
        for tc in msg.tool_calls or []:
            try:
                args = json.loads(tc.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(tc.id or uuid.uuid4().hex[:8], tc.function.name, args))
        return LLMReply(content=msg.content, tool_calls=calls)


# --------------------------------------------------------------------------- demo
_LOAN = re.compile(r"(?:loan\s*#?\s*|#\s*|\bL)0*(\d{1,6})\b", re.I)
_VENDOR = re.compile(r"\bV0*(\d{1,3})\b", re.I)
_PCT = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*%")
_YEAR = re.compile(r"\b(20\d\d)\b")
_COMPANIES = {"northwind": "Northwind Retail plc", "helix": "Helix Components Ltd", "orbit": "Orbit Foods Ltd"}


class DemoLLM:
    label = "demo mode · scripted language layer, real tools"

    async def chat(self, messages: list[dict], tools: list[dict]) -> LLMReply:
        last_user = max(i for i, m in enumerate(messages) if m["role"] == "user")
        question = messages[last_user]["content"]
        results = {}
        for m in messages[last_user + 1:]:
            if m["role"] == "tool":
                results[m["name"]] = json.loads(m["content"])
        if not results:
            calls = self._plan(question)
            if calls:
                return LLMReply(tool_calls=[ToolCall(uuid.uuid4().hex[:8], n, a) for n, a in calls])
            return LLMReply(content=(
                "I can rate a borrower (try `loan 42`), run IFRS 9 portfolio ECL and sensitivities, "
                "scan vendors for fraud red flags (`vendor V033`), or analyse a company "
                "(`Helix Components 2024`)."))
        return LLMReply(content=self._summarise(results))

    # -- planning
    def _plan(self, q: str) -> list[tuple[str, dict]]:
        low = q.lower()
        loan, vendor, pct = _LOAN.search(q), _VENDOR.search(q), _PCT.search(q)
        company = next((full for k, full in _COMPANIES.items() if k in low), None)
        weights = {}
        if pct and "downside" in low:
            d = float(pct.group(1)) / 100
            weights = {"w_base": round((1 - d) * 5 / 7, 4), "w_upside": round((1 - d) * 2 / 7, 4), "w_downside": d}
        if company:
            y = _YEAR.search(q)
            return [("financial_ratios", {"company": company, "year": int(y.group(1)) if y else 2024})]
        if re.search(r"auc|validate|back-?test|gini|calibrat", low):
            return [("validate_pd_model", {})]
        if vendor or re.search(r"fraud|red.?flag|forensic|invoice|vendor", low):
            return [("red_flag_scan", {"vendor_id": f"V{int(vendor.group(1)):03d}"} if vendor else {})]
        if loan:
            lid = f"L{int(loan.group(1)):04d}"
            calls = [("risk_rating", {"loan_id": lid}), ("classify_stage", {"loan_id": lid}),
                     ("compute_ecl", {"loan_id": lid, **weights})]
            return calls
        if "lgd" in low and pct and not loan:
            return [("sensitivity", {"parameter": "lgd", "values": [float(pct.group(1)) / 100]})]
        if "sensitiv" in low or (pct and "downside" in low) or "what if" in low or "what happens" in low:
            vals = [float(pct.group(1)) / 100] if pct and "downside" in low else [0.2, 0.3, 0.4, 0.5]
            return [("sensitivity", {"parameter": "downside_weight", "values": vals})]
        if re.search(r"portfolio|total|book|ecl|stage|provision", low):
            return [("portfolio_ecl", weights)]
        return []

    # -- templated narration of REAL tool output
    def _summarise(self, r: dict) -> str:
        out = []
        for name, d in r.items():
            if "error" in d:
                out.append(f"[{name}] could not answer: {d['error']}")
        if "risk_rating" in r and "error" not in r["risk_rating"]:
            d = r["risk_rating"]
            top = sorted(d["factors"], key=lambda f: -f["points"])[:3]
            drivers = "; ".join(f"{f['factor']} ({f['why']}, +{f['points']})" for f in top if f["points"])
            out.append(f"{d['loan_id']} scores {d['score']}/100: **{d['rating']} risk** [risk_rating]. "
                       f"Main drivers: {drivers or 'none, clean profile'}.")
        if "classify_stage" in r and "error" not in r["classify_stage"]:
            d = r["classify_stage"]
            out.append(f"IFRS 9 stage {d['stage']}: {'; '.join(d['reasons'])} [classify_stage].")
        if "compute_ecl" in r and "error" not in r["compute_ecl"]:
            d = r["compute_ecl"]
            w = d["scenario_weights"]
            out.append(f"Weighted ECL is {d['weighted_ecl']:,.2f} on a balance of {d['ead']:,.2f} "
                       f"({d['coverage_pct']}% coverage) using {d['pd_basis']}, LGD {d['lgd']:.0%} and weights "
                       f"{w['base']:.0%}/{w['upside']:.0%}/{w['downside']:.0%} base/upside/downside [compute_ecl].")
        if "portfolio_ecl" in r and "error" not in r["portfolio_ecl"]:
            d = r["portfolio_ecl"]
            s = d["stages"]
            out.append(f"Total ECL is {d['total_ecl']:,.2f} on {d['total_ead']:,.2f} exposure ({d['coverage_pct']}% coverage) "
                       f"[portfolio_ecl]. Coverage is {s['stage_1']['coverage_pct']}% in Stage 1, "
                       f"{s['stage_2']['coverage_pct']}% in Stage 2 and {s['stage_3']['coverage_pct']}% in Stage 3: "
                       f"Stage 2 is {d['cliff_ratio_stage2_vs_stage1']}x Stage 1 because lifetime PD replaces 12-month PD (the cliff effect).")
        if "sensitivity" in r and "error" not in r["sensitivity"]:
            d = r["sensitivity"]
            rows = "; ".join(f"{d['parameter']}={x[d['parameter']]:g}: {x['total_ecl']:,.2f} ({x['change_vs_base_pct']:+.2f}%)" for x in d["results"])
            out.append(f"Base total ECL is {d['base_total_ecl']:,.2f}. {rows} [sensitivity].")
        if "validate_pd_model" in r and "error" not in r["validate_pd_model"]:
            d = r["validate_pd_model"]
            out.append(f"PD model AUC is {d['auc']} (Gini {d['gini']}) on {d['sample']} performing loans [validate_pd_model]. {d['note']}")
        if "red_flag_scan" in r and "error" not in r["red_flag_scan"]:
            d = r["red_flag_scan"]
            lines = "; ".join(f"{f['flag']} ({', '.join(f['vendors'])})" for f in d["flags"][:8])
            out.append(f"{d['flag_count']} red flag{'s' if d['flag_count'] != 1 else ''} for {d['scope']} across {d['invoices_tested']} invoices [red_flag_scan]: {lines or 'none'}. {d['note']}")
        if "financial_ratios" in r and "error" not in r["financial_ratios"]:
            d = r["financial_ratios"]
            x = d["ratios"]
            out.append(f"{d['company']} {d['year']}: gross margin {x['gross_margin_pct']}%, current ratio {x['current_ratio']}, "
                       f"debtor days {x['debtor_days']}, Altman Z'' {x['altman_z_double_prime']}. "
                       f"Going-concern risk **{d['going_concern_risk']}** [financial_ratios]. "
                       f"Flags: {'; '.join(d['going_concern_flags']) or 'none'}.")
        return "\n\n".join(out) or "No result."
