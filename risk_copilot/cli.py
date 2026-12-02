"""Entry point: `python -m risk_copilot.cli` (TUI) or `--once "question"` (plain output)."""
from __future__ import annotations

import argparse
import asyncio
import sys

from . import config


def build_llm(demo: bool, model: str | None):
    from .llm import DemoLLM, GeminiLLM
    if demo:
        return DemoLLM(), None
    if not config.GEMINI_API_KEY:
        return DemoLLM(), "No GEMINI_API_KEY found: running in demo mode (scripted language, real tools)."
    return GeminiLLM(model=model), None


async def run_once(question: str, llm) -> int:
    from rich.console import Console
    from rich.markdown import Markdown

    from .agent import Agent
    console = Console()
    agent = Agent(llm, on_event=lambda k, d: console.print(
        f"[dim]· {d['tool']} {d['args']}[/dim]") if k == "tool_start" else None)
    await agent.start()
    try:
        ans = await agent.ask(question)
    finally:
        await agent.close()
    console.print(Markdown(ans.text))
    for w in ans.warnings:
        console.print(f"[yellow]⚠ {w}[/yellow]")
    return 1 if ans.blocked else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="risk-copilot", description="Audit & Credit Risk Copilot")
    ap.add_argument("--demo", action="store_true", help="no API key needed: scripted language layer")
    ap.add_argument("--model", help="override GEMINI_MODEL")
    ap.add_argument("--once", metavar="QUESTION", help="ask one question and print the answer")
    args = ap.parse_args(argv)
    llm, notice = build_llm(args.demo, args.model)
    if args.once:
        return asyncio.run(run_once(args.once, llm))
    from .tui import RiskCopilotApp
    RiskCopilotApp(llm, notice=notice).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
