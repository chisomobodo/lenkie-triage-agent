"""Readers for documents that arrive as JSON files (no model is used: Python reads the fields it needs and records where each came from).

A JSON file has no pages, so every item's evidence is the document name plus the exact field, e.g.  "company_status": "active"  (page = None).
Missing fields are recorded as missing, never guessed. Names of people are kept only where the rules need them to match a director to a check.
STATUS: written against the Companies House and credit-report JSON layouts of one synthetic pack (PACK-02); other layouts are not covered.
Not run on the API (there is no API call in this file)."""
import json
from datetime import date
from pathlib import Path

from ch_record import CompanyRecord, Director
from common import Cited, pdate
from credit_pdf import Credit, Named, CCJ, Check, Cited as CrCited

# Companies House API vocabulary -> the wording the rules read (only the codes I know; anything else is kept as printed, and the rule then refers it)
LEGAL_FORM = {"ltd": "Private limited company", "plc": "Public limited company", "llp": "Limited liability partnership",
              "private-limited-guarant-nsc": "Private company limited by guarantee", "limited-partnership": "Limited partnership"}
JURISDICTION = {"england-wales": "England and Wales", "wales": "Wales", "scotland": "Scotland", "northern-ireland": "Northern Ireland",
                "england": "England"}


def _cite(j: dict, key: str, doc: str, text=None) -> Cited:
    """Evidence = the exact JSON field. text overrides the shown text when a code is translated (the quote still shows the file's own words)."""
    if key not in j or j[key] in (None, ""):
        return Cited()
    return Cited(text=str(j[key]) if text is None else text, document=doc, page=None, quote=f'"{key}": {json.dumps(j[key])}')


def _sic(j: dict, doc: str) -> Cited:
    """The SIC description(s), joined with '; '. Only a list of non-empty strings counts."""
    d = [x.strip() for x in (j.get("sic_descriptions") or []) if isinstance(x, str) and x.strip()]
    return Cited(text="; ".join(d), document=doc, page=None, quote=f'"sic_descriptions": {json.dumps(j["sic_descriptions"])}') if d else Cited()


def read_ch_json(path: Path, pack_id: str) -> dict:
    j, doc = json.load(open(path, encoding="utf-8")), f"{pack_id}/{path.name}"
    form, reg = j.get("type"), j.get("jurisdiction")
    directors = []
    for o in j.get("officers") or []:
        if "director" not in str(o.get("role", "")).lower():
            continue
        status = "Resigned" if o.get("resigned_on") else "Current"
        try:
            appointed = pdate(o["appointed_on"]) if o.get("appointed_on") else None
        except ValueError:
            appointed = None
        directors.append(Director(name=o.get("name", ""), role=o.get("role"), appointed=appointed, status=status, document=doc, page=None,
                                  quote=f'officer role "{o.get("role")}", appointed_on {json.dumps(o.get("appointed_on"))}'
                                        + (f', resigned_on {json.dumps(o["resigned_on"])}' if o.get("resigned_on") else "")))
    rec = CompanyRecord(readable=True, company_name=_cite(j, "company_name", doc), company_number=_cite(j, "company_number", doc),
                        legal_form=_cite(j, "type", doc, LEGAL_FORM.get(form, form) if form else None),
                        registered_in=_cite(j, "jurisdiction", doc, JURISDICTION.get(reg, reg) if reg else None),
                        company_status=_cite(j, "company_status", doc), incorporation_date=_cite(j, "date_of_creation", doc), directors=directors,
                        sic_descriptions=_sic(j, doc))
    return {"status": "ok", "obj": rec, "confirmed": 0, "not_checkable": 0, "usage": {"input_tokens": 0, "output_tokens": 0}}


def _d(x):
    try:
        return pdate(x) if x else None
    except ValueError:
        return None


def read_credit_json(path: Path, pack_id: str) -> dict:
    j, doc = json.load(open(path, encoding="utf-8")), f"{pack_id}/{path.name}"
    co = j.get("company") or {}
    def cite_num(d, key, label):
        v = d.get(key)
        return CrCited() if not isinstance(v, (int, float)) or isinstance(v, bool) else CrCited(value=float(v), document=doc, page=None, quote=f'{label} "{key}": {v}')
    ccjs = [CCJ(against=co.get("name", ""), amount=c.get("amount"), status=str(c.get("status", "")).lower() if str(c.get("status", "")).lower() in ("satisfied", "unsatisfied") else "unreadable",
                judgment_date=_d(c.get("date")), document=doc, page=None, quote=f'company ccj: {json.dumps(c)}') for c in co.get("ccjs") or []]
    scores, checks = [], []
    for dr in j.get("directors") or []:
        nm = dr.get("name", "")
        sc = dr.get("personal_score")
        scores.append(Named(name=nm, score=float(sc) if isinstance(sc, (int, float)) and not isinstance(sc, bool) else None, document=doc, page=None, quote=f'director "personal_score": {sc}'))
        for c in dr.get("ccjs") or []:
            ccjs.append(CCJ(against=nm, amount=c.get("amount"), status=str(c.get("status", "")).lower() if str(c.get("status", "")).lower() in ("satisfied", "unsatisfied") else "unreadable",
                            judgment_date=_d(c.get("date")), document=doc, page=None, quote=f'director ccj: {json.dumps(c)}'))
        if dr.get("bankruptcy") is None and dr.get("disqualified") is False:
            txt = "None recorded"
        else:       # anything else is passed on in words; the rule cannot read a date from it, so it refers to a person
            txt = f'Bankruptcy: {json.dumps(dr.get("bankruptcy"))}; disqualified: {json.dumps(dr.get("disqualified"))}'
        checks.append(Check(director=nm, result_text=txt, document=doc, page=None, quote=f'"bankruptcy": {json.dumps(dr.get("bankruptcy"))}, "disqualified": {json.dumps(dr.get("disqualified"))}'))
    n_def = co.get("defaults_last_36_months")
    cr = Credit(readable=True, report_date=_d(j.get("report_date")), company_name=co.get("name"), company_number=co.get("company_number"),
                company_score=cite_num(co, "score", "company"), director_scores=scores,
                defaults=CrCited() if n_def is None else CrCited(text=f"{n_def} defaults in the last 36 months", document=doc, page=None, quote=f'"defaults_last_36_months": {n_def}'),
                ccj_statement=CrCited(text="No CCJs listed (empty list in the file)", document=doc, page=None, quote='"ccjs": []') if "ccjs" in co and not co["ccjs"] else CrCited(),
                ccjs=ccjs, director_checks=checks)
    # a list of CCJs, or an explicit empty list, means the CCJ section is assessable; a file with no "ccjs" key at all is not
    if "ccjs" not in co:
        return {"status": "inconsistent", "problems": ["the credit report file has no CCJ section"], "usage": {"input_tokens": 0, "output_tokens": 0}}
    return {"status": "ok", "cr": cr, "confirmed": 0, "not_checkable": 0, "usage": {"input_tokens": 0, "output_tokens": 0}}