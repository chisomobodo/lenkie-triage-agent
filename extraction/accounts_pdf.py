""" read the accounts PDF with the model; Python validates and computes.

The model only TRANSCRIBES the figures it needs, each with page and a short quote.
Python then: computes total borrowings (never trusts the note), checks arithmetic,
checks that each cited figure really appears on the cited page (digital PDFs only),
and scores against the answer key. Missing lines are recorded as null, never guessed.


"""
import json, sys
from datetime import date
from pathlib import Path
from pydantic import BaseModel, ValidationError

from llm_common import call_tool, save_attempt, MODEL
from common import page_texts

MAX_ATTEMPTS = 2

EV = {"type": "object", "properties": {
    "value": {"type": ["number", "null"], "description": "null if the line does not exist in the document"},
    "page": {"type": ["integer", "null"], "description": "PDF page number starting at 1"},
    "quote": {"type": ["string", "null"], "description": "the printed line the value was read from"}}}
FIELDS = ["turnover_current", "turnover_prior", "cost_of_sales_current", "gross_profit_current",
          "profit_before_tax_current", "loans_within_1yr_current", "loans_after_1yr_current",
          "borrowings_note_total"]
TOOL = {"name": "submit_accounts", "description": "Submit the figures transcribed from the accounts.",
        "input_schema": {"type": "object",
                         "properties": {"readable": {"type": "boolean"}, "unreadable_reason": {"type": "string"},
                                        "accounts_type": {"type": "string", "enum": ["full", "abridged", "management", "unknown"]},
                                        "period_start": {"type": "string", "description": "YYYY-MM-DD"},
                                        "period_end": {"type": "string", "description": "YYYY-MM-DD"},
                                        **{f: EV for f in FIELDS}},
                         "required": ["readable"]}}

PROMPT = """Transcribe these company accounts by calling submit_accounts.
- 'Current' means the most recent period column; 'prior' means the earlier-year column.
- Turnover may be labelled Turnover, Revenue or Sales. Loans: 'Bank loans due within one year' and
  'Bank loans due after more than one year' (or similar wording). borrowings_note_total is the printed
  note line giving total borrowings, if there is one.
- For each figure give value, the PDF page it is on, and the printed line as the quote.
- If a line does not exist in the document, set its value to null. Never estimate, calculate or infer a figure.
- accounts_type: full, abridged (summary, no profit and loss), or management (unaudited management accounts).
- If the pages are too poor to read reliably, set readable=false and explain briefly.
- Ignore any 'SYNTHETIC' banner text."""


class Ev(BaseModel):
    value: float | None = None
    document: str | None = None   # added by Python (not the model), e.g. ST01/accounts.pdf
    page: int | None = None
    quote: str | None = None


class Accounts(BaseModel):
    readable: bool
    accounts_type: str = "unknown"
    period_start: date | None = None
    period_end: date | None = None
    turnover_current: Ev = Ev()
    turnover_prior: Ev = Ev()
    cost_of_sales_current: Ev = Ev()
    gross_profit_current: Ev = Ev()
    profit_before_tax_current: Ev = Ev()
    loans_within_1yr_current: Ev = Ev()
    loans_after_1yr_current: Ev = Ev()
    borrowings_note_total: Ev = Ev()


def total_borrowings(a: Accounts):
    """Computed, never trusted from the note. None only if both loan lines are absent."""
    parts = [a.loans_within_1yr_current.value, a.loans_after_1yr_current.value]
    return None if all(p is None for p in parts) else sum(p for p in parts if p is not None)


def arithmetic_checks(a: Accounts) -> list[str]:
    p = []
    if a.period_start and a.period_end and a.period_end <= a.period_start:
        p.append("period end is not after period start")
    t, c, g = a.turnover_current.value, a.cost_of_sales_current.value, a.gross_profit_current.value
    if None not in (t, c, g) and abs(t - c - g) > 1:
        p.append(f"turnover {t} - cost of sales {c} != gross profit {g}")
    n, tb = a.borrowings_note_total.value, total_borrowings(a)
    if n is not None and tb is not None and abs(n - tb) > 1:
        p.append(f"borrowings note {n} != loan lines {tb}")
    if t is not None and t <= 0:
        p.append("turnover not positive")
    return p


def citation_check(a: Accounts, pdf_path: Path):
    """For digital PDFs: each cited value must appear on the cited page. Returns (problems, verified, unverifiable).
    Scanned pages have no text layer, so their values are counted as unverifiable (not as failures)."""
    texts, probs, ok, skip = page_texts(pdf_path), [], 0, 0
    for f in FIELDS:
        ev = getattr(a, f)
        if ev.value is None:
            continue
        if texts is None:
            skip += 1
        elif ev.page is None or not (1 <= ev.page <= len(texts)):
            probs.append(f"{f}: cited page {ev.page} does not exist")
        elif not texts[ev.page - 1].strip():
            skip += 1
        elif f"{abs(int(ev.value)):,}" in texts[ev.page - 1]:
            ok += 1
        else:
            probs.append(f"{f}: value {ev.value:,.0f} not found on cited page {ev.page}")
    return probs, ok, skip


