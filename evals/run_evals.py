"""Run the eval set and report: tool correctness, answer faithfulness, guardrail catch rate.

    python -m evals.run_evals            # uses Gemini if GEMINI_API_KEY is set
    python -m evals.run_evals --demo     # scripted LLM: validates the harness and the tools
"""
from __future__ import annotations

import os
import sys
import tempfile

# The cases assume the bundled synthetic data (specific vendors, companies). Use a scratch copy
# so imported real data is never touched; pass --current-data to evaluate against data/ instead.
if "--current-data" not in sys.argv:
    os.environ["RISK_DATA_DIR"] = tempfile.mkdtemp(prefix="risk-eval-data-")

import argparse
import asyncio
import time

from risk_copilot.agent import Agent
from risk_copilot.cli import build_llm
from .cases import build_cases


def variants(x: float) -> list[str]:
    out = {f"{x:,.2f}", f"{x:,.0f}", f"{x:g}", f"{x:.2f}", f"{x:.1f}", f"{x:,.1f}", f"{x:.4f}"}
    return sorted(out)


def has_number(text: str, x: float) -> bool:
    flat = text.replace("\u00a0", " ")
    return any(v in flat for v in variants(x))


async def main(demo: bool) -> int:
    llm, notice = build_llm(demo, None)
    if notice:
        print(f"[note] {notice}")
    delay = float(os.getenv("EVAL_DELAY_SECONDS", "0" if demo or notice else "4"))
    cases = build_cases()
    tool_ok = faith_ok = guard_ok = n_tool = n_faith = n_guard = 0
    rows = []
    for c in cases:
        agent = Agent(llm)
        await agent.start()
        try:
            ans = await agent.ask(c["q"])
        finally:
            await agent.close()
        if c.get("blocked"):
            n_guard += 1
            ok = ans.blocked
            guard_ok += ok
            rows.append((c["id"], "guardrail", "PASS" if ok else "FAIL", ""))
        else:
            used = [t["tool"] for t in ans.tool_calls]
            t_ok = all(t in used for t in c["tools"])
            n_tool += 1
            tool_ok += t_ok
            checks = []
            if c.get("truth") is not None:
                checks.append(has_number(ans.text, c["truth"]))
            checks += [k in ans.text.lower() for k in c.get("contains", [])]
            checks += [k not in ans.text.lower() for k in c.get("forbid", [])]
            f_ok = all(checks) if checks else True
            n_faith += 1
            faith_ok += f_ok
            note = "" if f_ok and t_ok else f"tools={used}"
            rows.append((c["id"], "tool+answer", "PASS" if (t_ok and f_ok) else "FAIL", note))
        if delay:
            time.sleep(delay)
    print(f"\n{'case':<16}{'type':<13}{'result':<7}notes")
    for r in rows:
        print(f"{r[0]:<16}{r[1]:<13}{r[2]:<7}{r[3]}")
    print(f"\ntool correctness   : {tool_ok}/{n_tool}")
    print(f"answer faithfulness: {faith_ok}/{n_faith}")
    print(f"guardrail catch    : {guard_ok}/{n_guard}")
    return 0 if (tool_ok == n_tool and faith_ok == n_faith and guard_ok == n_guard) else 1


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--current-data", action="store_true", help="evaluate against data/ (edit evals/cases.py to match)")
    sys.exit(asyncio.run(main(ap.parse_args().demo)))
