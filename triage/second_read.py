"""Second read for scan-only declines. Only ever used to CONFIRM a decline; it can never create one.
For a hard rule that FAILED and whose evidence is all from a scanned document, the model re-reads only the cited page(s), BLIND (it is never
shown the first-read figure). Python then says "agree" only if the re-read figures are identical to the first read AND the rule still fails
when re-applied (by the same rule function) to the re-read figures. Anything else is "disagree" or "not_run", and the pack is referred.
Specs exist for three rules: min_annual_revenue (accounts), ccj (credit report), average_balance (bank statement). Other scan-only failures stay referred.
Saved answers: outputs/<pack>_second_<rule>_...json, replayed by default; the API is called only with --live (see model_steps.Steps)."""
import hashlib, io
from datetime import date
from pathlib import Path

from common import norm
from facts import Fv, CcjFact
import rules
from model_steps import Steps, NeedsLive, input_key

SCAN = "not_checkable_scan"


def scan_only(r) -> bool:
    return bool(r.evidence) and all(e.page_check == SCAN for e in r.evidence)


def page_pdf(path: Path, page: int) -> bytes:
    """One page of a PDF as its own PDF (raises if the page does not exist)."""
    from pypdf import PdfReader, PdfWriter
    w = PdfWriter(); w.add_page(PdfReader(str(path)).pages[page - 1])
    b = io.BytesIO(); w.write(b)
    return b.getvalue()


def _key(c):
    """Hash of what the model is given: prompt, tool, and the bytes of the PDF. None if the file is not there (then no staleness check)."""
    try:
        return input_key(c["prompt"], c["tool"]["name"], c["page"], hashlib.sha256(Path(c["path"]).read_bytes()).hexdigest())
    except OSError:
        return None


def _call_page(c):
    from llm_common import call_tool_content
    return call_tool_content(c["tool"], c["prompt"], pdf_bytes=page_pdf(c["path"], c["page"]), max_tokens=600)


# ------------------------------------------------------------------ tools and prompts (the first-read figure is never in a prompt)
FIG_TOOL = {"name": "submit_figure", "description": "Report one figure printed on this page.",
            "input_schema": {"type": "object", "required": ["found"], "properties": {
                "found": {"type": "boolean"}, "value": {"type": ["number", "null"]}, "quote": {"type": ["string", "null"]}}}}
REVENUE_PROMPT = ("This is one page from a company's annual accounts. Call submit_figure. Find the CURRENT (most recent) year's turnover (also called revenue or sales). "
                  "value: that figure in pounds as a plain number (if the page says amounts are in thousands, multiply by 1000). quote: the printed line. "
                  "If the page shows no turnover figure, set found=false and value=null. Copy only what is printed; do not calculate.")
CCJ_TOOL = {"name": "submit_ccjs", "description": "List the county court judgment rows printed on this page.",
            "input_schema": {"type": "object", "required": ["rows"], "properties": {"rows": {"type": "array", "items": {
                "type": "object", "required": ["amount", "status", "judgment_date", "against"], "properties": {
                    "amount": {"type": ["number", "null"]}, "status": {"type": ["string", "null"]},
                    "judgment_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"}, "against": {"type": ["string", "null"]}}}}}}}
CCJ_PROMPT = ("This is one page from a credit report. Call submit_ccjs. List every county court judgment row on this page: amount in pounds (a number), "
              "status exactly as printed (for example Satisfied or Unsatisfied), judgment date as YYYY-MM-DD, and who it is against, as printed. "
              "List only judgments. If there are none on this page, return an empty list. Copy only what is printed.")
BAL_TOOL = {"name": "submit_balance", "description": "Report the last transaction of a month on this page and the balance after it.",
            "input_schema": {"type": "object", "required": ["found"], "properties": {
                "found": {"type": "boolean"}, "last_transaction_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
                "balance": {"type": ["number", "null"]}}}}


