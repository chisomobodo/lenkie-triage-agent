""" read the credit report PDF with the model; Python validates.

The credit report drives four hard rules (CCJs against the company and its directors, director
bankruptcy or disqualification), so the safety design matters more than speed:
  * the model only TRANSCRIBES; Python decides company vs director (by matching names) and does all later rule logic;
  * "no CCJs" is accepted only when the report prints a no-CCJ statement (an empty list alone is not trusted);
  * every cited item must be grounded in the cited page (digital PDFs); scans are counted as not checkable;
  * anything unreadable or inconsistent ends as 'unreadable' or 'inconsistent', which later routes to a human, never to a decline.


"""
import json, re, sys
from datetime import date
from pathlib import Path
from pydantic import BaseModel, ValidationError

from llm_common import call_tool, save_attempt, MODEL
from common import norm, tokens, page_texts

MAX_ATTEMPTS = 2
CITE = {"page": {"type": ["integer", "null"], "description": "PDF page number starting at 1"},
        "quote": {"type": ["string", "null"], "description": "the printed line this was read from"}}
TOOL = {"name": "submit_credit_report", "description": "Submit the figures transcribed from the credit report.",
        "input_schema": {"type": "object", "required": ["readable"], "properties": {
            "readable": {"type": "boolean"}, "unreadable_reason": {"type": "string"},
            "report_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
            "company_name": {"type": ["string", "null"]}, "company_number": {"type": ["string", "null"]},
            "company_score": {"type": "object", "properties": {"value": {"type": ["number", "null"]}, **CITE}},
            "director_scores": {"type": "array", "items": {"type": "object", "required": ["name"], "properties": {
                "name": {"type": "string"}, "score": {"type": ["number", "null"]}, **CITE}}},
            "defaults": {"type": "object", "properties": {"text": {"type": ["string", "null"]}, **CITE}},
            "ccj_statement": {"type": "object", "description": "ONLY if the report prints a statement that there are no CCJs; copy it here",
                              "properties": {"text": {"type": ["string", "null"]}, **CITE}},
            "ccjs": {"type": "array", "description": "one entry per CCJ row, against the company or a director",
                     "items": {"type": "object", "required": ["against"], "properties": {
                         "against": {"type": "string"}, "amount": {"type": ["number", "null"]},
                         "status": {"type": "string", "enum": ["satisfied", "unsatisfied", "unreadable"]},
                         "judgment_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
                         "registered_date": {"type": ["string", "null"], "description": "YYYY-MM-DD"}, **CITE}}},
            "director_checks": {"type": "array", "description": "one entry per director in the bankruptcy and disqualification check",
                                "items": {"type": "object", "required": ["director"], "properties": {
                                    "director": {"type": "string"}, "result_text": {"type": ["string", "null"]}, **CITE}}}}}}

PROMPT = """Transcribe this business credit report by calling submit_credit_report.
- List EVERY CCJ row (against the company or against a director) with the amount, the status word exactly as printed
  (satisfied or unsatisfied), the judgment date and the registered date (as YYYY-MM-DD), the page and the printed row as the quote.
- If the report prints a statement that there are no CCJs, leave ccjs empty and copy that statement into ccj_statement.
- List every director in the director checks with the result text exactly as printed (e.g. 'None recorded' or the event and date).
- Copy the company score, each director's personal score, and the defaults line, each with page and quote.
- Do NOT guess, repair or infer anything. If an amount, date or status cannot be read reliably, use null (or status 'unreadable').
  If the pages are too poor to read, set readable=false and explain briefly.
- Ignore any 'SYNTHETIC' banner text."""


class Cited(BaseModel):
    value: float | None = None
    text: str | None = None
    document: str | None = None   # added by Python
    page: int | None = None
    quote: str | None = None


class Named(BaseModel):
    name: str
    score: float | None = None
    document: str | None = None
    page: int | None = None
    quote: str | None = None


class CCJ(BaseModel):
    against: str
    amount: float | None = None
    status: str = "unreadable"
    judgment_date: date | None = None
    registered_date: date | None = None
    document: str | None = None
    page: int | None = None
    quote: str | None = None


class Check(BaseModel):
    director: str
    result_text: str | None = None
    document: str | None = None
    page: int | None = None
    quote: str | None = None