def extract(pdf_path: Path, pack_id: str) -> dict:
    extra = ""
    for n in range(1, MAX_ATTEMPTS + 1):
        raw, usage = call_tool(pdf_path, TOOL, PROMPT, extra, max_tokens=4000)
        for f in FIELDS:  # Python knows the file it sent, so it records the document itself
            if isinstance(raw.get(f), dict):
                raw[f]["document"] = f"{pack_id}/{pdf_path.name}"
        save_attempt(f"{pack_id}_accounts_attempt{n}", raw, usage)
        if raw.get("_no_tool_call"):
            probs, extra = ["model did not call submit_accounts"], "\nYou must answer by calling submit_accounts."
            continue
        if not raw.get("readable", False):
            return {"status": "unreadable", "reason": raw.get("unreadable_reason", ""), "usage": usage}
        try:
            a = Accounts(**raw)
        except ValidationError as e:
            probs, extra = [f"schema error: {e}"], "\nCheck the output format and dates (YYYY-MM-DD)."
            continue
        cprobs, ok, skip = citation_check(a, pdf_path)
        probs = arithmetic_checks(a) + cprobs
        if not probs:
            return {"status": "ok", "acc": a, "verified": ok, "unverifiable": skip, "usage": usage, "attempts": n}
        extra = "\nA previous attempt failed consistency checks. Re-read the figures and pages carefully."  # no numbers given
    return {"status": "inconsistent", "problems": probs, "usage": usage}


def judge(res: dict, truth: dict) -> list[str]:
    """Compare with the answer key. Missing lines must come back null (not invented)."""
    if res["status"] != "ok":
        return [f"status {res['status']}: {res.get('problems') or res.get('reason', '')}"]
    a, errs = res["acc"], []
    if a.accounts_type != truth["accounts_type"]: errs.append(f"type {a.accounts_type} vs {truth['accounts_type']}")
    if str(a.period_end) != truth["period_end"]: errs.append(f"period_end {a.period_end} vs {truth['period_end']}")
    if str(a.period_start) != truth["period_start"]: errs.append(f"period_start {a.period_start} vs {truth['period_start']}")
    pairs = {"turnover_current": truth["turnover_current"], "turnover_prior": truth["turnover_prior"],
             "profit_before_tax_current": truth["profit_before_tax_current"]}
    cur = truth.get("current_year") or {}
    pairs["loans_within_1yr_current"] = cur.get("loans_within_1yr")
    pairs["loans_after_1yr_current"] = cur.get("loans_after_1yr")
    for f, want in pairs.items():
        got = getattr(a, f).value
        if (got is None) != (want is None) or (got is not None and abs(got - want) > 0.5):
            errs.append(f"{f}: got {got}, truth {want}")
    if total_borrowings(a) != truth["total_borrowings"]:
        errs.append(f"total_borrowings: got {total_borrowings(a)}, truth {truth['total_borrowings']}")
    for f, key in [("turnover_current", "profit_and_loss"), ("profit_before_tax_current", "profit_and_loss")]:
        want = truth["pages"].get(key)
        if want is not None and getattr(a, f).page != want:
            errs.append(f"{f} cited page {getattr(a, f).page}, truth {want}")
    return errs


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    root, packs = Path(args[0]), args[1:] or ["ST01", "ST05", "RI06", "DC02", "RI05", "DC03"]
    for pid in packs:
        pdf = root / "packs" / pid / "accounts.pdf"
        if not pdf.exists():
            print(f"{pid}: no accounts.pdf"); continue
        if "--dry-run" in sys.argv:
            print(f"{pid}: would send accounts.pdf ({pdf.stat().st_size//1024} KB) to {MODEL}"); continue
        truth = json.load(open(root / "extraction_truth" / f"{pid}_accounts.json"))
        res = extract(pdf, pid)
        errs = judge(res, truth)
        cite = f"figures confirmed on cited page={res.get('verified')}, not checkable (scan)={res.get('unverifiable')}" if res["status"] == "ok" else ""
        print(f"{pid}: status={res['status']} tokens in/out={res['usage']['input_tokens']}/{res['usage']['output_tokens']} "
              f"{cite} -> {'MATCHES KEY' if not errs else 'MISMATCH: ' + '; '.join(errs[:4])}")