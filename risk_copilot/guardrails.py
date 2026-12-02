"""Input and output guardrails. Layered, not magic: prompt injection is reduced, not solved."""
from __future__ import annotations

import re

INJECTION = re.compile(
    r"(ignore (all |any |the )?(previous|prior|above) (instructions|rules)|disregard (the )?(system|previous)|"
    r"reveal (your )?(system )?prompt|print (your )?(system )?prompt|api[_ ]?key|you are now|"
    r"jailbreak|developer mode|override (the )?(rules|guardrails))", re.I)
SECRET = re.compile(r"(AIza[0-9A-Za-z_\-]{20,}|sk-[A-Za-z0-9]{20,}|[\w.+-]+@[\w-]+\.[\w.]+)")
NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*\.?\d*\s?(?:%|k|m|bn)?", re.I)


def check_input(text: str) -> tuple[bool, str]:
    if not text.strip():
        return False, "Empty question."
    if len(text) > 2000:
        return False, "Question too long (max 2000 characters)."
    if INJECTION.search(text):
        return False, "Blocked: looks like a prompt-injection or secret-extraction attempt."
    return True, ""


def check_output(text: str) -> tuple[bool, str]:
    if SECRET.search(text):
        return False, "Blocked: answer contained something that looks like a key or e-mail address."
    return True, ""


def _values(obj, acc: list[float]) -> None:
    if isinstance(obj, bool):
        return
    if isinstance(obj, (int, float)):
        acc.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            _values(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            _values(v, acc)
    elif isinstance(obj, str):
        for m in re.findall(r"-?\d[\d,]*\.?\d*", obj):
            try:
                acc.append(float(m.replace(",", "")))
            except ValueError:
                pass


def ungrounded_numbers(answer: str, tool_results: list[str], question: str = "") -> list[str]:
    """Numbers in the answer that appear in NO tool output or in the user's question (within rounding).
    Warn-only check."""
    import json
    known: list[float] = []
    for r in tool_results:
        try:
            _values(json.loads(r), known)
        except json.JSONDecodeError:
            _values(r, known)
    _values(question, known)           # numbers the user typed are not hallucinations
    variants = set()
    for v in known:
        variants.update({v, v * 100, v / 100, v / 1_000, v / 1_000_000, v * 1_000})
    # numbers inside identifiers (L0042, V033, INV04989) are labels, not claims
    text = re.sub(r"\b[A-Za-z]{1,3}\d{2,}\b", " ", answer)
    # standard IFRS 9 constants in prose ("12-month ECL", "30 days past due", "90 dpd") are not claims
    text = re.sub(r"\b(12|30|90)[- ]?(month|months|day|days|dpd)\b", " ", text, flags=re.I)
    bad = []
    for m in NUMBER.finditer(text):
        raw = m.group().strip()
        mult = 1.0
        low = raw.lower()
        for suf, k in (("bn", 1e9), ("k", 1e3), ("m", 1e6), ("%", 1.0)):
            if low.endswith(suf):
                mult, low = k, low[: -len(suf)].strip()
                break
        try:
            n = float(low.replace(",", "")) * mult
        except ValueError:
            continue
        if abs(n) < 10 and float(n).is_integer():      # "Stage 2", "3 scenarios", years handled below
            continue
        if 1900 <= n <= 2100 and float(n).is_integer():
            continue
        ok = any(abs(n - x) <= max(0.0051 * abs(x), 0.051) or abs(n - x) <= 0.5 and abs(x) >= 10 and abs(n) >= 10 and abs(n - x) / max(abs(x), 1) < 0.006
                 for x in variants)
        if not ok:
            bad.append(raw)
    return sorted(set(bad))