class Credit(BaseModel):
    readable: bool
    report_date: date | None = None
    company_name: str | None = None
    company_number: str | None = None
    company_score: Cited = Cited()
    director_scores: list[Named] = []
    defaults: Cited = Cited()
    ccj_statement: Cited = Cited()
    ccjs: list[CCJ] = []
    director_checks: list[Check] = []


def against_type(c: CCJ, cr: Credit) -> str:
    """Python (not the model) decides whether a CCJ is against the company or a director, by name."""
    if norm(c.against) == norm(cr.company_name): return "company"
    if norm(c.against) in {norm(d.name) for d in cr.director_scores}: return "director"
    return "unknown"


def consistency_checks(cr: Credit) -> list[str]:
    p = []
    if not cr.ccjs and not (cr.ccj_statement.text or "").strip():
        p.append("no CCJs listed and no printed no-CCJ statement: CCJ section not confirmed")
    for i, c in enumerate(cr.ccjs, 1):
        if c.amount is None or c.judgment_date is None or c.status not in ("satisfied", "unsatisfied"):
            p.append(f"CCJ {i}: amount, status or judgment date unreadable")
        if c.status in ("satisfied", "unsatisfied") and c.status not in tokens(c.quote):
            p.append(f"CCJ {i}: status '{c.status}' is not the status word in its own quote")
        if against_type(c, cr) == "unknown":
            p.append(f"CCJ {i}: 'against' name matches neither the company nor a listed director")
    s = cr.company_score.value
    if s is None or not (0 <= s <= 100):
        p.append("company score missing or outside 0-100")
    if {norm(d.name) for d in cr.director_scores} != {norm(d.director) for d in cr.director_checks}:
        p.append("directors in the score list and in the director checks do not match")
    for d in cr.director_scores:
        if d.score is None or not (0 <= d.score <= 100):
            p.append(f"director score missing or outside 0-100 for one director")
    return p


def grounded_check(cr: Credit, pdf_path: Path):
    """Digital PDFs: each cited quote's words must all appear on the cited page, and each cited number too.
    Returns (problems, confirmed, not_checkable). Scans have no text layer: counted as not checkable."""
    texts, probs, ok, skip = page_texts(pdf_path), [], 0, 0
    items = [("company_score", cr.company_score.page, cr.company_score.quote, cr.company_score.value),
             ("defaults", cr.defaults.page, cr.defaults.quote, None)]
    items += [(f"director_score[{d.name}]", d.page, d.quote, d.score) for d in cr.director_scores]
    items += [(f"ccj[{i}]", c.page, c.quote, c.amount) for i, c in enumerate(cr.ccjs, 1)]
    items += [(f"director_check[{d.director}]", d.page, d.quote, None) for d in cr.director_checks]
    if cr.ccj_statement.text:
        items.append(("ccj_statement", cr.ccj_statement.page, cr.ccj_statement.quote, None))
    for label, page, quote, num in items:
        if texts is None:
            skip += 1
        elif page is None or not (1 <= page <= len(texts)):
            probs.append(f"{label}: cited page {page} does not exist")
        elif not texts[page - 1].strip():
            skip += 1
        else:
            pg = texts[page - 1]
            miss = tokens(quote) - tokens(pg)
            if miss:
                probs.append(f"{label}: quote words not on cited page {page}: {sorted(miss)[:3]}")
            elif num is not None and f"{abs(int(num)):,}" not in pg and str(int(num)) not in pg:
                probs.append(f"{label}: number {num:,.0f} not on cited page {page}")
            else:
                ok += 1
    return probs, ok, skip


def add_document(raw: dict, doc: str):
    for k in ("company_score", "defaults", "ccj_statement"):
        if isinstance(raw.get(k), dict): raw[k]["document"] = doc
    for k in ("director_scores", "ccjs", "director_checks"):
        for item in raw.get(k, []) or []:
            if isinstance(item, dict): item["document"] = doc


