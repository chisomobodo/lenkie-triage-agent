"""bank statement extraction support (no LLM needed for CSV).

Design: the reader (CSV parser now, LLM for PDFs later) only TRANSCRIBES transactions.
Python then validates (running balance) and computes every figure.
Each transaction keeps its source file and page, so any figure can be traced.
"""
import csv, json
from datetime import date, timedelta
from calendar import monthrange
from pathlib import Path
from pydantic import BaseModel, field_validator

TOL = 0.01  # pence tolerance for balance arithmetic


class Txn(BaseModel):
    date: date
    description: str
    money_in: float = 0.0
    money_out: float = 0.0
    balance: float
    source_file: str
    page: int = 1  # CSV has no pages; PDFs will carry the real page

    @field_validator("money_in", "money_out", mode="before")
    @classmethod
    def blank_is_zero(cls, v):
        return 0.0 if v in ("", None) else v


class Statement(BaseModel):
    opening_balance: float
    txns: list[Txn]


OPENING_ROWS = {"OPENING BALANCE", "BALANCE BROUGHT FORWARD"}      # the wordings seen so far for the first line
HEADER_WORDS = {"date": "date", "description": "description", "moneyin": "in", "moneyout": "out", "balance": "balance"}


def parse_csv(path: Path) -> Statement:
    """Finds the header row by its words (an optional banner line above it is skipped) and reads the columns by name,
    so 'Money in' and 'money_in' both work. The first line may be an opening balance row under either wording."""
    rows = list(csv.reader(open(path, newline="", encoding="utf-8-sig")))
    norm_cell = lambda c: "".join(ch for ch in c.lower() if ch.isalnum())
    hi = next((i for i, r in enumerate(rows) if {"date", "description", "balance"} <= {norm_cell(c) for c in r}), None)
    if hi is None:
        raise ValueError("no header row with date, description and balance columns")
    col = {HEADER_WORDS[norm_cell(c)]: j for j, c in enumerate(rows[hi]) if norm_cell(c) in HEADER_WORDS}
    if not {"date", "description", "balance", "in", "out"} <= set(col):
        raise ValueError("header row is missing money in / money out columns")
    opening, txns = None, []
    for r in rows[hi + 1:]:
        if not any(r):
            continue
        if r[col["description"]].strip().upper() in OPENING_ROWS:
            opening = float(r[col["balance"]])
            continue
        txns.append(Txn(date=r[col["date"]], description=r[col["description"]], money_in=r[col["in"]], money_out=r[col["out"]],
                        balance=float(r[col["balance"]]), source_file=path.name))
    if opening is None:
        raise ValueError("no opening balance row")
    return Statement(opening_balance=opening, txns=txns)


def check_running_balance(st: Statement) -> list[str]:
    """Every line must satisfy: previous balance + in - out = balance. Returns problems."""
    problems, prev = [], st.opening_balance
    for i, t in enumerate(st.txns):
        expected = round(prev + t.money_in - t.money_out, 2)
        if abs(expected - t.balance) > TOL:
            problems.append(f"line {i+1} ({t.date}, page {t.page}): expected {expected}, found {t.balance}")
        prev = t.balance
    return problems


# --- classification of descriptions (ASSUMPTION: keyword rules fit the synthetic data only;
#     real statements need an LLM tag or a lender list; this is a known limitation) ---
def is_bounced(d): return d.upper().startswith("UNPAID DD")
def lender_name(d):
    return d.split(" - ", 1)[1].replace(" LOAN REPAYMENT", "") if "LOAN REPAYMENT" in d.upper() else None
def is_hmrc(d): return d.upper().startswith("HMRC")


def compute_metrics(st: Statement) -> dict:
    t = st.txns
    last = max(x.date for x in t)
    by_month_last = {}   # month-end key -> balance of the last transaction in that month
    inflows = {}
    for x in t:
        k = date(x.date.year, x.date.month, monthrange(x.date.year, x.date.month)[1]).isoformat()
        by_month_last[k] = x.balance  # txns are in date order
        inflows[k] = round(inflows.get(k, 0) + x.money_in, 2)
    start90 = last - timedelta(days=89)
    return {
        "months": len(by_month_last),
        "month_end_balances": by_month_last,
        "monthly_inflows": inflows,
        "bounced_payments_in_last_90_days": sum(1 for x in t if is_bounced(x.description) and x.date >= start90),
        "distinct_lenders": sorted({n for x in t if (n := lender_name(x.description))}),
        "hmrc_evidence": sorted({x.description for x in t if is_hmrc(x.description)}),
        "last_transaction_date": last.isoformat(),
    }


def score(metrics: dict, truth: dict) -> list[str]:
    """Compare with the answer key; returns a list of mismatches (empty = all match)."""
    errs = []
    for k in ["months", "bounced_payments_in_last_90_days", "distinct_lenders",
              "hmrc_evidence", "last_transaction_date"]:
        if metrics[k] != truth[k]:
            errs.append(f"{k}: got {metrics[k]!r}, truth {truth[k]!r}")
    for k in ["month_end_balances", "monthly_inflows"]:
        for m, v in truth[k].items():
            g = metrics[k].get(m)
            # truth month-end balances are the statement's closing balance for that month
            if g is None or abs(g - v) > 1.0:
                errs.append(f"{k}[{m}]: got {g}, truth {v}")
    return errs


if __name__ == "__main__":
    import sys
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("data")
    ok = bad = 0
    for p in sorted((root / "packs").glob("*/bank_statements.csv")):
        pid = p.parent.name
        truth = json.load(open(root / "extraction_truth" / f"{pid}_bank.json"))
        st = parse_csv(p)
        probs = check_running_balance(st) + score(compute_metrics(st), truth)
        print(pid, "OK" if not probs else f"PROBLEMS: {probs[:3]}")
        ok += not probs; bad += bool(probs)
    print(f"\nCSV packs checked: {ok + bad}; all match: {ok}; with problems: {bad}")