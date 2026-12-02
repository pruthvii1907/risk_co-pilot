"""Textual dashboard: chat on the left; subject card, portfolio ECL and audit trail on the right."""
from __future__ import annotations

import json
import re
from datetime import datetime

from rich.markdown import Markdown
from rich.padding import Padding
from rich.text import Text
from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import DataTable, Footer, Header, Input, RichLog, Static

from .agent import Agent
from .views import STAGE_COLOURS, money, render_subject

BANNER = """[b #7aa2f7]RISK COPILOT[/]  [dim]Audit & Credit Risk assistant · every number comes from a tool[/]

Try:
  [cyan]How risky is loan 42?[/]
  [cyan]What happens to total ECL if the downside weight goes to 40%?[/]
  [cyan]Scan vendor V033 for red flags[/]   [cyan]Helix Components 2024[/]
Slash commands (no LLM): [b]/portfolio /loan 42 /vendor V033 /company helix /validate /help /clear[/]
"""
HELP = """[b]Commands[/]  [dim](run tools directly, still audited)[/]
  /portfolio            IFRS 9 ECL by stage
  /loan <n>             borrower risk rating
  /vendor <Vnnn|all>    forensic red-flag scan
  /company <name> [yr]  ratios and going-concern flags
  /validate             PD model AUC / calibration
  /clear                clear chat    [dim]ctrl+l[/]
[b]Keys[/]  ctrl+a audit panel · ctrl+q quit"""
SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"


