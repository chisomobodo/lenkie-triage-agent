""" Companies House record reader.

The model only TRANSCRIBES the fields the rules need (company name and number, legal form, where registered,
status exactly as printed, incorporation date, directors), each with page and quote.
Python checks dates against their own quotes and grounds each cited item in the cited page (digital PDFs).
All 35 records are digital PDFs, so the page check runs on all of them.


"""
import json, sys
from datetime import date
from pathlib import Path
from pydantic import BaseModel

from llm_common import MODEL
from common import Cited, norm, pdate, date_in_quote, extract_with_model

C = {"type": "object", "properties": {"text": {"type": ["string", "null"]},
                                      "page": {"type": ["integer", "null"]}, "quote": {"type": ["string", "null"]}}}
TOOL = {"name": "submit_company_record", "description": "Submit the fields transcribed from the Companies House record.",
        "input_schema": {"type": "object", "required": ["readable"], "properties": {
            "readable": {"type": "boolean"}, "unreadable_reason": {"type": "string"},
            "company_name": C, "company_number": C, "legal_form": C, "registered_in": C, "company_status": C,
            "incorporation_date": {**C, "description": "text must be YYYY-MM-DD"},
            "directors": {"type": "array", "items": {"type": "object", "required": ["name"], "properties": {
                "name": {"type": "string"}, "role": {"type": ["string", "null"]},
                "appointed": {"type": ["string", "null"], "description": "YYYY-MM-DD"},
                "status": {"type": ["string", "null"], "description": "e.g. Current or Resigned, as printed"},
                "page": {"type": ["integer", "null"]}, "quote": {"type": ["string", "null"]}}}}}}}
PROMPT = """Transcribe this Companies House record by calling submit_company_record.
- Copy company name, company number, legal form, where it is registered, the company status exactly as printed
  (including any extra wording such as a winding-up petition), and the date of incorporation as YYYY-MM-DD.
- List every officer who is a director, with role, appointed date (YYYY-MM-DD) and status as printed.
- For each item give the PDF page and the printed line as the quote.
- Do NOT guess or infer anything. If something cannot be read, use null. If the page is too poor to read, set readable=false.
- Ignore any 'SYNTHETIC' banner text."""


class Director(BaseModel):
    name: str
    role: str | None = None
    appointed: date | None = None
    status: str | None = None
    document: str | None = None
    page: int | None = None
    quote: str | None = None


class CompanyRecord(BaseModel):
    readable: bool
    company_name: Cited = Cited(); company_number: Cited = Cited(); legal_form: Cited = Cited()
    registered_in: Cited = Cited(); company_status: Cited = Cited(); incorporation_date: Cited = Cited()
    directors: list[Director] = []
    sic_descriptions: Cited = Cited()      # JSON records only (the PDF reader does not read it); used as a fallback sector text


def checks(r: CompanyRecord) -> list[str]:
    p = []
    for f in ("company_name", "company_number", "legal_form", "registered_in", "company_status"):
        if not (getattr(r, f).text or "").strip(): p.append(f"{f} missing")
    try:
        inc = pdate(r.incorporation_date.text)
    except ValueError:
        inc = None
    if inc is None: p.append("incorporation date missing or not a valid date")
    elif not date_in_quote(inc, r.incorporation_date.quote): p.append("incorporation date does not match the date in its quote")
    if not r.directors: p.append("no directors listed")
    for d in r.directors:
        if d.appointed is None: p.append(f"director appointed date missing ({d.name})")
    return p


def items(r: CompanyRecord):
    out = [(f, getattr(r, f).page, getattr(r, f).quote, getattr(r, f).text, None)
           for f in ("company_name", "company_number", "legal_form", "registered_in", "company_status", "incorporation_date")]
    return out + [(f"director[{d.name}]", d.page, d.quote, d.name, None) for d in r.directors]


def judge(res: dict, truth: dict) -> list[str]:
    if res["status"] != "ok":
        return [f"status {res['status']}: {res.get('problems') or res.get('reason', '')}"]
    o, errs = res["obj"], []
    def chk(f, got, want):
        if norm(str(got)) != norm(str(want)): errs.append(f"{f}: got {got!r}, truth {want!r}")
    chk("company_name", o.company_name.text, truth["company_name"]); chk("company_number", o.company_number.text, truth["company_number"])
    chk("legal_form", o.legal_form.text, truth["legal_form"]); chk("registered_in", o.registered_in.text, truth["registered_in"])
    chk("company_status", o.company_status.text, truth["company_status"]); chk("incorporation_date", o.incorporation_date.text, truth["incorporation_date"])
    got = sorted((norm(d.name), str(d.appointed)) for d in o.directors)
    want = sorted((norm(d["name"]), d["appointed"]) for d in truth["directors"])
    if got != want: errs.append(f"directors: got {got}, truth {want}")
    if any(norm(d.status) != "current" for d in o.directors): errs.append("a director is not marked Current")
    if o.company_name.page != truth["pages"]["all_fields"]: errs.append(f"cited page {o.company_name.page}")
    return errs


if __name__ == "__main__":
    args = [x for x in sys.argv[1:] if not x.startswith("--")]
    root, packs = Path(args[0]), args[1:] or ["ST01", "SR06", "DC01", "DC07", "DC02", "ST11"]
    for pid in packs:
        path = root / "packs" / pid / "companies_house_record.pdf"
        if not path.exists():
            print(f"{pid}: no companies_house_record.pdf"); continue
        if "--dry-run" in sys.argv:
            print(f"{pid}: would send {path.name} to {MODEL}"); continue
        truth = json.load(open(root / "extraction_truth" / f"{pid}_companies_house.json"))
        res = extract_with_model(path, pid, "ch", TOOL, PROMPT, CompanyRecord, checks, items)
        errs = judge(res, truth)
        extra = f"items confirmed on cited page={res['confirmed']}, not checkable={res['not_checkable']}" if res["status"] == "ok" else ""
        print(f"{pid}: status={res['status']} tokens in/out={res['usage']['input_tokens']}/{res['usage']['output_tokens']} "
              f"{extra} -> {'MATCHES KEY' if not errs else 'MISMATCH: ' + '; '.join(errs[:4])}")