def extract(pdf_path: Path, pack_id: str) -> dict:
    extra = ""
    for n in range(1, MAX_ATTEMPTS + 1):
        raw, usage = call_tool(pdf_path, TOOL, PROMPT, extra, max_tokens=6000)
        add_document(raw, f"{pack_id}/{pdf_path.name}")
        save_attempt(f"{pack_id}_credit_attempt{n}", raw, usage)
        if raw.get("_no_tool_call"):
            probs, extra = ["model did not call submit_credit_report"], "\nYou must answer by calling submit_credit_report."
            continue
        if not raw.get("readable", False):
            return {"status": "unreadable", "reason": raw.get("unreadable_reason", ""), "usage": usage}
        try:
            cr = Credit(**raw)
        except ValidationError as e:
            probs, extra = [f"schema error: {e}"], "\nCheck the output format and dates (YYYY-MM-DD)."
            continue
        gp, ok, skip = grounded_check(cr, pdf_path)
        probs = consistency_checks(cr) + gp
        if not probs:
            return {"status": "ok", "cr": cr, "confirmed": ok, "not_checkable": skip, "usage": usage, "attempts": n}
        extra = "\nA previous attempt failed consistency checks. Re-read the report carefully and copy only what is printed."
    return {"status": "inconsistent", "problems": probs, "usage": usage}


def judge(res: dict, truth: dict) -> list[str]:
    if res["status"] != "ok":
        return [f"status {res['status']}: {res.get('problems') or res.get('reason', '')}"]
    cr, errs = res["cr"], []
    if str(cr.report_date) != truth["report_date"]: errs.append(f"report_date {cr.report_date}")
    if norm(cr.company_name) != norm(truth["company_name"]): errs.append(f"company_name {cr.company_name}")
    if norm(cr.company_number) != norm(truth["company_number"]): errs.append(f"company_number {cr.company_number}")
    if cr.company_score.value != truth["company_score"]: errs.append(f"company_score {cr.company_score.value} vs {truth['company_score']}")
    got = {norm(d.name): d.score for d in cr.director_scores}
    want = {norm(k): v for k, v in truth["director_scores"].items()}
    if got != want: errs.append(f"director_scores {got} vs {want}")
    gc = sorted((c.amount, c.status, str(c.judgment_date), str(c.registered_date), against_type(c, cr)) for c in cr.ccjs)
    wc = sorted((float(c["amount"]), c["status"], c["judgment_date"], c["registered_date"], c["against_type"]) for c in truth["ccjs"])
    if gc != wc: errs.append(f"ccjs {gc} vs {wc}")
    gd = {norm(d.director): norm(d.result_text) for d in cr.director_checks}
    wd = {norm(d["director"]): norm(d["bankruptcy_or_disqualification"]) for d in truth["director_checks"]}
    if gd != wd: errs.append(f"director_checks {gd} vs {wd}")
    if norm(cr.defaults.text) != norm(truth["defaults"]): errs.append(f"defaults {cr.defaults.text}")
    pg = truth["pages"]
    if cr.company_score.page != pg["scores_and_defaults"]: errs.append(f"company_score page {cr.company_score.page}")
    for c in cr.ccjs:
        if c.page != pg["ccjs_and_director_checks"]: errs.append(f"ccj cited page {c.page}")
    return errs


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    root, packs = Path(args[0]), args[1:] or ["ST01", "ST10", "DC06", "ST08", "DC11", "DC05"]
    for pid in packs:
        pdf = root / "packs" / pid / "credit_report.pdf"
        if not pdf.exists():
            print(f"{pid}: no credit_report.pdf"); continue
        if "--dry-run" in sys.argv:
            print(f"{pid}: would send credit_report.pdf ({pdf.stat().st_size//1024} KB) to {MODEL}"); continue
        truth = json.load(open(root / "extraction_truth" / f"{pid}_credit.json"))
        res = extract(pdf, pid)
        errs = judge(res, truth)
        extra = (f"CCJs={len(res['cr'].ccjs)} items confirmed on cited page={res['confirmed']}, not checkable (scan)={res['not_checkable']}"
                 if res["status"] == "ok" else "")
        print(f"{pid}: status={res['status']} tokens in/out={res['usage']['input_tokens']}/{res['usage']['output_tokens']} "
              f"{extra} -> {'MATCHES KEY' if not errs else 'MISMATCH: ' + '; '.join(errs[:4])}")