class RiskCopilotApp(App):
    TITLE = "RISK COPILOT"
    CSS = """
    Screen { background: $surface; }
    #body { height: 1fr; }
    #chat-col { width: 3fr; }
    #side { width: 2fr; min-width: 44; }
    #chat { border: round $primary-darken-2; border-title-color: $primary; padding: 0 1; height: 1fr; }
    #status { height: 1; padding: 0 2; color: $text-muted; }
    #prompt { border: round $accent; margin: 0 0 0 0; }
    #subject { border: round $success-darken-1; border-title-color: $success; height: auto;
               min-height: 9; max-height: 14; padding: 0 1; }
    #ecl { border: round $warning-darken-2; border-title-color: $warning; height: 9; }
    #audit { border: round $secondary; border-title-color: $secondary; height: 1fr; padding: 0 1; }
    DataTable { background: transparent; }
    """
    BINDINGS = [
        Binding("ctrl+l", "clear", "Clear"),
        Binding("ctrl+a", "toggle_audit", "Audit panel"),
        Binding("ctrl+q", "quit", "Quit"),
    ]

    def __init__(self, llm, notice: str | None = None):
        super().__init__()
        self.llm = llm
        self.notice = notice
        self.agent = Agent(llm, on_event=self._on_event)
        self.busy = False
        self._spin = 0
        self._status_text = ""

    # ------------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)
        with Horizontal(id="body"):
            with Vertical(id="chat-col"):
                yield RichLog(id="chat", wrap=True, markup=True, highlight=False)
                yield Static("", id="status")
                yield Input(placeholder="Ask about a loan, vendor, company or the portfolio…  (/help)", id="prompt")
            with Vertical(id="side"):
                yield Static(Text("Select a borrower, vendor or company:\n/loan 42   /vendor V033   /company helix",
                                  style="dim"), id="subject")
                yield DataTable(id="ecl", cursor_type="none", zebra_stripes=True)
                yield RichLog(id="audit", wrap=False, markup=True, highlight=False)
        yield Footer()

    def on_mount(self) -> None:
        self.theme = "tokyo-night"
        self.sub_title = getattr(self.llm, "label", "")
        self.query_one("#chat").border_title = "conversation"
        self.query_one("#subject").border_title = "subject"
        self.query_one("#ecl").border_title = "portfolio ECL by stage"
        self.query_one("#audit").border_title = "audit trail"
        table = self.query_one("#ecl", DataTable)
        table.add_columns("stage", "loans", "EAD", "ECL", "cover")
        chat = self.query_one("#chat", RichLog)
        chat.write(Text.from_markup(BANNER))
        if self.notice:
            chat.write(Text.from_markup(f"[yellow]⚠ {self.notice}[/]"))
        self.query_one("#prompt").disabled = True
        self.set_interval(0.1, self._tick)
        self.run_worker(self._boot(), exclusive=True, group="boot")

    async def _boot(self) -> None:
        self._set_status("starting MCP server…", busy=True)
        try:
            await self.agent.start()
        except Exception as exc:  # noqa: BLE001
            self._set_status(f"[red]MCP server failed: {exc}[/]")
            return
        await self.agent.direct("startup", "portfolio_ecl", {})
        self._set_status(f"ready · {len(self.agent.tools)} tools loaded over MCP")
        prompt = self.query_one("#prompt", Input)
        prompt.disabled = False
        prompt.focus()

    async def on_unmount(self) -> None:
        await self.agent.close()

    # ------------------------------------------------------------- status line
    def _set_status(self, text: str, busy: bool = False) -> None:
        self._status_text, self.busy = text, busy
        if not busy:
            self.query_one("#status", Static).update(Text.from_markup(f"[green]●[/] {text}"))

    def _tick(self) -> None:
        if self.busy:
            self._spin = (self._spin + 1) % len(SPIN)
            self.query_one("#status", Static).update(Text.from_markup(f"[#7aa2f7]{SPIN[self._spin]}[/] {self._status_text}"))

    # ------------------------------------------------------------- agent events
    def _on_event(self, kind: str, data: dict) -> None:
        audit = self.query_one("#audit", RichLog)
        if kind == "thinking":
            self._set_status(f"thinking… (round {data['turn']})", busy=True)
        elif kind == "tool_start":
            args = ", ".join(f"{k}={v}" for k, v in data["args"].items())
            self._set_status(f"calling {data['tool']}({args})", busy=True)
        elif kind == "tool_end":
            e = data["entry"]
            res = json.loads(e["result"])
            ok = "error" not in res
            args = " ".join(f"{k}={v}" for k, v in e["args"].items())
            audit.write(Text.from_markup(
                f"[dim]{e['ts'][11:19]}[/] {'[green]✓[/]' if ok else '[red]✗[/]'} [b]{e['tool']}[/] "
                f"[dim]{args[:34]}  {e['duration_ms']:.0f}ms  #{e['result_sha256'][:8]}[/]"))
            self._update_panels(e["tool"], res)
        elif kind == "guardrail":
            audit.write(Text.from_markup(f"[yellow]⚑ {data['stage']} guardrail:[/] [dim]{data['reason'][:60]}[/]"))

    def _update_panels(self, tool: str, data: dict) -> None:
        if tool == "portfolio_ecl" and "error" not in data:
            table = self.query_one("#ecl", DataTable)
            table.clear()
            for key, s in data["stages"].items():
                colour = STAGE_COLOURS[key]
                table.add_row(Text(key.replace("_", " "), style=colour), Text(f"{s['loans']:,}", justify="right"),
                              Text(money(s["ead"]), justify="right"), Text(money(s["ecl"]), justify="right"),
                              Text(f"{s['coverage_pct']}%", style=colour, justify="right"))
            table.add_row(Text("total", style="bold"), Text(f"{data['loans']:,}", justify="right", style="bold"),
                          Text(money(data["total_ead"]), justify="right", style="bold"),
                          Text(money(data["total_ecl"]), justify="right", style="bold"),
                          Text(f"{data['coverage_pct']}%", justify="right", style="bold"))
        view = render_subject(tool, data)
        if view is not None:
            self.query_one("#subject", Static).update(view)

    # ------------------------------------------------------------- input
    @on(Input.Submitted, "#prompt")
    async def _submit(self, event: Input.Submitted) -> None:
        text = event.value.strip()
        event.input.value = ""
        if not text or self.busy:
            return
        chat = self.query_one("#chat", RichLog)
        safe = text.replace("[", "\\[")
        chat.write(Text.from_markup(f"\n[b #7dcfff]you ▸[/] {safe}"))
        event.input.disabled = True
        self.run_worker(self._handle(text), exclusive=True, group="ask")

    async def _handle(self, text: str) -> None:
        chat = self.query_one("#chat", RichLog)
        try:
            if text.startswith("/"):
                await self._command(text, chat)
            else:
                ans = await self.agent.ask(text)
                style = "red" if ans.blocked else "#9ece6a"
                chat.write(Text.from_markup(f"[b {style}]copilot ▸[/]"))
                chat.write(Padding(Markdown(ans.text), (0, 0, 0, 2)))
                for w in ans.warnings:
                    chat.write(Text.from_markup(f"  [yellow]⚠ {w}[/]"))
                if ans.tool_calls:
                    chat.write(Text.from_markup(
                        f"  [dim]{len(ans.tool_calls)} tool call(s) in {ans.turns} round(s), see audit trail[/]"))
        except Exception as exc:  # noqa: BLE001
            chat.write(Text.from_markup(f"[red]error: {type(exc).__name__}: {exc}[/]"))
        finally:
            self._set_status("ready")
            prompt = self.query_one("#prompt", Input)
            prompt.disabled = False
            prompt.focus()

    async def _command(self, text: str, chat: RichLog) -> None:
        cmd, _, arg = text[1:].partition(" ")
        cmd, arg = cmd.lower(), arg.strip()
        label = f"/{cmd} {arg}".strip()
        if cmd == "help":
            chat.write(Text.from_markup(HELP))
        elif cmd == "clear":
            self.action_clear()
        elif cmd in ("quit", "exit"):
            self.exit()
        elif cmd == "portfolio":
            await self.agent.direct(label, "portfolio_ecl", {})
            chat.write(Text.from_markup("[dim]portfolio table updated →[/]"))
        elif cmd == "loan" and arg:
            await self.agent.direct(label, "risk_rating", {"loan_id": arg})
        elif cmd == "vendor":
            a = {} if not arg or arg.lower() == "all" else {"vendor_id": arg}
            await self.agent.direct(label, "red_flag_scan", a)
        elif cmd == "company" and arg:
            m = re.search(r"\b(20\d\d)\b", arg)
            name = re.sub(r"\b20\d\d\b", "", arg).strip()
            await self.agent.direct(label, "financial_ratios", {"company": name, "year": int(m.group(1)) if m else 2024})
        elif cmd == "validate":
            out = json.loads(await self.agent.direct(label, "validate_pd_model", {}))
            chat.write(Text.from_markup(
                f"[b]PD model[/] AUC [cyan]{out['auc']}[/]  Gini [cyan]{out['gini']}[/]  n={out['sample']:,}  [dim]{out['note']}[/]"))
        else:
            chat.write(Text.from_markup("[yellow]unknown or incomplete command, try /help[/]"))

    # ------------------------------------------------------------- actions
    def action_clear(self) -> None:
        self.query_one("#chat", RichLog).clear()
        self.agent.history.clear()

    def action_toggle_audit(self) -> None:
        audit = self.query_one("#audit")
        audit.display = not audit.display