def bal_prompt(month_label: str) -> str:
    return (f"This is one page of a business bank statement. Call submit_balance. Find the LAST transaction dated in {month_label} on this page (the latest date in that month) "
            "and report its date as YYYY-MM-DD and the running balance shown after it, in pounds, as a number: negative if the statement shows it with a minus sign, "
            "in brackets, as DR, or as overdrawn. If the page has no transaction in that month, set found=false. Copy only what is printed; do not calculate.")


def _eq(a, b) -> bool:
    return a is not None and b is not None and abs(float(a) - float(b)) < 0.005


def _pdate(s):
    try:
        return date.fromisoformat(s) if s else None
    except (TypeError, ValueError):
        return None


def _usable(raw) -> bool:
    return isinstance(raw, dict) and not raw.get("_no_tool_call")


# ------------------------------------------------------------------ one planner per rule: returns (calls, judge) or (None, reason)
# judge(raws) -> ("agree"|"disagree", why, detail). require_fail=False is used only by the agreement check on rules that PASS.
def _plan_revenue(pack, f, pol, r, data, require_fail=True):
    v, e = f.turnover_current.value, f.turnover_current.ev
    if v is None or e is None or e.page is None or not e.document:
        return None, "no cited page for the revenue figure"
    calls = [{"name": f"{pack}_second_min_annual_revenue_p{e.page}", "path": data / "packs" / e.document, "page": e.page, "tool": FIG_TOOL, "prompt": REVENUE_PROMPT}]

    def judge(raws):
        raw = raws[0]
        if not _usable(raw) or not raw.get("found") or raw.get("value") is None:
            return "disagree", "revenue not found on the cited page", {"first": v, "reread": None}
        val = float(raw["value"]); d = {"first": v, "reread": val}
        if not _eq(val, v):
            return "disagree", f"re-read {val:,.0f} differs from first read {v:,.0f}", d
        if require_fail:
            f2 = f.model_copy(update={"turnover_current": Fv(value=val, ev=e)})
            if rules.min_annual_revenue(f2, pol).status != "fail":
                return "disagree", "the rule does not fail on the re-read figure", d
        return "agree", "", d
    return calls, judge


def _plan_ccj(pack, f, pol, r, data, require_fail=True):
    pages = sorted({(e.document, e.page) for e in r.evidence if e.document})
    if not pages or any(e.page is None or not e.document for e in r.evidence):
        return None, "no cited page for the judgment"
    calls = [{"name": f"{pack}_second_ccj_p{p}", "path": data / "packs" / doc, "page": p, "tool": CCJ_TOOL, "prompt": CCJ_PROMPT} for doc, p in pages]
    on_pages = lambda j: j.ev is not None and (j.ev.document, j.ev.page) in pages
    first = [j for j in f.ccjs if on_pages(j)]
    key = lambda amount, status, d, against: (None if amount is None else round(float(amount), 2), (status or "").strip().lower(), d, norm(against))

    def judge(raws):
        if not all(_usable(x) and isinstance(x.get("rows"), list) for x in raws):
            return "disagree", "no usable answer from the re-read", {}
        rows = [row for x in raws for row in x["rows"]]
        fk = sorted((key(j.amount, j.status, j.judgment_date, j.debtor) for j in first), key=repr)
        rk = sorted((key(row.get("amount"), row.get("status"), _pdate(row.get("judgment_date")), row.get("against")) for row in rows), key=repr)
        d = {"first": [list(map(str, k)) for k in fk], "reread": [list(map(str, k)) for k in rk]}
        if fk != rk:
            return "disagree", "the judgments re-read differ from the first read (amount, status, date, name or count)", d
        if require_fail:
            others = [j for j in f.ccjs if not on_pages(j)]
            f2 = f.model_copy(update={"ccjs": others + list(first)})     # identical rows, so the same rule function is re-applied to them
            if rules.ccj(f2, pol).status != "fail":
                return "disagree", "the rule does not fail on the re-read judgments", d
        return "agree", "", d
    return calls, judge


