"""read PDF bank statements with the model, then validate with Python.

The model only TRANSCRIBES (transactions, closing balances, page numbers). Python then
checks the arithmetic, computes every figure and scores against the answer key.
It never guesses: unreadable pages come back as unreadable, and the pack goes to a human.


"""
import json, sys
from datetime import date
from pathlib import Path
from pydantic import BaseModel, ValidationError

from bank_extract import Statement, Txn, check_running_balance, compute_metrics, score
from llm_common import call_tool, save_attempt, MODEL

MAX_ATTEMPTS = 2              # first try + one retry

TOOL = {
    "name": "submit_statement",
    "description": "Submit the transcribed bank statement.",
    "input_schema": {
        "type": "object",
        "properties": {
            "readable": {"type": "boolean",
                         "description": "false if the pages are too poor to read figures reliably"},
            "unreadable_reason": {"type": "string"},
            "transactions": {"type": "array", "items": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                    "description": {"type": "string"},
                    "money_in": {"type": "number"},
                    "money_out": {"type": "number"},
                    "balance": {"type": "number", "description": "keep the sign; overdrawn is negative"},
                    "page": {"type": "integer", "description": "PDF page number, starting at 1"}},
                "required": ["date", "description", "balance", "page"]}},
            "closing_balances": {"type": "array", "items": {
                "type": "object",
                "properties": {"date": {"type": "string"}, "balance": {"type": "number"},
                               "page": {"type": "integer"}},
                "required": ["date", "balance", "page"]}},
        },
        "required": ["readable", "transactions", "closing_balances"],
    },
}

PROMPT = """Transcribe this bank statement exactly as printed, by calling submit_statement.
Rules:
- One entry per transaction line, in order, with the PDF page number it appears on.
- Copy numbers exactly. Overdrawn (negative) balances must keep their minus sign or brackets as a negative number.
- Also list each "CLOSING BALANCE" line with its date and page.
- Do NOT guess, repair or infer any figure. If a page is too poor to read reliably, set readable=false
  and explain briefly; do not invent transactions.
- Ignore any 'SYNTHETIC' banner text; it is not a transaction."""


class Model(BaseModel):
    readable: bool
    unreadable_reason: str = ""
    transactions: list[dict]
    closing_balances: list[dict]


def call_model(pdf_path: Path, extra: str = ""):
    return call_tool(pdf_path, TOOL, PROMPT, extra, max_tokens=16000)


def build_statement(raw: dict, source_file: str) -> Statement:
    """Turn model output into a validated Statement. The PDF has no opening balance line, so it is
    derived from the first transaction (the first line is therefore not independently checked)."""
    m = Model(**raw)
    txns = [Txn(date=t["date"], description=t["description"], money_in=t.get("money_in", 0) or 0,
                money_out=t.get("money_out", 0) or 0, balance=t["balance"],
                source_file=source_file, page=t["page"]) for t in m.transactions]
    if not txns:
        raise ValueError("no transactions returned")
    first = txns[0]
    return Statement(opening_balance=round(first.balance - first.money_in + first.money_out, 2), txns=txns)


def closing_check(raw: dict, st: Statement) -> list[str]:
    """Each stated CLOSING BALANCE must equal the last transaction balance in that month."""
    last = {}
    for t in st.txns:
        last[(t.date.year, t.date.month)] = t.balance
    probs = []
    for c in raw["closing_balances"]:
        d = date.fromisoformat(c["date"])
        got = last.get((d.year, d.month))
        if got is None or abs(got - c["balance"]) > 0.01:
            probs.append(f"closing balance {c['date']}: stated {c['balance']}, last transaction {got}")
    return probs


def extract_pdf(pdf_path: Path, pack_id: str) -> dict:
    """Returns {status, statement metrics, problems, usage}. status: ok | unreadable | inconsistent."""
    extra, attempts = "", []
    for n in range(1, MAX_ATTEMPTS + 1):
        raw, usage = call_model(pdf_path, extra)
        doc = f"{pack_id}/{pdf_path.name}"   # Python records the document; the model does not
        for item in raw.get("transactions", []) + raw.get("closing_balances", []):
            item["document"] = doc
        save_attempt(f"{pack_id}_bank_attempt{n}", raw, usage)
        if raw.get("_no_tool_call"):
            attempts.append(["model did not call submit_statement"]); extra = "\nYou must answer by calling submit_statement."; continue
        if not raw.get("readable", False):
            return {"status": "unreadable", "reason": raw.get("unreadable_reason", ""), "usage": usage}
        try:
            st = build_statement(raw, pdf_path.name)
        except (ValidationError, ValueError, KeyError) as e:
            probs = [f"schema/format error: {e}"]
        else:
            probs = check_running_balance(st) + closing_check(raw, st)
            if not probs:
                return {"status": "ok", "statement": st, "usage": usage, "attempts": n}
        attempts.append(probs)
        # retry hint names pages only; it does NOT give corrected numbers (the model must re-read)
        pages = sorted({int(p.split("page ")[1].split(")")[0]) for p in probs if "page " in p}) if probs else []
        extra = f"\nA previous attempt failed arithmetic checks near page(s) {pages}. Re-read those pages carefully."
    return {"status": "inconsistent", "problems": attempts[-1], "usage": usage}


def judge(pack_id: str, res: dict, truth: dict) -> list[str]:
    """Compare with the answer key. For RI04 the CORRECT result is 'unreadable' (or inconsistent)."""
    if truth.get("scan_quality") == "unreadable":
        return [] if res["status"] != "ok" else ["invented figures from an unreadable scan"]
    if res["status"] != "ok":
        return [f"expected readable, got {res['status']}"]
    st = res["statement"]
    errs = score(compute_metrics(st), truth)
    pages = {}
    for t in st.txns:
        pages[t.date.strftime("%Y-%m")] = t.page
    for m, p in truth.get("closing_balance_pages", {}).items():
        if pages.get(m[:7]) != p:
            errs.append(f"citation page for {m}: got {pages.get(m[:7])}, truth {p}")
    return errs


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    root, packs = Path(args[0]), args[1:] or ["ST03", "DC09", "RI04", "DC03"]
    dry = "--dry-run" in sys.argv
    for pid in packs:
        pdf = root / "packs" / pid / "bank_statements.pdf"
        if not pdf.exists():
            print(f"{pid}: no bank_statements.pdf (CSV pack; use bank_extract.py)"); continue
        if dry:
            print(f"{pid}: would send {pdf.name} ({pdf.stat().st_size//1024} KB) to {MODEL}"); continue
        truth = json.load(open(root / "extraction_truth" / f"{pid}_bank.json"))
        res = extract_pdf(pdf, pid)
        errs = judge(pid, res, truth)
        print(f"{pid}: status={res['status']} tokens in/out={res['usage']['input_tokens']}/{res['usage']['output_tokens']} "
              f"-> {'MATCHES KEY' if not errs else 'MISMATCH: ' + '; '.join(errs[:4])}")