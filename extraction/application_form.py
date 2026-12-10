""" application form reader.

PDF forms: the model TRANSCRIBES only the fields the rules need (application date, company name and number,
amount requested, business description), each with page and quote. JSON forms are parsed by plain Python (no model).
Data minimisation: the schema leaves out contact name, email and the submitter; no rule needs them.
Known limit: the model still SEES the whole page; the schema simply never asks for those fields.


"""
import json, sys
from pathlib import Path
from pydantic import BaseModel

from llm_common import MODEL, save_attempt
from common import Cited, norm, pdate, date_in_quote, extract_with_model

C = {"type": "object", "properties": {"text": {"type": ["string", "null"]},
                                      "page": {"type": ["integer", "null"]}, "quote": {"type": ["string", "null"]}}}
TOOL = {"name": "submit_application", "description": "Submit the fields transcribed from the application form.",
        "input_schema": {"type": "object", "required": ["readable"], "properties": {
            "readable": {"type": "boolean"}, "unreadable_reason": {"type": "string"},
            "application_date": {**C, "description": "text must be YYYY-MM-DD"},
            "company_name": C, "company_number": C,
            "amount_requested": {"type": "object", "properties": {"value": {"type": ["number", "null"]},
                                                                   "page": {"type": ["integer", "null"]}, "quote": {"type": ["string", "null"]}}},
            "business_description": C}}}
PROMPT = """Transcribe this finance application form by calling submit_application.
- Copy ONLY these fields: application date (YYYY-MM-DD), company name, company number, amount requested (a number, in GBP),
  and the description of the business exactly as printed. Do not transcribe any contact name, email or other field.
- For each item give the PDF page and the printed line as the quote.
- Do NOT guess or infer anything. If something cannot be read, use null. If the page is too poor to read, set readable=false.
- Ignore any 'SYNTHETIC' banner text."""


class Application(BaseModel):
    readable: bool
    application_date: Cited = Cited(); company_name: Cited = Cited(); company_number: Cited = Cited()
    amount_requested: Cited = Cited(); business_description: Cited = Cited()


def checks(a: Application) -> list[str]:
    p = []
    for f in ("company_name", "company_number", "business_description"):
        if not (getattr(a, f).text or "").strip(): p.append(f"{f} missing")
    if a.amount_requested.value is None or a.amount_requested.value <= 0: p.append("amount requested missing or not positive")
    try:
        d = pdate(a.application_date.text)
    except ValueError:
        d = None
    if d is None: p.append("application date missing or not a valid date")
    elif not date_in_quote(d, a.application_date.quote): p.append("application date does not match the date in its quote")
    return p


def items(a: Application):
    out = [(f, getattr(a, f).page, getattr(a, f).quote, getattr(a, f).text, None)
           for f in ("application_date", "company_name", "company_number", "business_description")]
    return out + [("amount_requested", a.amount_requested.page, a.amount_requested.quote, None, a.amount_requested.value)]


AMOUNT_KEYS = ("amount_requested", "amount_requested_gbp")    # the field names seen in JSON forms so far


def read_json(path: Path, pack_id: str) -> dict:
    """JSON forms need no model. Only the needed fields are kept (contact details are dropped).
    A field that is absent is recorded as missing (never guessed, never an error)."""
    j, doc = json.load(open(path, encoding="utf-8")), f"{pack_id}/{path.name}"
    def ev(key, val=None):
        if key not in j or j[key] in (None, ""):
            return {"text": None, "value": None, "document": doc, "page": None, "quote": None}
        return {"text": None if val is not None else str(j[key]), "value": val, "document": doc,
                "page": None, "quote": f'"{key}": {json.dumps(j[key])}'}
    akey = next((k for k in AMOUNT_KEYS if k in j), AMOUNT_KEYS[0])
    try:
        amount = float(j[akey])
    except (KeyError, TypeError, ValueError):
        amount = None
    return {"readable": True, "application_date": ev("application_date"), "company_name": ev("company_name"),
            "company_number": ev("company_number"), "amount_requested": ev(akey, amount) if amount is not None else ev("_none"),
            "business_description": ev("business_description")}


def extract(path: Path, pack_id: str) -> dict:
    if path.suffix == ".json":
        raw = read_json(path, pack_id)
        save_attempt(f"{pack_id}_app_json", raw, {"input_tokens": 0, "output_tokens": 0})
        return {"status": "ok", "obj": Application(**raw), "confirmed": 0, "not_checkable": 0,
                "usage": {"input_tokens": 0, "output_tokens": 0}}
    return extract_with_model(path, pack_id, "app", TOOL, PROMPT, Application, checks, items)


def judge(res: dict, truth: dict) -> list[str]:
    if res["status"] != "ok":
        return [f"status {res['status']}: {res.get('problems') or res.get('reason', '')}"]
    o, errs = res["obj"], []
    def chk(f, got, want):
        if norm(str(got)) != norm(str(want)): errs.append(f"{f}: got {got!r}, truth {want!r}")
    chk("application_date", o.application_date.text, truth["application_date"]); chk("company_name", o.company_name.text, truth["company_name"])
    chk("company_number", o.company_number.text, truth["company_number"]); chk("business_description", o.business_description.text, truth["business_description"])
    if o.amount_requested.value != truth["amount_requested"]: errs.append(f"amount_requested {o.amount_requested.value} vs {truth['amount_requested']}")
    if truth["source_file"].endswith(".pdf") and o.company_name.page != truth["pages"]["all_fields"]: errs.append(f"cited page {o.company_name.page}")
    return errs


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    root, packs = Path(args[0]), args[1:] or ["ST01", "DC08", "ST11", "SR06", "ST03", "SR01"]
    for pid in packs:
        path = root / "packs" / pid / "application_form.pdf"
        if not path.exists(): path = root / "packs" / pid / "application_form.json"
        if not path.exists():
            print(f"{pid}: no application form"); continue
        if "--dry-run" in sys.argv:
            print(f"{pid}: would {'read as JSON (no model)' if path.suffix == '.json' else 'send ' + path.name + ' to ' + MODEL}"); continue
        truth = json.load(open(root / "extraction_truth" / f"{pid}_application.json"))
        res = extract(path, pid)
        errs = judge(res, truth)
        extra = f"items confirmed on cited page={res['confirmed']}, not checkable={res['not_checkable']}" if res["status"] == "ok" else ""
        print(f"{pid}: status={res['status']} tokens in/out={res['usage']['input_tokens']}/{res['usage']['output_tokens']} "
              f"{extra} -> {'MATCHES KEY' if not errs else 'MISMATCH: ' + '; '.join(errs[:4])}")