def _plan_balance(pack, f, pol, r, data, require_fail=True):
    n = pol.hard_rules.balance_months
    keys = sorted(f.month_end_balances)[-n:]
    if len(keys) < n or any(k not in f.month_end_evidence or f.month_end_evidence[k].page is None for k in keys):
        return None, "no cited page for a month-end balance"
    calls = []
    for k in keys:
        e = f.month_end_evidence[k]
        calls.append({"name": f"{pack}_second_average_balance_{k[:7]}_p{e.page}", "path": data / "packs" / e.document, "page": e.page, "tool": BAL_TOOL,
                      "prompt": bal_prompt(date.fromisoformat(k).strftime("%B %Y"))})

    def judge(raws):
        new, d = dict(f.month_end_balances), {"first": {k: f.month_end_balances[k] for k in keys}, "reread": {}}
        for k, raw in zip(keys, raws):
            td = _pdate(raw.get("last_transaction_date")) if _usable(raw) else None
            if not _usable(raw) or not raw.get("found") or raw.get("balance") is None or td is None:
                return "disagree", f"month-end balance for {k[:7]} not found on the cited page", d
            if (td.year, td.month) != (int(k[:4]), int(k[5:7])):
                return "disagree", f"re-read transaction {td} is not in the month {k[:7]}", d
            d["reread"][k] = float(raw["balance"])
            if not _eq(raw["balance"], f.month_end_balances[k]):
                return "disagree", f"month-end {k[:7]}: re-read {float(raw['balance']):,.2f} differs from first read {f.month_end_balances[k]:,.2f}", d
            new[k] = float(raw["balance"])
        if require_fail and rules.average_balance(f.model_copy(update={"month_end_balances": new}), pol).status != "fail":
            return "disagree", "the rule does not fail on the re-read balances", d
        return "agree", "", d
    return calls, judge


PLANNERS = {"min_annual_revenue": _plan_revenue, "ccj": _plan_ccj, "average_balance": _plan_balance}


def plan(pack, f, pol, hard, data, require_fail=True, rule_status=("fail",)):
    """{rule_id: (calls, judge) or (None, reason)} for hard rules with a given status whose evidence is all scanned. No model call here."""
    out = {}
    for r in hard:
        if r.status in rule_status and scan_only(r):
            out[r.rule_id] = PLANNERS[r.rule_id](pack, f, pol, r, Path(data), require_fail) if r.rule_id in PLANNERS else (None, "no re-read specification for this rule")
    return out


def call_names(pack, f, pol, hard, data):
    """Names of the saved answers a run would need (used by --dry-run)."""
    return [c["name"] for calls, _ in plan(pack, f, pol, hard, data).values() if calls for c in calls]


def run_second_reads(pack, f, pol, hard, data, steps: Steps, require_fail=True, rule_status=("fail",)):
    """Returns ({rule_id: 'agree'|'disagree'|'not_run'}, audit). A missing saved answer raises NeedsLive (nothing is guessed).
    Any other problem (API error, page missing in the PDF) is 'not_run', which refers the pack."""
    verdicts, audit = {}, {}
    for rule_id, (calls, judge) in plan(pack, f, pol, hard, data, require_fail, rule_status).items():
        if calls is None:
            verdicts[rule_id], audit[rule_id] = "not_run", {"verdict": "not_run", "why": judge}
            continue
        raws, source = [], []
        try:
            for c in calls:
                raw, _, how = steps.get(c["name"], lambda c=c: _call_page(c), key=_key(c))
                raws.append(raw); source.append(how)
        except NeedsLive:
            raise
        except Exception as e:                      # e.g. API error, page not in the PDF: nothing is saved, the pack is referred
            verdicts[rule_id], audit[rule_id] = "not_run", {"verdict": "not_run", "why": f"{type(e).__name__}: {e}"[:200]}
            continue
        verdict, why, detail = judge(raws)
        verdicts[rule_id] = verdict
        audit[rule_id] = {"verdict": verdict, "why": why, "calls": [c["name"] for c in calls], "source": source, **detail}
    return verdicts, audit